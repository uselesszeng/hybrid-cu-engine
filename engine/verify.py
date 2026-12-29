"""写操作后置核验（防「点了就算成功」）。

给定「操作前快照 + 操作 + 操作后快照」，输出三态结论::

    verified       有明确证据表明操作生效
    false_success  执行器报告成功，但快照证明没生效 / 与预期不符
    unknown        结构化快照无法判断（典型：自绘控件无可见变化），应升级到 L2 局部视觉

判定顺序（确定性）：

1. 健全性：后快照为空 / 操作后无可观测元素 / 平台不一致 / 目标在前快照找不到 → unknown；
   非写操作（scroll / hover / read）→ unknown（无需核验）
2. ``expect.visual = true`` → 直接 unknown（需 L2 局部视觉）
3. 显式预期（``action["expect"]``）：逐项检查，任一失败 → false_success；全部通过 → verified；
   但若**每项预期在操作前快照上也成立且快照没有任何变化** → unknown（``already_satisfied = true``）
4. 动作隐式检查：type → 值变化；select → 选中值；click → 按角色（开关 / 复选 / 链接 / 按钮…）
5. 兜底：前后快照对比，有「元素自身变化」或 URL / 标题 / 对话框 / 标签页 / 窗口集合变化 → verified；
   无变化且目标是自绘控件 → unknown；无变化 → false_success

前后元素如何对应，分两种模式：

- **显式 ref 模式**（来源快照自带 ``ref``）：按 ref 对齐，ref 缺失时按「角色 + 名称」唯一匹配。
- **自动编号模式**（来源不带 ``ref``，紧凑视图按文档顺序编号）：**不按 ref 对齐**，而是把前后元素
  序列按 ``(role, name)`` 做序列对齐（标准库 ``difflib.SequenceMatcher``，确定性）。对齐上的元素
  才比较值 / 状态 / 是否可用；纯插入 / 纯删除不算生效证据；``replace`` 段里同角色同矩形的元素视为
  「同一元素改名」。这样可见节点插在任意位置都不会把无效操作判成 verified，也不会把真实生效的
  输入 / 切换误判成假成功。

仅焦点变化、仅坐标变化不算生效证据。

已知限制：自动编号模式下 ``focus_ref`` / ``element_gone`` / ``element_present`` 里的 ref 会先经对齐
转换再比较；对齐依赖 ``(role, name)``，同名的相邻元素可能被错位对齐。根本解法是驱动层提供稳定 ref
（CDP ``backendNodeId`` / UIA ``RuntimeId``）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Callable

from . import compact as _compact

VERIFIED = "verified"
FALSE_SUCCESS = "false_success"
UNKNOWN = "unknown"

# 会改变状态、需要核验的动作；scroll / hover / read 按「非写操作」处理，不核验、不触发重试与接管
WRITE_ACTIONS = {"click", "type", "select", "press", "check", "set_value", "drag"}

# 显式预期支持的键；visual: true 表示只能靠 L2 局部视觉确认，核验器直接给 unknown
_WRITE_EXPECT_KEYS = {"url_contains", "url_equals", "title_contains", "focus_ref", "focus_name",
                      "value", "value_contains", "checked", "expanded", "selected", "pressed", "enabled",
                      "element_gone", "element_present", "new_window", "dialog", "tab_count",
                      "min_new_elements", "visual"}


class Verdict(dict):
    """{"status": verified|false_success|unknown, "reasons": [...], "checks": [...]}"""

    @property
    def status(self) -> str:
        return self["status"]


def _err(status: str, reason: str, checks: list[dict[str, Any]] | None = None) -> Verdict:
    return Verdict(status=status, reasons=[reason], checks=checks or [])


def _view(snapshot: dict[str, Any]) -> dict[str, Any]:
    return _compact.compact(snapshot)


def _elements(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["ref"]: e for e in _view(snapshot)["elements"]}


def find_element(snapshot: dict[str, Any], ref: str | None, *, role: str | None = None,
                 name: str | None = None) -> dict[str, Any] | None:
    """按 ref 找元素；找不到时按 role+name 唯一匹配。"""
    els = _elements(snapshot)
    if ref and ref in els:
        return els[ref]
    if role or name:
        cands = [e for e in els.values()
                 if (role is None or e["role"] == role) and (name is None or e["name"] == name)]
        if len(cands) == 1:
            return cands[0]
    return None


def _focused_ref(snapshot: dict[str, Any]) -> str | None:
    return _view(snapshot).get("focused_ref")


def _windows(snapshot: dict[str, Any]) -> list[str]:
    return [e["name"] for e in _view(snapshot)["elements"] if e["depth"] == 0]


# ---------------------------------------------------------------------------
# 显式 ref 模式：按 ref 对齐的语义指纹
# ---------------------------------------------------------------------------

def fingerprint(snapshot: dict[str, Any]) -> dict[str, Any]:
    """语义指纹：用于判断「前后快照到底有没有变化」（显式 ref 模式）。"""
    view = _view(snapshot)
    els: dict[str, tuple] = {}
    for e in view["elements"]:
        els[e["ref"]] = (e["role"], e["name"], e["value"], tuple(e["states"]), e["enabled"],
                         e["x"], e["y"], e["w"], e["h"])
    fp: dict[str, Any] = {"elements": els}
    if view.get("platform") == "web":
        fp["url"] = view.get("url", "")
        fp["tabs"] = len(view.get("tabs") or [])
    fp["title"] = view.get("title", "")
    fp["dialog"] = json.dumps(view.get("dialog"), ensure_ascii=False, sort_keys=True,
                              separators=(",", ":"))
    return fp


def _states_changed(before_states: tuple, after_states: tuple) -> bool:
    return bool((set(before_states) ^ set(after_states)) - {"focused"})


def diff_fingerprints(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """返回可读的变化项列表（空列表 = 无任何可观测变化）。"""
    changes: list[str] = []
    for key in ("url", "title", "dialog"):
        if before.get(key) != after.get(key):
            changes.append(f"{key} 变化: {before.get(key)!r} -> {after.get(key)!r}")
    if before.get("tabs") != after.get("tabs"):
        changes.append(f"标签页数变化: {before.get('tabs')} -> {after.get('tabs')}")
    be, ae = before["elements"], after["elements"]
    added = sorted(set(ae) - set(be))
    removed = sorted(set(be) - set(ae))
    if added:
        changes.append(f"新增元素: {', '.join(added[:8])}{' …' if len(added) > 8 else ''}")
    if removed:
        changes.append(f"消失元素: {', '.join(removed[:8])}{' …' if len(removed) > 8 else ''}")
    for ref in sorted(set(be) & set(ae)):
        b, a = be[ref], ae[ref]
        if b == a:
            continue
        fields = ("role", "name", "value", "states", "enabled", "x", "y", "w", "h")
        diffs = [f for i, f in enumerate(fields) if b[i] != a[i]]
        if set(diffs) <= {"x", "y", "w", "h"}:
            continue  # 仅坐标变化不算生效证据
        if diffs == ["states"] and not _states_changed(b[3], a[3]):
            continue  # 仅焦点落到了被点击的元素上，不算生效证据
        changes.append(f"{ref} 的 {','.join(diffs)} 变化")
    return changes


# ---------------------------------------------------------------------------
# 自动编号模式：按 (role, name) 序列对齐
# ---------------------------------------------------------------------------

@dataclass
class Alignment:
    """前后元素序列的对齐结果。``pairs``: 操作前元素下标 → 操作后元素下标。"""
    pairs: dict[int, int] = field(default_factory=dict)
    changes: list[str] = field(default_factory=list)
    inserted: int = 0
    removed: int = 0

    def describe(self) -> str:
        return f"对齐 {len(self.pairs)} 个元素，插入 {self.inserted}，删除 {self.removed}"


def _rect(e: dict[str, Any]) -> tuple[int, int, int, int]:
    return (e["x"], e["y"], e["w"], e["h"])


def align_auto(before_view: dict[str, Any], after_view: dict[str, Any]) -> Alignment:
    """自动编号模式下把前后元素序列按 (role, name) 对齐；只有对齐上的元素自身变化才算证据。"""
    b, a = before_view["elements"], after_view["elements"]
    sm = SequenceMatcher(None, [(e["role"], e["name"]) for e in b],
                         [(e["role"], e["name"]) for e in a], autojunk=False)
    al = Alignment()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                al.pairs[i1 + k] = j1 + k
        elif tag == "replace":
            n = min(i2 - i1, j2 - j1)
            for k in range(n):
                if b[i1 + k]["role"] == a[j1 + k]["role"] and _rect(b[i1 + k]) == _rect(a[j1 + k]):
                    al.pairs[i1 + k] = j1 + k          # 同位置、同角色、同矩形：视为同一元素改名
            paired = sum(1 for k in range(n) if (i1 + k) in al.pairs)
            al.inserted += (j2 - j1) - paired
            al.removed += (i2 - i1) - paired
        elif tag == "insert":
            al.inserted += j2 - j1
        else:
            al.removed += i2 - i1
    for bi, ai in al.pairs.items():
        eb, ea = b[bi], a[ai]
        diffs = []
        if eb["name"] != ea["name"]:
            diffs.append("name")
        if eb["value"] != ea["value"]:
            diffs.append("value")
        if _states_changed(tuple(eb["states"]), tuple(ea["states"])):
            diffs.append("states")
        if eb["enabled"] != ea["enabled"]:
            diffs.append("enabled")
        if diffs:
            al.changes.append(f"{eb['ref']} 的 {','.join(diffs)} 变化")
    return al


def _env_changes(before_view: dict[str, Any], after_view: dict[str, Any]) -> list[str]:
    """与元素无关的环境变化：URL / 标题 / 对话框 / 标签页数 / 顶层窗口集合。"""
    changes: list[str] = []
    for key in ("url", "title"):
        if before_view.get(key) != after_view.get(key):
            changes.append(f"{key} 变化: {before_view.get(key)!r} -> {after_view.get(key)!r}")
    if json.dumps(before_view.get("dialog"), sort_keys=True) != json.dumps(after_view.get("dialog"), sort_keys=True):
        changes.append(f"dialog 变化: {before_view.get('dialog')!r} -> {after_view.get('dialog')!r}")
    if before_view.get("platform") == "web" and len(before_view.get("tabs") or []) != len(after_view.get("tabs") or []):
        changes.append(f"标签页数变化: {len(before_view.get('tabs') or [])} -> {len(after_view.get('tabs') or [])}")
    if before_view.get("platform") == "desktop":
        bw = {e["name"] for e in before_view["elements"] if e["depth"] == 0 and e["role"] == "window"}
        aw = {e["name"] for e in after_view["elements"] if e["depth"] == 0 and e["role"] == "window"}
        if bw != aw:
            changes.append(f"窗口集合变化: {sorted(bw)} -> {sorted(aw)}")
    return changes


# ---------------------------------------------------------------------------
# 目标元素在操作后快照中的对应物
# ---------------------------------------------------------------------------

def _explicit_refs(snapshot: dict[str, Any]) -> bool:
    """快照是否自带 ref。自动编号的快照才需要序列对齐。"""
    return _compact._input_has_refs(snapshot.get("nodes") or [])


def make_resolver(before: dict[str, Any], after: dict[str, Any],
                  alignment: Alignment | None) -> Callable[[dict[str, Any]], dict[str, Any] | None]:
    """返回「操作前元素 → 操作后对应元素」的解析函数。

    显式 ref 模式按 ref（缺失时按角色 + 名称唯一匹配）；自动编号模式按序列对齐结果。
    """
    after_els = _view(after)["elements"]
    if alignment is None:
        return lambda t: find_element(after, t["ref"], role=t["role"], name=t["name"])
    before_index = {e["ref"]: i for i, e in enumerate(_view(before)["elements"])}

    def _resolve(t: dict[str, Any]) -> dict[str, Any] | None:
        i = before_index.get(t["ref"])
        return after_els[alignment.pairs[i]] if i is not None and i in alignment.pairs else None
    return _resolve


# ---------------------------------------------------------------------------
# 显式预期
# ---------------------------------------------------------------------------

def _check_expect(exp: dict[str, Any], before: dict[str, Any], action: dict[str, Any],
                  after: dict[str, Any], resolver: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None
                  ) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    view_after = _view(after)
    view_before = _view(before)
    target_ref = action.get("ref") or action.get("target")
    target_before = find_element(before, target_ref)
    if resolver is not None and target_before is not None:
        target_after = resolver(target_before)
    else:
        target_after = (find_element(after, target_ref, role=target_before["role"], name=target_before["name"])
                        if target_before else None)

    def add(key: str, ok: bool, detail: str) -> None:
        checks.append({"check": key, "ok": bool(ok), "detail": detail})

    def translate_ref(ref: Any) -> Any:
        """自动编号模式下，把预期里的（操作前）ref 换成操作后快照里对应的 ref。"""
        if resolver is None or not ref:
            return ref
        el = find_element(before, str(ref))
        if el is None:
            return None
        p = resolver(el)
        return p["ref"] if p else None

    url = str(view_after.get("url", ""))
    if "url_contains" in exp:
        add("url_contains", str(exp["url_contains"]) in url, f"url={url!r}")
    if "url_equals" in exp:
        add("url_equals", url == str(exp["url_equals"]), f"url={url!r}")
    if "title_contains" in exp:
        add("title_contains", str(exp["title_contains"]) in str(view_after.get("title", "")),
            f"title={view_after.get('title')!r}")
    if "focus_ref" in exp:
        want = translate_ref(exp["focus_ref"])
        fr = _focused_ref(after)
        add("focus_ref", want is not None and fr == want, f"focused={fr!r} want={want!r}")
    if "focus_name" in exp:
        fr = _focused_ref(after)
        el = find_element(after, fr)
        add("focus_name", bool(el) and el["name"] == exp["focus_name"], f"focused={fr!r}")
    if "value" in exp or "value_contains" in exp:
        if target_after is None:
            add("value", False, "目标元素在操作后快照中没有对应物")
        else:
            v = str(target_after.get("value", ""))
            if "value" in exp:
                add("value", v == str(exp["value"]), f"value={v!r}")
            if "value_contains" in exp:
                add("value_contains", str(exp["value_contains"]) in v, f"value={v!r}")
    for st in ("checked", "expanded", "selected", "pressed", "enabled"):
        if st in exp:
            if target_after is None:
                add(st, False, "目标元素在操作后快照中没有对应物")
            elif st == "enabled":
                add("enabled", bool(target_after.get("enabled")) == bool(exp[st]),
                    f"enabled={target_after.get('enabled')}")
            else:
                has = st in (target_after.get("states") or [])
                add(st, has == bool(exp[st]), f"states={target_after.get('states')}")
    if "element_gone" in exp:
        want = translate_ref(exp["element_gone"])
        gone = want is None or find_element(after, want) is None
        add("element_gone", gone, f"{exp['element_gone']} {'已消失' if gone else '仍存在'}")
    if "element_present" in exp:
        spec = dict(exp["element_present"])
        if "ref" in spec:
            spec["ref"] = translate_ref(spec["ref"])
        found = find_element(after, spec.get("ref"), role=spec.get("role"), name=spec.get("name"))
        add("element_present", found is not None, f"{spec}")
    if "new_window" in exp:
        bw, aw = set(_windows(before)), set(_windows(after))
        add("new_window", bool(aw - bw) == bool(exp["new_window"]), f"windows={sorted(aw)}")
    if "dialog" in exp:
        d = view_after.get("dialog")
        ok = bool(d) if exp["dialog"] else not d
        add("dialog", ok, f"dialog={d}")
    if "tab_count" in exp:
        n = len(view_after.get("tabs") or [])
        add("tab_count", n == int(exp["tab_count"]), f"tabs={n}")
    if "min_new_elements" in exp:
        added = len(set(e["ref"] for e in view_after["elements"]) - set(e["ref"] for e in view_before["elements"])) \
            if resolver is None else max(0, len(view_after["elements"]) - len(view_before["elements"]))
        add("min_new_elements", added >= int(exp["min_new_elements"]), f"新增 {added} 个元素")
    return checks


# ---------------------------------------------------------------------------
# 隐式检查
# ---------------------------------------------------------------------------

def _implicit_checks(action: dict[str, Any], target: dict[str, Any] | None,
                     after: dict[str, Any], changes: list[str],
                     resolver: Callable[[dict[str, Any]], dict[str, Any] | None]) -> tuple[str | None, list[str]]:
    """返回 (结论 or None, 原因列表)。None 表示无法由隐式规则判定，走兜底。"""
    kind = action.get("type") or "click"
    role = (target or {}).get("role", "")
    partner = resolver(target) if target is not None else None

    def _toggled(el: dict[str, Any]) -> bool:
        return "checked" in (el.get("states") or [])

    if kind == "type":
        if target is None:
            return UNKNOWN, ["目标元素在操作前快照中不存在"]
        if partner is None:
            return UNKNOWN, ["输入目标在操作后快照中没有对应物，无法确认输入是否生效"]
        text = str(action.get("text") or "")
        before_v, after_v = str(target.get("value") or ""), str(partner.get("value") or "")
        if target.get("sensitive") and before_v:
            return UNKNOWN, ["目标是密码 / 敏感输入框且已有内容，值已遮蔽，无法从结构化快照确认输入"]
        if text and text in after_v and after_v != before_v:
            return VERIFIED, [f"{target['ref']} 值已包含输入文本"]
        if text and text in after_v and after_v == before_v:
            return FALSE_SUCCESS, [f"{target['ref']} 值未变化，输入未进入目标"]
        if after_v != before_v:
            return VERIFIED, [f"{target['ref']} 值发生变化: {before_v!r} -> {after_v!r}"]
        return FALSE_SUCCESS, [f"{target['ref']} 值未变化（仍为 {after_v!r}），输入未生效"]
    if kind == "select":
        if target is None:
            return UNKNOWN, ["目标元素在操作前快照中不存在"]
        if partner is None:
            return UNKNOWN, ["下拉目标在操作后快照中没有对应物"]
        want = str(action.get("option") or action.get("text") or "")
        value = str(partner.get("value") or "")
        option_el = find_element(after, None, role="option", name=want) if want else None
        option_selected = bool(option_el) and "selected" in (option_el.get("states") or [])
        if want and (value == want or option_selected):
            return VERIFIED, [f"{target['ref']} 选中值为 {want!r}"]
        if want:
            return FALSE_SUCCESS, [f"{target['ref']} 选中值为 {value!r}，预期 {want!r}"]
        return VERIFIED, [f"{target['ref']} 选中值 {value!r}"]
    if kind == "click":
        if role in {"checkbox", "switch", "radio", "menuitemcheckbox"}:
            if target is None:
                return UNKNOWN, ["目标元素在操作前快照中不存在"]
            if partner is None:
                return UNKNOWN, ["开关目标在操作后快照中没有对应物"]
            was, now = _toggled(target), _toggled(partner)
            if was != now:
                return VERIFIED, [f"{target['ref']} 状态切换为 {'checked' if now else 'unchecked'}"]
            return FALSE_SUCCESS, [f"{target['ref']} 状态未切换（仍为 {'checked' if was else 'unchecked'}）"]
        if role == "combobox":
            if target is None:
                return UNKNOWN, ["目标元素在操作前快照中不存在"]
            if partner is None:
                return None, []
            if "expanded" in (partner.get("states") or []) or partner.get("value") != target.get("value"):
                return VERIFIED, [f"{target['ref']} 已展开或选中值变化"]
            return None, []
        # 其余角色：交给兜底的变化检测（链接 → URL/标签页变化，按钮 → 新元素/状态变化）
        return None, []
    return None, []


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def verify_write(before: dict[str, Any], action: dict[str, Any], after: dict[str, Any]) -> Verdict:
    kind = str(action.get("type") or "click")
    if kind not in WRITE_ACTIONS:
        return _err(UNKNOWN, f"非写操作（{kind}），无需核验")
    if not isinstance(after, dict) or not (after.get("nodes") or after.get("elements")):
        return _err(UNKNOWN, "操作后快照为空，无法核验")
    if not isinstance(before, dict) or not (before.get("nodes") or before.get("elements")):
        return _err(UNKNOWN, "操作前快照为空，无法核验")
    view_before, view_after = _view(before), _view(after)
    if view_before.get("platform") != view_after.get("platform"):
        return _err(UNKNOWN, "前后快照平台不一致")
    if not view_after["elements"]:
        return _err(UNKNOWN, "操作后快照没有可观测元素，无法核验")
    target = find_element(before, action.get("ref") or action.get("target"))
    if target is None and kind not in {"press", "drag"} and action.get("ref"):
        return _err(UNKNOWN, f"目标 {action.get('ref')} 在操作前快照中不存在")

    # 前后对应关系：显式 ref 按 ref；自动编号按序列对齐
    alignment = None
    if _explicit_refs(before) and _explicit_refs(after):
        changes = diff_fingerprints(fingerprint(before), fingerprint(after))
    else:
        alignment = align_auto(view_before, view_after)
        changes = list(alignment.changes) + _env_changes(view_before, view_after)
    resolver = make_resolver(before, after, alignment)

    exp = action.get("expect") or {}

    # 0) 只能靠视觉确认的预期：结构化核验不负责证明，直接交 L2
    if exp.get("visual") is True:
        return _err(UNKNOWN, "预期只能靠局部视觉确认（expect.visual），需 L2")

    # 1) 显式预期
    known = {k: v for k, v in exp.items() if k in _WRITE_EXPECT_KEYS}
    if known:
        checks = _check_expect(known, before, action, after, resolver)
        failed = [c for c in checks if not c["ok"]]
        if failed:
            return _err(FALSE_SUCCESS, "显式预期未满足: " + "; ".join(
                f"{c['check']}({c['detail']})" for c in failed), checks)
        # 预期在操作前就已成立、且快照没有任何变化 → 没有生效证据（典型：重复点击已打开的页面）
        before_checks = _check_expect(known, before, action, before)   # 在操作前快照自身上评估
        if not changes and all(c["ok"] for c in before_checks):
            v = _err(UNKNOWN, "预期在操作前已满足，且操作后无任何可观测变化，无生效证据", checks)
            v["already_satisfied"] = True
            return v
        return Verdict(status=VERIFIED, reasons=["显式预期全部满足: " + ", ".join(
            c["check"] for c in checks)], checks=checks)

    # 2) 隐式规则（在对齐后的对应元素上执行）
    implicit, reasons = _implicit_checks(action, target, after, changes, resolver)
    if implicit is not None:
        return Verdict(status=implicit, reasons=reasons, checks=[{"check": "implicit", "ok": implicit == VERIFIED,
                                                                   "detail": "; ".join(reasons)}])

    # 3) 兜底：变化检测
    if changes:
        return Verdict(status=VERIFIED, reasons=["观察到可观测变化: " + "; ".join(changes[:5])],
                       checks=[{"check": "diff", "ok": True, "detail": "; ".join(changes[:5])}])
    if target is not None and target.get("role") in _compact.SELF_DRAWN_ROLES:
        return _err(UNKNOWN, f"目标是自绘控件（{target.get('role')}），结构化快照无变化，需 L2 局部视觉确认")
    if alignment is not None and (alignment.inserted or alignment.removed):
        return _err(UNKNOWN, f"仅观察到元素插入 / 删除（{alignment.describe()}），无元素自身变化，"
                             "自动编号快照无法确认是否生效，需 L2")
    return _err(FALSE_SUCCESS, "操作后快照无任何可观测变化，判定为假成功")

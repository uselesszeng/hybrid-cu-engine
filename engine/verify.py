"""写操作后置核验（防「点了就算成功」）。

给定「操作前快照 + 操作 + 操作后快照」，输出三态结论::

    verified       有明确证据表明操作生效
    false_success  执行器报告成功，但快照证明没生效 / 与预期不符
    unknown        结构化快照无法判断（典型：自绘控件无可见变化），应升级到 L2 局部视觉

判定顺序（确定性）：

1. 健全性：后快照为空 / 平台不一致 / 目标在前快照找不到 → unknown；非写操作（scroll / hover / read）→ unknown（无需核验）
2. ``expect.visual = true`` → 直接 unknown（需 L2 局部视觉）
3. 显式预期（``action["expect"]``）：逐项检查，任一失败 → false_success；全部通过 → verified；
   但若**每项预期在操作前快照上也成立且快照无任何变化** → unknown（``already_satisfied = true``），
   防止「重复点击已打开的页面」被当成生效
4. 动作隐式检查：type → 值变化；select → 选中值；click → 按角色（开关 / 复选 / 链接 / 按钮…）
5. 兜底：比较前后快照的语义指纹（ref / 角色 / 名称 / 值 / 状态 / 矩形 / URL / 标题 / 对话框 / 标签页）
   - 有变化且判定为「ref 整体漂移」（多数共同 ref 的角色 / 名称同时变化、增删很少）→ unknown
   - 有变化 → verified（原因写明变化项）
   - 无变化且目标是自绘控件 → unknown
   - 无变化 → false_success

仅焦点变化、仅坐标变化不算生效证据。

已知限制（H1）：来源快照**不带 ref** 时，紧凑视图按裁剪后的文档顺序自动编号；无关的隐藏节点插入
不再引起编号漂移，但**可见**节点的插入仍可能让编号整体偏移，此时依赖上面的漂移检测降级为 unknown，
而不是给出 verified。根本解法是驱动层提供稳定 ref（CDP backendNodeId / UIA RuntimeId）。

元素匹配：优先同 ref；ref 不在后快照时按「角色 + 名称」唯一匹配。
"""
from __future__ import annotations

import json
from typing import Any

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


def _elements(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    view = _compact.compact(snapshot)
    return {e["ref"]: e for e in view["elements"]}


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
    return _compact.compact(snapshot).get("focused_ref")


def _windows(snapshot: dict[str, Any]) -> list[str]:
    view = _compact.compact(snapshot)
    return [e["name"] for e in view["elements"] if e["depth"] == 0]


def fingerprint(snapshot: dict[str, Any]) -> dict[str, Any]:
    """语义指纹：用于判断「前后快照到底有没有变化」。"""
    view = _compact.compact(snapshot)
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
        if diffs == ["states"]:
            extra = set(b[3]) ^ set(a[3])
            if extra <= {"focused"}:
                continue  # 仅焦点落到了被点击的元素上，不算生效证据
        changes.append(f"{ref} 的 {','.join(diffs)} 变化")
    return changes


def _explicit_refs(snapshot: dict[str, Any]) -> bool:
    """快照是否自带 ref。自动编号的快照才可能出现 ref 漂移，才需要漂移检测。"""
    return _compact._input_has_refs(snapshot.get("nodes") or [])


def ref_drift(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """检测「ref 整体漂移」：多数共同 ref 的角色 / 名称同时改变，而新增 / 消失的元素很少。

    只对自动编号（来源不带 ref）的快照有意义：插入一个可见节点会让所有编号整体 +1，
    按 ref 对比得到的「变化」不是生效证据，调用方应降级为 unknown。
    """
    be, ae = before["elements"], after["elements"]
    common = set(be) & set(ae)
    if len(common) < 3:
        return False
    changed = sum(1 for r in common if be[r][0] != ae[r][0] or be[r][1] != ae[r][1])
    churn = len(set(ae) - common) + len(set(be) - common)
    return changed >= 3 and changed * 10 >= len(common) * 6 and churn <= max(1, len(common) // 5)


# ---------------------------------------------------------------------------
# 显式预期
# ---------------------------------------------------------------------------

def _check_expect(exp: dict[str, Any], before: dict[str, Any], action: dict[str, Any],
                  after: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    view_after = _compact.compact(after)
    view_before = _compact.compact(before)
    target_ref = action.get("ref") or action.get("target")
    target_before = find_element(before, target_ref)
    target_after = find_element(after, target_ref, role=target_before and target_before["role"],
                                name=target_before and target_before["name"]) if target_before else None

    def add(key: str, ok: bool, detail: str) -> None:
        checks.append({"check": key, "ok": bool(ok), "detail": detail})

    url = str(view_after.get("url", ""))
    if "url_contains" in exp:
        add("url_contains", str(exp["url_contains"]) in url, f"url={url!r}")
    if "url_equals" in exp:
        add("url_equals", url == str(exp["url_equals"]), f"url={url!r}")
    if "title_contains" in exp:
        add("title_contains", str(exp["title_contains"]) in str(view_after.get("title", "")),
            f"title={view_after.get('title')!r}")
    if "focus_ref" in exp:
        fr = _focused_ref(after)
        add("focus_ref", fr == exp["focus_ref"], f"focused={fr!r}")
    if "focus_name" in exp:
        fr = _focused_ref(after)
        el = find_element(after, fr)
        add("focus_name", bool(el) and el["name"] == exp["focus_name"], f"focused={fr!r}")
    if "value" in exp or "value_contains" in exp:
        if target_after is None:
            add("value", False, "目标元素在操作后快照中不存在")
        else:
            v = str(target_after.get("value", ""))
            if "value" in exp:
                add("value", v == str(exp["value"]), f"value={v!r}")
            if "value_contains" in exp:
                add("value_contains", str(exp["value_contains"]) in v, f"value={v!r}")
    for st in ("checked", "expanded", "selected", "pressed", "enabled"):
        if st in exp:
            if target_after is None:
                add(st, False, "目标元素在操作后快照中不存在")
            elif st == "enabled":
                add("enabled", bool(target_after.get("enabled")) == bool(exp[st]),
                    f"enabled={target_after.get('enabled')}")
            else:
                has = st in (target_after.get("states") or [])
                add(st, has == bool(exp[st]), f"states={target_after.get('states')}")
    if "element_gone" in exp:
        gone = find_element(after, exp["element_gone"]) is None
        add("element_gone", gone, f"{exp['element_gone']} {'已消失' if gone else '仍存在'}")
    if "element_present" in exp:
        spec = exp["element_present"]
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
        added = len(set(_refs(view_after)) - set(_refs(view_before)))
        add("min_new_elements", added >= int(exp["min_new_elements"]), f"新增 {added} 个元素")
    return checks


def _refs(view: dict[str, Any]) -> list[str]:
    return [e["ref"] for e in view["elements"]]


# ---------------------------------------------------------------------------
# 隐式检查
# ---------------------------------------------------------------------------

def _implicit_checks(action: dict[str, Any], target: dict[str, Any] | None,
                     after: dict[str, Any], changes: list[str]) -> tuple[str | None, list[str]]:
    """返回 (结论 or None, 原因列表)。None 表示无法由隐式规则判定，走兜底。"""
    kind = action.get("type") or "click"
    role = (target or {}).get("role", "")
    reasons: list[str] = []
    if kind == "type":
        if target is None:
            return UNKNOWN, ["目标元素在操作前快照中不存在"]
        el = find_element(after, target["ref"], role=target["role"], name=target["name"])
        if el is None:
            return UNKNOWN, ["输入目标在操作后快照中消失，无法确认输入是否生效"]
        text = str(action.get("text") or "")
        before_v, after_v = str(target.get("value") or ""), str(el.get("value") or "")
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
        el = find_element(after, target["ref"], role=target["role"], name=target["name"])
        if el is None:
            return UNKNOWN, ["下拉目标在操作后快照中消失"]
        want = str(action.get("option") or action.get("text") or "")
        value = str(el.get("value") or "")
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
            el = find_element(after, target["ref"], role=target["role"], name=target["name"])
            if el is None:
                return UNKNOWN, ["开关目标在操作后快照中消失"]
            was = "checked" in (target.get("states") or [])
            now = "checked" in (el.get("states") or [])
            if was != now:
                return VERIFIED, [f"{target['ref']} 状态切换为 {'checked' if now else 'unchecked'}"]
            return FALSE_SUCCESS, [f"{target['ref']} 状态未切换（仍为 {'checked' if was else 'unchecked'}）"]
        if role == "combobox":
            if target is None:
                return UNKNOWN, ["目标元素在操作前快照中不存在"]
            el = find_element(after, target["ref"], role=target["role"], name=target["name"])
            if el is None:
                return None, reasons
            if "expanded" in (el.get("states") or []) or el.get("value") != target.get("value"):
                return VERIFIED, [f"{target['ref']} 已展开或选中值变化"]
            return None, reasons
        # 其余角色：交给兜底的变化检测（链接 → URL/标签页变化，按钮 → 新元素/焦点/状态变化）
        return None, reasons
    return None, reasons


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
    if _compact.compact(before).get("platform") != _compact.compact(after).get("platform"):
        return _err(UNKNOWN, "前后快照平台不一致")
    target = find_element(before, action.get("ref") or action.get("target"))
    if target is None and kind not in {"press", "drag"} and action.get("ref"):
        return _err(UNKNOWN, f"目标 {action.get('ref')} 在操作前快照中不存在")

    exp = action.get("expect") or {}
    fb, fa = fingerprint(before), fingerprint(after)
    changes = diff_fingerprints(fb, fa)

    # 0) 只能靠视觉确认的预期：结构化核验不负责证明，直接交 L2
    if exp.get("visual") is True:
        return _err(UNKNOWN, "预期只能靠局部视觉确认（expect.visual），需 L2")

    # 1) 显式预期
    known = {k: v for k, v in exp.items() if k in _WRITE_EXPECT_KEYS}
    if known:
        checks = _check_expect(known, before, action, after)
        failed = [c for c in checks if not c["ok"]]
        if failed:
            return _err(FALSE_SUCCESS, "显式预期未满足: " + "; ".join(
                f"{c['check']}({c['detail']})" for c in failed), checks)
        # 预期在操作前就已成立、且快照没有任何变化 → 没有生效证据（典型：重复点击已打开的页面）
        before_checks = _check_expect(known, before, action, before)
        if not changes and all(c["ok"] for c in before_checks):
            v = _err(UNKNOWN, "预期在操作前已满足，且操作后无任何可观测变化，无生效证据", checks)
            v["already_satisfied"] = True
            return v
        return Verdict(status=VERIFIED, reasons=["显式预期全部满足: " + ", ".join(
            c["check"] for c in checks)], checks=checks)

    # 2) 隐式规则
    implicit, reasons = _implicit_checks(action, target, after, changes)
    if implicit is not None:
        return Verdict(status=implicit, reasons=reasons, checks=[{"check": "implicit", "ok": implicit == VERIFIED,
                                                                   "detail": "; ".join(reasons)}])

    # 3) 兜底：变化检测（自动编号的快照先排除 ref 整体漂移造成的假变化）
    if changes:
        if not _explicit_refs(before) and ref_drift(fb, fa):
            return _err(UNKNOWN, "多数元素的 ref 对应内容同时变化，ref 可能漂移，无法作为生效证据，需 L2")
        return Verdict(status=VERIFIED, reasons=["观察到可观测变化: " + "; ".join(changes[:5])],
                       checks=[{"check": "diff", "ok": True, "detail": "; ".join(changes[:5])}])
    if target is not None and target.get("role") in _compact.SELF_DRAWN_ROLES:
        return _err(UNKNOWN, f"目标是自绘控件（{target.get('role')}），结构化快照无变化，需 L2 局部视觉确认")
    return _err(FALSE_SUCCESS, "操作后快照无任何可观测变化，判定为假成功")

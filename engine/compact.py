"""L0 紧凑结构化视图（纯标准库、确定性）。

输入：快照 JSON（``hce.snapshot.v1``），兼容两种来源：

- ``source = "cdp"``：CDP DOM 可交互元素列表。节点字段：``ref / role / tag / name /
  value / x / y / width / height / visible / enabled / interactive / parent / depth``。
- ``source = "uia"``：UIA 可访问性树节点列表。节点字段：``ref / control_type / name /
  value / x / y / width / height / offscreen / enabled / patterns / parent_ref / depth``。

两种来源都允许节点带 ``children`` 嵌套，内部先展平成文档顺序的扁平列表。

输出：紧凑视图（``hce.compact.v1``）::

    {
      "schema": "hce.compact.v1", "platform": "web", "source": "cdp",
      "url": "...", "title": "...", "focused_ref": "@e1",
      "elements": [{"ref": "@e1", "role": "textbox", "name": "...", "value": "",
                    "x": 40, "y": 40, "w": 320, "h": 32, "depth": 1,
                    "interactive": true, "visible": true, "enabled": true,
                    "actionable": true, "states": ["focused"], "sensitive": false}],
      "stats": {"input": 12, "kept": 7, "actionable": 3,
                "dropped": {"invisible": 3, "duplicate_container": 1, "unnamed_noninteractive": 1}}
    }

裁剪规则（确定性，顺序固定）：

1. 不可见节点及其全部后代 → ``invisible``
2. 与父节点「名称 + 矩形」完全相同、且角色相同或为纯包裹容器（generic / group / pane）的非交互节点 → ``duplicate_container``
3. 无名称、无值、非交互的节点 → ``unnamed_noninteractive``（根节点除外；子节点上提）

ref 完整性：保留元素的 ``ref`` 始终原样透传；来源没有 ref 时按**裁剪后的文档顺序**赋 ``@eN``，
被裁掉的节点不占编号（无关的隐藏节点插入不会让编号整体漂移）。若来源本身带 ref，则一律沿用。

敏感值遮蔽：``type=password`` / UIA ``IsPassword`` / 显式 ``sensitive`` 的节点 ``sensitive = true``，
``value`` 固定遮蔽为 ``••••``，明文不进 L0 视图。无几何信息的容器不会因「面积为 0」被判不可见。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Iterable

SNAPSHOT_SCHEMA = "hce.snapshot.v1"
VIEW_SCHEMA = "hce.compact.v1"

# ---------------------------------------------------------------------------
# 角色归一化
# ---------------------------------------------------------------------------

_TAG_ROLE = {
    "a": "link", "button": "button", "input": "textbox", "textarea": "textbox",
    "select": "combobox", "option": "option", "img": "img", "canvas": "canvas",
    "svg": "img", "video": "video", "audio": "video", "nav": "navigation",
    "main": "main", "form": "form", "table": "table", "tr": "row", "td": "cell",
    "th": "cell", "ul": "list", "ol": "list", "li": "listitem", "dialog": "dialog",
    "label": "label", "summary": "button", "details": "group", "iframe": "iframe",
    "header": "banner", "footer": "contentinfo", "section": "group", "article": "article",
    "h1": "heading", "h2": "heading", "h3": "heading", "h4": "heading",
    "h5": "heading", "h6": "heading", "menu": "menu", "search": "search",
    "textbox": "textbox",
}
_INPUT_TYPE_ROLE = {
    "checkbox": "checkbox", "radio": "radio", "button": "button", "submit": "button",
    "reset": "button", "range": "slider", "file": "button", "image": "button",
    "color": "textbox", "date": "textbox", "datetime-local": "textbox",
    "email": "textbox", "month": "textbox", "number": "spinbutton",
    "password": "password", "search": "searchbox", "tel": "textbox", "text": "textbox",
    "time": "textbox", "url": "textbox", "week": "textbox",
}

_UIA_ROLE = {
    "button": "button", "edit": "textbox", "text": "text", "checkbox": "checkbox",
    "radiobutton": "radio", "combobox": "combobox", "list": "list",
    "listitem": "listitem", "menuitem": "menuitem", "hyperlink": "link",
    "window": "window", "document": "document", "pane": "pane", "group": "group",
    "dataitem": "cell", "tree": "tree", "treeitem": "treeitem", "tab": "tab",
    "tabitem": "tab", "slider": "slider", "image": "img", "menubar": "menubar",
    "toolbar": "toolbar", "custom": "custom", "spinner": "spinbutton",
    "statusbar": "statusbar", "tooltip": "tooltip", "titlebar": "titlebar",
    "toggleswitch": "switch", "progressbar": "progressbar", "separator": "separator",
    "appbar": "toolbar", "menu": "menu", "datagrid": "table", "header": "heading",
    "headeritem": "cell", "table": "table",
}

# 语义上「可交互」的角色（是否可操作还要看 visible / enabled / 坐标）
INTERACTIVE_ROLES = {
    "button", "link", "textbox", "combobox", "checkbox", "radio", "slider", "option",
    "listitem", "tab", "menuitem", "treeitem", "spinbutton", "searchbox", "switch",
    "canvas", "custom", "menuitemcheckbox", "menuitemradio", "password",
}

# 敏感 / 密码节点的值在 L0 视图里固定用这个遮蔽
MASKED_VALUE = "••••"

# 自绘 / 画布类：结构化快照看不到内部状态，核验时只能给 unknown
SELF_DRAWN_ROLES = {"canvas", "custom", "img", "video"}

# 纯包裹容器：与父节点同名同矩形时视为重复容器
_WRAPPER_ROLES = {"generic", "group", "pane"}

_STATE_ORDER = ("focused", "checked", "pressed", "selected", "expanded", "disabled")

_ROOT_ROLES = {"window", "document", "web_area", "root", "application", "desktop"}

DEFAULT_ROLE = "generic"


def _norm_key(s: Any) -> str:
    return str(s or "").strip().lower().replace(" ", "").replace("_", "")


# ---------------------------------------------------------------------------
# 归一化
# ---------------------------------------------------------------------------

@dataclass
class Element:
    ref: str
    role: str
    name: str = ""
    value: str = ""
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    depth: int = 0
    interactive: bool = False
    visible: bool = True
    enabled: bool = True
    actionable: bool = False
    states: list[str] = field(default_factory=list)
    sensitive: bool = False
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["states"] = list(self.states)
        return d


def _rect(node: dict[str, Any]) -> tuple[int, int, int, int]:
    """兼容 x/y/width/height、left/top/right/bottom、rect=[x,y,w,h]、bounds={...}。"""
    if "rect" in node and isinstance(node["rect"], (list, tuple)) and len(node["rect"]) == 4:
        x, y, w, h = node["rect"]
    elif "bounds" in node and isinstance(node["bounds"], dict):
        b = node["bounds"]
        x, y, w, h = b.get("x", 0), b.get("y", 0), b.get("width", 0), b.get("height", 0)
    elif "left" in node or "top" in node:
        x = node.get("left", 0)
        y = node.get("top", 0)
        w = node.get("right", x) - x
        h = node.get("bottom", y) - y
    else:
        x = node.get("x", 0)
        y = node.get("y", 0)
        w = node.get("width", 0)
        h = node.get("height", 0)

    def _i(v: Any) -> int:
        try:
            return int(round(float(v)))
        except (TypeError, ValueError):
            return 0

    return _i(x), _i(y), _i(w), _i(h)


_GEOMETRY_KEYS = ("rect", "bounds", "width", "height", "right", "bottom")


def _has_geometry(node: dict[str, Any]) -> bool:
    """节点是否带任何尺寸信息；没有尺寸的容器不应因「面积为 0」被视为不可见。"""
    return any(k in node and node[k] is not None for k in _GEOMETRY_KEYS)


def _is_password(source: str, node: dict[str, Any], role: str) -> bool:
    if role == "password" or _norm_key(node.get("type")) == "password":
        return True
    return source == "uia" and (node.get("is_password") is True or bool(node.get("IsPassword")))



def _cdp_role(node: dict[str, Any]) -> str:
    role = _norm_key(node.get("role"))
    if role:
        return role
    tag = _norm_key(node.get("tag"))
    if tag == "input":
        return _INPUT_TYPE_ROLE.get(_norm_key(node.get("type")), "textbox")
    return _TAG_ROLE.get(tag, DEFAULT_ROLE)


def _uia_role(node: dict[str, Any]) -> str:
    key = _norm_key(node.get("control_type") or node.get("role"))
    return _UIA_ROLE.get(key, key or DEFAULT_ROLE)


def _states(node: dict[str, Any], role: str) -> list[str]:
    raw = set()
    for s in node.get("states") or []:
        raw.add(str(s).strip().lower())
    for key, st in (("checked", "checked"), ("expanded", "expanded"),
                    ("selected", "selected"), ("pressed", "pressed"),
                    ("focused", "focused"), ("disabled", "disabled")):
        if node.get(key) is True:
            raw.add(st)
    toggle = node.get("toggle_state")
    if toggle is not None:
        raw.add("checked" if str(toggle).lower() == "on" else "unchecked")
    return [s for s in _STATE_ORDER if s in raw]


def _assign_refs(nodes: Iterable[dict[str, Any]]) -> None:
    """给没有 ref 的节点按输入顺序赋 @eN；保证唯一。"""
    used = {n.get("ref") for n in nodes if n.get("ref")}
    i = 0
    for n in nodes:
        if not n.get("ref"):
            while f"@e{i}" in used:
                i += 1
            n["ref"] = f"@e{i}"
            used.add(n["ref"])
            i += 1


def _assign_refs_deep(items: Any, used: set[str] | None = None, counter: list[int] | None = None) -> None:
    """递归给没有 ref 的节点按前序顺序赋 @eN（嵌套 children 与扁平列表一视同仁）。"""
    if used is None:
        used = set()
        counter = [0]

        def _collect(xs: Any) -> None:
            for n in xs or []:
                if isinstance(n, dict):
                    if n.get("ref"):
                        used.add(str(n["ref"]))
                    _collect(n.get("children"))
        _collect(items)
    for n in items or []:
        if not isinstance(n, dict):
            continue
        if not n.get("ref"):
            while f"@e{counter[0]}" in used:
                counter[0] += 1
            n["ref"] = f"@e{counter[0]}"
            used.add(n["ref"])
            counter[0] += 1
        _assign_refs_deep(n.get("children"), used, counter)


def _flatten(raw_nodes: Any) -> list[dict[str, Any]]:
    """嵌套 children → 扁平文档顺序；记录 _depth / _parent。

    先给所有节点（含嵌套）赋好 ref，再用 ref 建父链，否则自动编号时子节点的父引用会丢失。
    """
    def _copy(items: Any) -> list[dict[str, Any]]:
        return [dict(n, children=_copy(n.get("children"))) if isinstance(n, dict) else n
                for n in (items or [])]

    raw_nodes = _copy(raw_nodes)
    _assign_refs_deep(raw_nodes)
    out: list[dict[str, Any]] = []

    def walk(items: Any, parent: str | None, depth: int) -> None:
        for n in items or []:
            if not isinstance(n, dict):
                continue
            node = dict(n)
            kids = node.pop("children", None)
            explicit_parent = node.pop("parent_ref", None) or node.pop("parent", None)
            node["_depth"] = depth if node.get("depth") is None else int(node["depth"])
            node["_parent"] = explicit_parent or parent
            out.append(node)
            if kids:
                walk(kids, node.get("ref"), depth + 1)

    walk(raw_nodes, None, 0)
    _assign_refs(out)
    return out


def normalize(snapshot: dict[str, Any]) -> list[Element]:
    """把任意来源的快照归一化为 Element 列表（不裁剪，只做字段归一）。"""
    source = _norm_key(snapshot.get("source")) or ("uia" if _norm_key(snapshot.get("platform")) == "desktop" else "cdp")
    focused_ref = snapshot.get("focused_ref")
    elements: list[Element] = []
    for node in _flatten(snapshot.get("nodes") or []):
        role = _uia_role(node) if source == "uia" else _cdp_role(node)
        x, y, w, h = _rect(node)
        explicit_interactive = node.get("interactive")
        patterns = {_norm_key(p) for p in (node.get("patterns") or [])}
        if explicit_interactive is None:
            interactive = role in INTERACTIVE_ROLES
            if source == "uia" and patterns & {"invoke", "value", "toggle", "selectionitem",
                                               "expandcollapse", "scroll", "rangevalue"}:
                interactive = True
        else:
            interactive = bool(explicit_interactive)
        enabled = node.get("enabled")
        if enabled is None:
            enabled = not (node.get("disabled") is True)
        visible = node.get("visible")
        if visible is None:
            visible = node.get("offscreen") is not True and node.get("hidden") is not True
        else:
            visible = bool(visible)
        states = _states(node, role)
        if node.get("ref") == focused_ref and "focused" not in states:
            states = ["focused"] + [s for s in states]
        # 密码框（CDP type=password / UIA IsPassword）与显式 sensitive 节点：值一律遮蔽，不进 L0 视图
        password = _is_password(source, node, role)
        if password:
            role = "password"
        sensitive = bool(node.get("sensitive")) or password
        raw_value = node.get("value") if node.get("value") is not None else node.get("legacy_value")
        value = str(raw_value or "").strip()
        if sensitive and value:
            value = MASKED_VALUE
        e = Element(
            ref=str(node["ref"]),
            role=role,
            name=str(node.get("name") or node.get("aria_label") or node.get("placeholder") or "").strip(),
            value=value,
            x=x, y=y, w=w, h=h,
            depth=int(node.get("_depth") or 0),
            interactive=interactive,
            visible=bool(visible) and (w > 0 or role in _ROOT_ROLES or not _has_geometry(node)),
            enabled=bool(enabled),
            states=states,
            sensitive=sensitive,
            source=source,
        )
        e.actionable = e.visible and e.enabled and e.interactive and (w > 0 and h > 0)
        elements.append(e)
        node["_role"] = role
    return elements


# ---------------------------------------------------------------------------
# 裁剪 + 建视图
# ---------------------------------------------------------------------------

def _input_has_refs(raw_nodes: Any) -> bool:
    """原始输入里是否已经有任何 ref（有则视为显式 ref 模式，不做重新编号）。"""
    for n in raw_nodes or []:
        if not isinstance(n, dict):
            continue
        if n.get("ref"):
            return True
        if _input_has_refs(n.get("children")):
            return True
    return False


def compact(snapshot: dict[str, Any], *, max_elements: int | None = None) -> dict[str, Any]:
    """输入快照，输出紧凑视图字典（JSON 可序列化、确定性）。"""
    elements = normalize(snapshot)
    nodes = _flatten(snapshot.get("nodes") or [])
    parent_of = {n["ref"]: n.get("_parent") for n in nodes}
    by_ref = {e.ref: e for e in elements}

    dropped = {"invisible": 0, "duplicate_container": 0, "unnamed_noninteractive": 0}
    kept: list[Element] = []
    effective_parent: dict[str, str | None] = {}

    invisible_refs: set[str] = set()
    for e in elements:
        parent = parent_of.get(e.ref)
        eff_parent = effective_parent.get(parent) if parent else None
        # 规则 1：不可见（自身不可见，或任一祖先不可见）
        invisible = not e.visible or (parent is not None and parent in invisible_refs)
        if invisible:
            dropped["invisible"] += 1
            invisible_refs.add(e.ref)
            effective_parent[e.ref] = eff_parent
            continue
        # 规则 2：与父节点「名称 + 矩形」相同且角色相同或为纯包裹容器的非交互节点
        if eff_parent is not None:
            p = by_ref[eff_parent]
            if (not e.interactive and not p.interactive and e.name == p.name
                    and (e.role == p.role or e.role in _WRAPPER_ROLES)
                    and (e.x, e.y, e.w, e.h) == (p.x, p.y, p.w, p.h)):
                dropped["duplicate_container"] += 1
                effective_parent[e.ref] = eff_parent
                continue
        # 规则 3：无名称、无值、非交互（根节点除外）
        is_root = eff_parent is None
        if not (e.interactive or e.name or e.value or is_root):
            dropped["unnamed_noninteractive"] += 1
            effective_parent[e.ref] = eff_parent
            continue
        ne = Element(**{**e.to_dict(), "states": list(e.states)})
        ne.depth = 0 if eff_parent is None else by_ref[eff_parent].depth + 1
        kept.append(ne)
        by_ref[e.ref] = ne  # 后续子节点用裁剪后的 depth
        effective_parent[e.ref] = e.ref

    # 自动编号模式（输入里没有任何 ref）：先裁剪再按文档顺序编号，
    # 这样被裁掉的节点（不可见 / 重复容器 / 无名）不会占用编号，无关插入不会让 ref 整体漂移。
    auto_refs = not _input_has_refs(snapshot.get("nodes") or [])
    if auto_refs:
        for i, e in enumerate(kept):
            e.ref = f"@e{i}"
        focused = _focused_ref(snapshot, kept)
    else:
        focused = _focused_ref(snapshot, kept)

    if max_elements is not None and max_elements >= 0 and len(kept) > max_elements:
        # 可操作元素优先，其余按文档顺序补齐；最终仍按文档顺序输出
        priority = sorted(range(len(kept)), key=lambda i: (not kept[i].actionable, i))[:max_elements]
        kept = [kept[i] for i in sorted(priority)]
        if auto_refs:
            for i, e in enumerate(kept):
                e.ref = f"@e{i}"
        focused = _focused_ref(snapshot, kept)

    view: dict[str, Any] = {
        "schema": VIEW_SCHEMA,
        "platform": snapshot.get("platform") or ("desktop" if elements and elements[0].source == "uia" else "web"),
        "source": elements[0].source if elements else _norm_key(snapshot.get("source")) or "cdp",
        "title": str(snapshot.get("title") or ""),
        "focused_ref": focused,
        "elements": [e.to_dict() for e in kept],
        "stats": {
            "input": len(elements),
            "kept": len(kept),
            "actionable": sum(1 for e in kept if e.actionable),
            "dropped": dropped,
        },
    }
    if view["platform"] == "web":
        view["url"] = str(snapshot.get("url") or "")
        if snapshot.get("tabs") is not None:
            view["tabs"] = list(snapshot["tabs"])
    else:
        view["app"] = str(snapshot.get("app") or "")
    if snapshot.get("dialog"):
        view["dialog"] = snapshot["dialog"]
    return view


def _focused_ref(snapshot: dict[str, Any], kept: list[Element]) -> str | None:
    fr = snapshot.get("focused_ref")
    if fr and any(e.ref == fr for e in kept):
        return fr
    for e in kept:
        if "focused" in e.states:
            return e.ref
    return None


# ---------------------------------------------------------------------------
# 渲染（给模型看的文本）与二级裁剪
# ---------------------------------------------------------------------------

def render(view: dict[str, Any], *, max_name: int = 40, include_values: bool = True,
           include_states: bool = True, header: bool = True) -> str:
    """把紧凑视图渲染成行文本；每行以完整 ref 开头，保证 ref 完整性。"""
    lines: list[str] = []
    if header:
        lines.append(render_header(view))
    for e in view["elements"]:
        pad = "  " * min(int(e.get("depth", 0)), 8)
        name = e.get("name", "")
        if max_name and len(name) > max_name:
            name = name[: max_name - 1] + "…"
        parts = [f'{pad}{e["ref"]} {e.get("role", "generic")}']
        if name:
            parts.append(f'"{name}"')
        if include_values and e.get("value"):
            v = str(e["value"])
            if max_name and len(v) > max_name:
                v = v[: max_name - 1] + "…"
            parts.append(f'value="{v}"')
        if include_states and e.get("states"):
            parts.append("[" + ",".join(e["states"]) + "]")
        if not e.get("actionable", False):
            parts.append("(不可操作)")
        parts.append(f'({e.get("x", 0)},{e.get("y", 0)} {e.get("w", 0)}x{e.get("h", 0)})')
        lines.append(" ".join(parts))
    return "\n".join(lines)


def render_header(view: dict[str, Any]) -> str:
    if view.get("platform") == "web":
        head = f'[web] url={view.get("url", "")} title={view.get("title", "")}'
        if view.get("tabs") is not None:
            head += f' tabs={len(view["tabs"])}'
    else:
        head = f'[desktop] app={view.get("app", "")} title={view.get("title", "")}'
    if view.get("dialog"):
        d = view["dialog"]
        if isinstance(d, dict):
            head += f' dialog={d.get("type", "?")}:{d.get("message", "")}'
        else:
            head += f" dialog={d}"
    if view.get("focused_ref"):
        head += f' focused={view["focused_ref"]}'
    return head


def filter_view(view: dict[str, Any], keep, *, reason: str = "") -> dict[str, Any]:
    """按谓词过滤元素并重算 depth（相对最近的保留祖先）。"""
    kept_refs: list[str] = []
    parent_chain: dict[str, str | None] = {}
    # 原始 depth 只能给出缩进，不能给出父引用；这里按 depth 栈推断父节点
    stack: list[tuple[int, str]] = []
    parents: dict[str, str | None] = {}
    for e in view["elements"]:
        d = int(e.get("depth", 0))
        while stack and stack[-1][0] >= d:
            stack.pop()
        parents[e["ref"]] = stack[-1][1] if stack else None
        stack.append((d, e["ref"]))
    new_elements: list[dict[str, Any]] = []
    depth_of: dict[str, int] = {}
    for e in view["elements"]:
        p = parents[e["ref"]]
        while p is not None and p not in depth_of:
            p = parents.get(p)
        if not keep(e):
            continue
        ne = dict(e)
        ne["depth"] = 0 if p is None else depth_of[p] + 1
        depth_of[e["ref"]] = ne["depth"]
        new_elements.append(ne)
        kept_refs.append(e["ref"])
    out = dict(view)
    out["elements"] = new_elements
    out["stats"] = dict(view.get("stats", {}), kept=len(new_elements),
                        actionable=sum(1 for e in new_elements if e.get("actionable")))
    if reason:
        out["trim_reason"] = reason
    return out


def refs_of(view: dict[str, Any]) -> list[str]:
    return [e["ref"] for e in view["elements"]]

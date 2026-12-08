"""SSRF-safe URL validation and dependency-free XPath/JSONPath helpers for Kazumi rules."""

from __future__ import annotations

from html.parser import HTMLParser
import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlsplit

try:
    from bs4 import BeautifulSoup, Tag
except ImportError:  # pragma: no cover - fallback active when bs4 is absent
    BeautifulSoup = None  # type: ignore[assignment]
    Tag = None  # type: ignore[assignment]

_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _MiniTag:
    """Lightweight stdlib HTML node matching the Tag methods used by `eval_xpath`."""

    def __init__(self, name: str, attrs: dict[str, str] | None = None, parent: _MiniTag | None = None) -> None:
        self.name = name.lower()
        self.attrs = dict(attrs or {})
        self.parent = parent
        self.contents: list[Any] = []

    @property
    def children(self):
        return iter(self.contents)

    @property
    def previous_siblings(self):
        if not self.parent:
            return iter(())
        siblings = self.parent.contents
        try:
            pos = siblings.index(self)
        except ValueError:
            return iter(())
        return iter(reversed(siblings[:pos]))

    def get(self, attr: str, default: Any = None) -> Any:
        return self.attrs.get(attr.lower(), default)

    def get_text(self, sep: str = "", strip: bool = False) -> str:
        parts: list[str] = []
        for c in self.contents:
            if isinstance(c, _MiniTag):
                t = c.get_text(sep, strip)
                if t:
                    parts.append(t)
            else:
                s = str(c).strip() if strip else str(c)
                if s:
                    parts.append(s)
        return (sep or "").join(parts) if strip else "".join(parts)

    def find_all(self, name: Any = True, *, recursive: bool = True) -> list[_MiniTag]:
        out: list[_MiniTag] = []
        want = None if name is True else str(name).lower()
        for c in self.contents:
            if isinstance(c, _MiniTag):
                if want is None or c.name == want:
                    out.append(c)
                if recursive:
                    out.extend(c.find_all(name, recursive=True))
        return out


class _MiniHTMLBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _MiniTag("[document]")
        self.stack: list[_MiniTag] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _MiniTag(tag, {k.lower(): (v if v is not None else "") for k, v in attrs}, parent=self.stack[-1])
        self.stack[-1].contents.append(node)
        if node.name not in _VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        tlow = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].name == tlow:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].contents.append(data)


def parse_html(html_text: str) -> Any:
    """Parse HTML using BeautifulSoup when installed, falling back to stdlib `_MiniHTMLBuilder`."""
    if BeautifulSoup is not None:
        return BeautifulSoup(html_text, "html.parser")
    parser = _MiniHTMLBuilder()
    parser.feed(html_text or "")
    parser.close()
    return parser.root


def _is_tag(obj: Any) -> bool:
    if Tag is not None and isinstance(obj, Tag):
        return True
    return isinstance(obj, _MiniTag)

_STEP_RE = re.compile(r"^([a-zA-Z0-9_*:-]+|text\(\)|@[a-zA-Z0-9_:-]+)((?:\[[^\]]+\])*)$")
_PRED_IDX_RE = re.compile(r"^\d+$")
_PRED_ATTR_EQ_RE = re.compile(r"""^@([a-zA-Z0-9_:-]+)\s*=\s*['"]([^'"]*)['"]$""")
_PRED_CONTAINS_RE = re.compile(r"""^contains\(\s*@([a-zA-Z0-9_:-]+)\s*,\s*['"]([^'"]*)['"]\s*\)$""")
_MIHOMO_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_fake_ip: bool = False) -> bool:
    if allow_fake_ip and isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _MIHOMO_FAKE_IP_NET:
        return False
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def validate_public_http_url(url: str) -> str:
    """Validate that `url` is public HTTP/HTTPS and does not point to loopback/private hosts."""
    clean = str(url or "").strip()
    parts = urlsplit(clean)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError("仅支持公网 HTTP/HTTPS 地址")
    host = (parts.hostname or "").strip().lower()
    if not host or host in ("localhost", "ip6-localhost") or host.endswith((".local", ".localhost", ".internal")):
        raise ValueError("禁止访问本地或内网地址")

    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_forbidden_ip(ip_literal):
            raise ValueError("禁止访问内网或保留 IP 地址")
        return clean

    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme.lower() == "https" else 80))
    except socket.gaierror:
        return clean

    for info in infos:
        addr = info[4][0].split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _is_forbidden_ip(resolved_ip, allow_fake_ip=True):
            raise ValueError("目标域名解析到内网或保留 IP，已拦截")
    return clean


def _split_union_expr(expr: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    quote_ch = ""
    for ch in expr:
        if quote_ch:
            cur.append(ch)
            if ch == quote_ch:
                quote_ch = ""
            continue
        if ch in ("'", '"'):
            quote_ch = ch
            cur.append(ch)
        elif ch == "[":
            depth += 1
            cur.append(ch)
        elif ch == "]":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "|" and depth == 0:
            part = "".join(cur).strip()
            if part:
                parts.append(part)
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _tokenize_xpath(expr: str) -> list[tuple[bool, str]]:
    """Split an XPath path into `(recursive, step_str)` pairs."""
    tokens: list[tuple[bool, str]] = []
    i = 0
    n = len(expr)
    while i < n:
        recursive = False
        if expr[i : i + 2] == "//":
            recursive = True
            i += 2
        elif expr[i] == "/":
            i += 1
        start = i
        depth = 0
        quote_ch = ""
        while i < n:
            ch = expr[i]
            if quote_ch:
                if ch == quote_ch:
                    quote_ch = ""
            elif ch in ("'", '"'):
                quote_ch = ch
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth = max(0, depth - 1)
            elif ch == "/" and depth == 0:
                break
            i += 1
        step = expr[start:i].strip()
        if step:
            tokens.append((recursive, step))
    return tokens


def _same_tag_sibling_index(el: Any) -> int:
    idx = 0
    for sib in el.previous_siblings:
        if _is_tag(sib) and sib.name == el.name:
            idx += 1
    return idx + 1


def _matches_predicates(el: Any, preds: list[str]) -> bool:
    for p in preds:
        pred = p.strip()
        if _PRED_IDX_RE.match(pred):
            if _same_tag_sibling_index(el) != int(pred):
                return False
            continue
        m_eq = _PRED_ATTR_EQ_RE.match(pred)
        if m_eq:
            attr, val = m_eq.group(1), m_eq.group(2)
            raw_v = el.get(attr)
            if isinstance(raw_v, list):
                if val not in raw_v:
                    return False
            elif str(raw_v or "") != val:
                return False
            continue
        m_cnt = _PRED_CONTAINS_RE.match(pred)
        if m_cnt:
            attr, val = m_cnt.group(1), m_cnt.group(2)
            raw_v = el.get(attr)
            hay = " ".join(raw_v) if isinstance(raw_v, list) else str(raw_v or "")
            if val not in hay:
                return False
            continue
    return True


def _eval_single_xpath(root: Any, expr: str) -> list[Any]:
    clean = expr.strip()
    if not clean:
        return []
    if clean == "string(.)":
        return [root.get_text(" ", strip=True)]
    if clean.startswith("."):
        clean = clean[1:] or "/"

    tokens = _tokenize_xpath(clean)
    if not tokens:
        return []

    current: list[Any] = [root]
    for step_idx, (recursive, step) in enumerate(tokens):
        next_items: list[Any] = []
        seen_ids: set[int] = set()

        m = _STEP_RE.match(step)
        if not m:
            return []
        name = m.group(1)
        preds_raw = m.group(2) or ""
        preds = re.findall(r"\[([^\]]+)\]", preds_raw)

        for item in current:
            if not _is_tag(item):
                continue
            if name == "text()":
                txt = item.get_text(" ", strip=True) if recursive else "".join(
                    str(c).strip() for c in item.children if not _is_tag(c)
                ).strip()
                if txt:
                    next_items.append(txt)
                continue
            if name.startswith("@"):
                attr = name[1:]
                val = item.get(attr)
                if val is not None:
                    out_s = " ".join(val) if isinstance(val, list) else str(val)
                    if out_s:
                        next_items.append(out_s)
                continue

            found = item.find_all(True if name == "*" else name, recursive=recursive)
            if (
                step_idx == 0
                and recursive
                and item.name not in ("[document]", "html", "body")
                and (name == "*" or item.name == name)
            ):
                found = [item, *found]
            for cand in found:
                if _is_tag(cand) and _matches_predicates(cand, preds):
                    oid = id(cand)
                    if oid not in seen_ids:
                        seen_ids.add(oid)
                        next_items.append(cand)
        current = next_items
        if not current:
            break
    return current


def eval_xpath(node: Any, expr: str) -> list[Any]:
    """Evaluate a practical XPath subset (`//`, `/`, `[N]`, `[@attr='']`, `contains()`, `/@attr`, `/text()`, `|`)."""
    clean = str(expr or "").strip()
    if not clean or node is None:
        return []
    out: list[Any] = []
    for branch in _split_union_expr(clean):
        out.extend(_eval_single_xpath(node, branch))
    return out


def xpath_first_text(node: Any, expr: str) -> str:
    for item in eval_xpath(node, expr):
        if _is_tag(item):
            txt = item.get_text(" ", strip=True)
            if txt:
                return txt
        elif isinstance(item, str) and item.strip():
            return item.strip()
    return ""


def xpath_first_href(node: Any, expr: str, base_url: str = "") -> str:
    for item in eval_xpath(node, expr):
        if _is_tag(item):
            raw = str(item.get("href") or item.get("src") or "").strip()
            if raw:
                return urljoin(base_url, raw) if base_url else raw
        elif isinstance(item, str) and item.strip():
            return urljoin(base_url, item.strip()) if base_url else item.strip()
    return ""


def eval_json_path(data: Any, expr: str) -> Any:
    """Evaluate lightweight JSONPath such as `$.info.rows[*]` or `$.vod_name`."""
    clean = str(expr or "").strip()
    if not clean:
        return None
    if clean == "$":
        return data
    if clean.startswith("$"):
        clean = clean[1:]
    parts = [p for p in re.findall(r"([a-zA-Z0-9_$-]+|\[\*\]|\[\d+\])", clean) if p]
    cur: Any = data
    for tok in parts:
        if tok == "[*]":
            if not isinstance(cur, list):
                return []
            continue
        if tok.startswith("[") and tok.endswith("]"):
            idx = int(tok[1:-1])
            if isinstance(cur, list) and 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                return None
            continue
        if isinstance(cur, list):
            cur = [el.get(tok) for el in cur if isinstance(el, dict) and tok in el]
        elif isinstance(cur, dict):
            cur = cur.get(tok)
        else:
            return None
    return cur

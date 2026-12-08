"""Kazumi-compatible JSON rule store, concurrent online search/episode parser, and HLS playlist rewriter."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any, Callable
from urllib.parse import quote, unquote, urlencode, urljoin

import requests

from spatial_album.acquire.kazumi_xpath import (
    eval_json_path,
    eval_xpath,
    parse_html,
    validate_public_http_url,
    xpath_first_href,
    xpath_first_text,
)

logger = logging.getLogger("spatial_album.acquire.kazumi")

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_DIRECT_MEDIA_RE = re.compile(r"(https?:\\?/\\?/[^\s'\"<>]+?\.(?:m3u8|mp4)(?:\?[^\s'\"<>]*)?)", re.IGNORECASE)
_PLAYER_AAAA_RE = re.compile(r"var\s+player_aaaa\s*=\s*(\{.*?\})\s*(?:;|</script>)", re.DOTALL | re.IGNORECASE)
_IFRAME_SRC_RE = re.compile(r"""<iframe[^>]+src\s*=\s*['"]([^'"]+)['"]""", re.IGNORECASE)
_M3U8_URI_ATTR_RE = re.compile(r"""URI=(['"])([^'"]+)\1""")
_AD_HINT_RE = re.compile(r"(doubleclick|googlesyndication|google-analytics|cnzz\.com|hm\.baidu)", re.IGNORECASE)


def _is_direct_media(url: str) -> str:
    low = str(url or "").lower().split("?", 1)[0]
    if low.endswith(".m3u8") or ".m3u8" in str(url or "").lower():
        return "hls"
    if low.endswith(".mp4"):
        return "mp4"
    return ""


def rewrite_m3u8_playlist(
    content: str,
    base_url: str,
    *,
    proxy_prefix: str = "/api/v1/acquire/online/proxy",
    referer: str = "",
    ua: str = "",
) -> str:
    """Rewrite HLS playlist segment/key/sub-playlist URIs to go through controlled proxy."""
    suffix = ""
    if referer:
        suffix += f"&referer={quote(referer, safe='')}"
    if ua:
        suffix += f"&ua={quote(ua, safe='')}"

    def _proxify(raw_uri: str) -> str:
        abs_u = urljoin(base_url, raw_uri.strip())
        return f"{proxy_prefix}?url={quote(abs_u, safe='')}{suffix}"

    out_lines: list[str] = []
    for raw_ln in str(content or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            out_lines.append("")
            continue
        if ln.startswith("#"):
            if "URI=" in ln:
                ln = _M3U8_URI_ATTR_RE.sub(lambda m: f'URI={m.group(1)}{_proxify(m.group(2))}{m.group(1)}', ln)
            out_lines.append(ln)
        else:
            out_lines.append(_proxify(ln))
    return "\n".join(out_lines) + ("\n" if content.endswith("\n") else "")


class KazumiRuleStore:
    """Thread-safe JSON persistence for imported/synced Kazumi online anime rules."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.rules_file = self.data_dir / "kazumi_rules.json"
        self._lock = threading.RLock()

    def _load_raw(self) -> list[dict[str, Any]]:
        if not self.rules_file.is_file():
            return []
        try:
            data = json.loads(self.rules_file.read_text(encoding="utf-8"))
            return [r for r in data if isinstance(r, dict) and r.get("name")] if isinstance(data, list) else []
        except Exception as exc:
            logger.warning("Failed reading %s: %s", self.rules_file, exc)
            return []

    def _write_raw(self, rules: list[dict[str, Any]]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.rules_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.rules_file)

    def list_rules(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            rules = [{**r, "enabled": bool(r.get("enabled", True))} for r in self._load_raw()]
        return [r for r in rules if r["enabled"]] if enabled_only else rules

    def get_rule(self, name: str) -> dict[str, Any] | None:
        target = str(name or "").strip().lower()
        for r in self.list_rules():
            if str(r.get("name") or "").strip().lower() == target:
                return r
        return None

    def import_rules(self, raw: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
        incoming = [raw] if isinstance(raw, dict) else (list(raw) if isinstance(raw, list) else [])
        valid: list[dict[str, Any]] = []
        for item in incoming:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            has_entry = bool(item.get("searchURL") or item.get("searchApiConfig") or item.get("baseURL"))
            if name and has_entry:
                valid.append({**item, "name": name, "enabled": bool(item.get("enabled", True))})
        if not valid:
            raise ValueError("未检测到有效的 Kazumi JSON 规则（缺少 name 或 searchURL/searchApiConfig）")

        with self._lock:
            existing = self._load_raw()
            by_key = {str(r.get("name") or "").strip().lower(): r for r in existing}
            added = updated = 0
            for rule in valid:
                k = rule["name"].lower()
                if k in by_key:
                    updated += 1
                else:
                    added += 1
                by_key[k] = rule
            merged = list(by_key.values())
            self._write_raw(merged)
        return {"ok": True, "added": added, "updated": updated, "total": len(merged), "rules": merged}

    def toggle_rule(self, name: str, enabled: bool) -> dict[str, Any] | None:
        target = str(name or "").strip().lower()
        with self._lock:
            rules = self._load_raw()
            updated_rule: dict[str, Any] | None = None
            for r in rules:
                if str(r.get("name") or "").strip().lower() == target:
                    r["enabled"] = bool(enabled)
                    updated_rule = {**r}
                    break
            if updated_rule is None:
                return None
            self._write_raw(rules)
        return updated_rule

    def delete_rule(self, name: str) -> bool:
        target = str(name or "").strip().lower()
        with self._lock:
            rules = self._load_raw()
            kept = [r for r in rules if str(r.get("name") or "").strip().lower() != target]
            if len(kept) == len(rules):
                return False
            self._write_raw(kept)
        return True

    def sync_from_index(
        self,
        index_url: str,
        *,
        selected_names: list[str] | None = None,
        proxy: str = "",
        limit: int = 8,
    ) -> dict[str, Any]:
        safe_index = validate_public_http_url(index_url)
        sess = requests.Session()
        proxies = {"http": proxy, "https": proxy} if proxy else None
        headers = {"User-Agent": _DEFAULT_UA}

        def _get_json(u: str) -> Any:
            try:
                r = sess.get(u, headers=headers, proxies=proxies, timeout=10)
                if r.status_code == 200:
                    return r.json()
            except Exception:
                if proxies is not None:
                    sess_direct = requests.Session()
                    sess_direct.trust_env = False
                    r2 = sess_direct.get(u, headers=headers, timeout=10)
                    if r2.status_code == 200:
                        return r2.json()
                raise
            raise RuntimeError(f"拉取规则索引失败 ({u})")

        index_data = _get_json(safe_index)
        if not isinstance(index_data, list):
            raise ValueError("规则索引格式无效（期望 JSON 数组）")

        want = [str(n).strip().lower() for n in (selected_names or []) if str(n).strip()]
        picked_names: list[str] = []
        if want:
            avail = {str(it.get("name") or "").strip().lower(): str(it.get("name") or "").strip() for it in index_data if isinstance(it, dict)}
            for w in want:
                if w in avail:
                    picked_names.append(avail[w])
        else:
            for it in index_data:
                if isinstance(it, dict) and it.get("name"):
                    picked_names.append(str(it["name"]).strip())
                    if len(picked_names) >= max(1, min(20, int(limit or 8))):
                        break

        base_dir = safe_index.rsplit("/", 1)[0] + "/"
        fetched_rules: list[dict[str, Any]] = []
        errors: list[str] = []
        for rname in picked_names:
            rurl = urljoin(base_dir, f"{quote(rname)}.json")
            try:
                validate_public_http_url(rurl)
                rule_obj = _get_json(rurl)
                if isinstance(rule_obj, dict):
                    fetched_rules.append(rule_obj)
            except Exception as exc:
                errors.append(f"{rname}: {exc}")

        if not fetched_rules:
            raise RuntimeError(f"未能拉取到任何可用规则: {'; '.join(errors) or '索引为空'}")
        res = self.import_rules(fetched_rules)
        res["errors"] = errors
        res["synced_names"] = [r["name"] for r in fetched_rules]
        return res


class KazumiEngine:
    """Execute Kazumi JSON rules across XPath HTML scraping and JSON API v9 endpoints."""

    def __init__(self, rule_store: KazumiRuleStore, *, proxy_getter: Callable[[], str] | None = None) -> None:
        self.rule_store = rule_store
        self.proxy_getter = proxy_getter or (lambda: "")

    def _http_fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
    ) -> requests.Response:
        safe_url = validate_public_http_url(url)
        proxy = str(self.proxy_getter() or "").strip()
        hdrs = {"User-Agent": _DEFAULT_UA, **(headers or {})}
        attempts: list[dict[str, str] | None] = [{"http": proxy, "https": proxy}, None] if proxy else [None]
        last_exc: Exception | None = None
        for px in attempts:
            sess = requests.Session()
            if px is None:
                sess.trust_env = False
            try:
                resp = sess.request(
                    method.upper(),
                    safe_url,
                    params=params,
                    data=data,
                    headers=hdrs,
                    proxies=px,
                    timeout=timeout,
                    allow_redirects=True,
                )
                return resp
            except Exception as exc:
                last_exc = exc
                continue
        raise RuntimeError(f"请求在线源失败 ({safe_url}): {last_exc}")

    @staticmethod
    def _render_request_spec(spec: dict[str, Any], replacements: dict[str, str]) -> tuple[str, str, dict[str, Any], dict[str, str]]:
        req = spec.get("request") if isinstance(spec.get("request"), dict) else {}
        method = str(req.get("method") or "GET").upper()
        url = str(req.get("url") or "")
        for k, v in replacements.items():
            url = url.replace(k, quote(v, safe="") if k == "@keyword" and "://" in url else v)
        query_out: dict[str, Any] = {}
        if isinstance(req.get("query"), dict):
            for qk, qv in req["query"].items():
                val = str(qv)
                for k, v in replacements.items():
                    val = val.replace(k, v)
                query_out[str(qk)] = val
        hdrs = {str(k): str(v) for k, v in (req.get("headers") or {}).items()} if isinstance(req.get("headers"), dict) else {}
        return method, url, query_out, hdrs

    def _search_single_rule(self, rule: dict[str, Any], query: str) -> list[dict[str, Any]]:
        rname = str(rule.get("name") or "")
        base_url = str(rule.get("baseURL") or "")
        hdrs = {"User-Agent": str(rule.get("userAgent") or _DEFAULT_UA)}
        if rule.get("referer"):
            hdrs["Referer"] = str(rule["referer"])

        if str(rule.get("searchMode") or "").lower() == "api" and isinstance(rule.get("searchApiConfig"), dict):
            scfg = rule["searchApiConfig"]
            method, url, qparams, rhdrs = self._render_request_spec(scfg, {"@keyword": query})
            resp = self._http_fetch(url, method=method, params=qparams if method == "GET" else None, data=qparams if method != "GET" else None, headers={**hdrs, **rhdrs})
            if resp.status_code != 200:
                return []
            payload = resp.json()
            rows = eval_json_path(payload, str(scfg.get("listPath") or "$[*]"))
            if not isinstance(rows, list):
                return []
            out: list[dict[str, Any]] = []
            tpl = str(scfg.get("sourceTemplate") or "")
            for row in rows[:24]:
                title = str(eval_json_path(row, str(scfg.get("namePath") or "$.name")) or "").strip()
                src_raw = str(eval_json_path(row, str(scfg.get("sourcePath") or "$.id")) or "").strip()
                if not title or not src_raw:
                    continue
                source_url = tpl.replace("@source", src_raw).replace("{source}", src_raw) if tpl else src_raw
                out.append({"rule_name": rname, "title": title, "source_url": source_url, "mode": "api"})
            return out

        surl_tpl = str(rule.get("searchURL") or "").strip()
        if not surl_tpl:
            return []
        use_post = bool(rule.get("usePost", False))
        surl = surl_tpl.replace("@keyword", quote(query, safe=""))
        resp = self._http_fetch(surl, method="POST" if use_post else "GET", headers=hdrs)
        if resp.status_code != 200:
            return []
        soup = parse_html(resp.text)
        nodes = eval_xpath(soup, str(rule.get("searchList") or ""))
        out_html: list[dict[str, Any]] = []
        for node in nodes[:24]:
            title = xpath_first_text(node, str(rule.get("searchName") or "")) or xpath_first_text(node, "//h5/a|//h4/a|//a")
            href = xpath_first_href(node, str(rule.get("searchResult") or ""), base_url=base_url or surl) or xpath_first_href(node, "//a", base_url=base_url or surl)
            if title and href:
                out_html.append({"rule_name": rname, "title": title, "source_url": href, "mode": "xpath"})
        return out_html

    def search(self, query: str, *, rule_names: list[str] | None = None) -> dict[str, Any]:
        clean_q = str(query or "").strip()
        if not clean_q:
            raise ValueError("检索关键词不能为空")
        rules = self.rule_store.list_rules(enabled_only=True)
        if rule_names:
            want = {n.strip().lower() for n in rule_names if n.strip()}
            rules = [r for r in rules if r["name"].lower() in want]
        if not rules:
            return {"success": True, "query": clean_q, "items": [], "rule_stats": []}

        items: list[dict[str, Any]] = []
        stats: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=min(6, len(rules))) as pool:
            futs = {pool.submit(self._search_single_rule, r, clean_q): r["name"] for r in rules}
            for fut in as_completed(futs):
                rname = futs[fut]
                try:
                    found = fut.result()
                    items.extend(found)
                    stats.append({"rule": rname, "ok": True, "count": len(found)})
                except Exception as exc:
                    stats.append({"rule": rname, "ok": False, "count": 0, "error": str(exc)})
        q_low = clean_q.lower()

        def _sort_key(it: dict[str, Any]) -> tuple[int, int, str]:
            mode_rank = 0 if str(it.get("mode") or "") == "api" else 1
            t_low = str(it.get("title") or "").strip().lower()
            if t_low == q_low:
                match_rank = 0
            elif q_low in t_low:
                match_rank = 1
            else:
                match_rank = 2
            return (mode_rank, match_rank, t_low)

        items.sort(key=_sort_key)
        return {"success": True, "query": clean_q, "items": items, "rule_stats": stats}

    def get_chapters(self, rule_name: str, source_url: str) -> dict[str, Any]:
        rule = self.rule_store.get_rule(rule_name)
        if not rule:
            raise FileNotFoundError(f"在线规则不存在: {rule_name}")
        hdrs = {"User-Agent": str(rule.get("userAgent") or _DEFAULT_UA)}
        if rule.get("referer"):
            hdrs["Referer"] = str(rule["referer"])

        if str(rule.get("chapterMode") or "").lower() == "api" and isinstance(rule.get("chapterApiConfig"), dict):
            ccfg = rule["chapterApiConfig"]
            method, url, qparams, rhdrs = self._render_request_spec(ccfg, {"@source": str(source_url)})
            resp = self._http_fetch(url, method=method, params=qparams if method == "GET" else None, headers={**hdrs, **rhdrs})
            if resp.status_code != 200:
                raise RuntimeError(f"获取剧集目录失败 (HTTP {resp.status_code})")
            data = resp.json()
            fmt = str(ccfg.get("format") or "delimited").lower()
            roads_api: list[dict[str, Any]] = []
            if fmt == "nested":
                roads_path = str(ccfg.get("roadsPath") or "").strip()
                road_name_path = str(ccfg.get("roadNamePath") or "").strip()
                eps_path = str(ccfg.get("episodesPath") or "$.data[*]").strip()
                ep_name_path = str(ccfg.get("episodeNamePath") or "$.name").strip()
                ep_url_path = str(ccfg.get("episodeUrlPath") or "$.url").strip()
                road_objs = eval_json_path(data, roads_path) if roads_path else [data]
                if not isinstance(road_objs, list):
                    road_objs = [road_objs] if road_objs is not None else []
                for idx, robj in enumerate(road_objs):
                    ep_rows = eval_json_path(robj, eps_path)
                    if not isinstance(ep_rows, list):
                        continue
                    eps: list[dict[str, Any]] = []
                    for ep_idx, erow in enumerate(ep_rows, start=1):
                        ep_t = str(eval_json_path(erow, ep_name_path) or f"第 {ep_idx} 集").strip()
                        ep_u = str(eval_json_path(erow, ep_url_path) or "").strip() if ep_url_path else ""
                        if ep_u:
                            eps.append({"index": ep_idx, "title": ep_t, "url": ep_u})
                    if eps:
                        r_t = str(eval_json_path(robj, road_name_path) or "").strip() if road_name_path else ""
                        roads_api.append({"name": r_t or f"线路 {idx + 1}", "episodes": eps})
                return {"success": True, "rule_name": rule["name"], "roads": roads_api}

            names_raw = str(eval_json_path(data, str(ccfg.get("roadNamesPath") or "")) or "")
            eps_raw = str(eval_json_path(data, str(ccfg.get("roadEpisodesPath") or "")) or "")
            r_sep = str(ccfg.get("roadSeparator") or "$$$")
            e_sep = str(ccfg.get("episodeSeparator") or "#")
            f_sep = str(ccfg.get("fieldSeparator") or "$")
            road_names = names_raw.split(r_sep) if names_raw else []
            road_chunks = eps_raw.split(r_sep) if eps_raw else []
            for idx, chunk in enumerate(road_chunks):
                eps = []
                for ep_idx, pair in enumerate([x for x in chunk.split(e_sep) if x.strip()], start=1):
                    parts = pair.split(f_sep, 1)
                    ep_title = parts[0].strip() if len(parts) == 2 else f"第 {ep_idx} 集"
                    ep_url = parts[1].strip() if len(parts) == 2 else parts[0].strip()
                    if ep_url:
                        eps.append({"index": ep_idx, "title": ep_title, "url": ep_url})
                if eps:
                    r_title = road_names[idx].strip() if idx < len(road_names) and road_names[idx].strip() else f"线路 {idx + 1}"
                    roads_api.append({"name": r_title, "episodes": eps})
            return {"success": True, "rule_name": rule["name"], "roads": roads_api}

        base_url = str(rule.get("baseURL") or source_url)
        resp = self._http_fetch(source_url, headers=hdrs)
        if resp.status_code != 200:
            raise RuntimeError(f"拉取详情页失败 (HTTP {resp.status_code})")
        soup = parse_html(resp.text)
        road_nodes = eval_xpath(soup, str(rule.get("chapterRoads") or ""))
        roads_html: list[dict[str, Any]] = []
        ep_expr = str(rule.get("chapterResult") or "//a")
        for idx, rnode in enumerate(road_nodes, start=1):
            anchors = [a for a in eval_xpath(rnode, ep_expr) if getattr(a, "name", None) or isinstance(a, str)]
            eps_h: list[dict[str, Any]] = []
            for ep_idx, a in enumerate(anchors, start=1):
                if isinstance(a, str):
                    continue
                href = urljoin(base_url, str(a.get("href") or "").strip())
                txt = a.get_text(" ", strip=True) or f"第 {ep_idx} 集"
                if href:
                    eps_h.append({"index": ep_idx, "title": txt, "url": href})
            if eps_h:
                roads_html.append({"name": f"线路 {idx}", "episodes": eps_h})
        return {"success": True, "rule_name": rule["name"], "roads": roads_html}

    @staticmethod
    def _extract_media_from_html(html: str, page_url: str) -> tuple[str, str]:
        m_aaaa = _PLAYER_AAAA_RE.search(html or "")
        if m_aaaa:
            try:
                pdata = json.loads(m_aaaa.group(1))
                raw_u = str(pdata.get("url") or "").strip()
                enc = str(pdata.get("encrypt") or "0")
                if enc == "1":
                    raw_u = unquote(raw_u)
                elif enc == "2":
                    raw_u = unquote(base64.b64decode(raw_u).decode("utf-8", errors="replace"))
                if raw_u.startswith(("http://", "https://")) and not _AD_HINT_RE.search(raw_u):
                    st = _is_direct_media(raw_u) or "hls"
                    return raw_u, st
            except Exception as exc:
                logger.debug("Parse player_aaaa failed: %s", exc)

        for cand in _DIRECT_MEDIA_RE.findall(html or ""):
            cleaned = cand.replace("\\/", "/").strip()
            if not _AD_HINT_RE.search(cleaned):
                return cleaned, _is_direct_media(cleaned) or "hls"
        return "", ""

    def resolve_stream(self, rule_name: str, episode_url: str) -> dict[str, Any]:
        rule = self.rule_store.get_rule(rule_name)
        if not rule:
            raise FileNotFoundError(f"在线规则不存在: {rule_name}")
        ua = str(rule.get("userAgent") or _DEFAULT_UA)
        ref = str(rule.get("referer") or rule.get("baseURL") or "")

        direct_t = _is_direct_media(episode_url)
        if direct_t and episode_url.startswith(("http://", "https://")):
            validate_public_http_url(episode_url)
            return {"success": True, "stream_url": episode_url, "stream_type": direct_t, "referer": ref, "user_agent": ua, "page_url": episode_url}

        target_url = episode_url
        ccfg = rule.get("chapterApiConfig") if isinstance(rule.get("chapterApiConfig"), dict) else {}
        if isinstance(ccfg.get("episodePage"), dict):
            _, ep_page_url, qparams, _ = self._render_request_spec({"request": ccfg["episodePage"]}, {"@episodeUrl": episode_url})
            if ep_page_url:
                sep = "&" if "?" in ep_page_url else "?"
                target_url = f"{ep_page_url}{sep}{urlencode(qparams)}" if qparams else ep_page_url

        resp = self._http_fetch(target_url, headers={"User-Agent": ua, **({"Referer": ref} if ref else {})})
        if resp.status_code != 200:
            return {"success": False, "error": f"播放页返回 HTTP {resp.status_code}", "page_url": target_url}

        media_url, stype = self._extract_media_from_html(resp.text, str(resp.url))
        if not media_url:
            m_iframe = _IFRAME_SRC_RE.search(resp.text)
            if m_iframe:
                iframe_url = urljoin(str(resp.url), m_iframe.group(1).strip())
                try:
                    sub_resp = self._http_fetch(iframe_url, headers={"User-Agent": ua, "Referer": str(resp.url)})
                    if sub_resp.status_code == 200:
                        media_url, stype = self._extract_media_from_html(sub_resp.text, str(sub_resp.url))
                        if media_url:
                            ref = str(sub_resp.url)
                except Exception as exc:
                    logger.debug("Follow iframe %s failed: %s", iframe_url, exc)

        if not media_url:
            return {"success": False, "error": "未能从播放页静态提取直链（可能需 WebView/人机验证），可点击原站打开", "page_url": target_url}

        validate_public_http_url(media_url)
        return {"success": True, "stream_url": media_url, "stream_type": stype, "referer": ref or target_url, "user_agent": ua, "page_url": target_url}

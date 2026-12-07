"""Injectable, mockable TMDB API v3 client shared across album & organizer tools."""

from __future__ import annotations

from typing import Any, Callable
from urllib.parse import quote

import httpx

TMDB_IMAGE_BASE_POSTER = "https://image.tmdb.org/t/p/w500"
TMDB_IMAGE_BASE_ORIGINAL = "https://image.tmdb.org/t/p/original"

_COUNTRY_ZH_MAP = {
    "CN": "中国大陆",
    "HK": "中国香港",
    "TW": "中国台湾",
    "US": "美国",
    "GB": "英国",
    "UK": "英国",
    "JP": "日本",
    "KR": "韩国",
    "FR": "法国",
    "DE": "德国",
    "CA": "加拿大",
    "AU": "澳大利亚",
    "NZ": "新西兰",
    "IT": "意大利",
    "ES": "西班牙",
    "IN": "印度",
    "TH": "泰国",
    "RU": "俄罗斯",
    "NL": "荷兰",
    "FI": "芬兰",
    "CZ": "捷克",
    "IR": "伊朗",
    "ZA": "南非",
}


class TmdbClient:
    """Thin TMDB HTTP v3 client parameterized by explicit `api_key` and `proxy`."""

    def __init__(
        self,
        api_key: str,
        *,
        proxy: str | None = None,
        timeout: float = 6.0,
        get_json: Callable[[str], Any] | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.proxy = (proxy or "").strip() or None
        self.timeout = timeout
        self._get_json = get_json

    def _fetch_json(self, url: str) -> Any | None:
        if self._get_json is not None:
            return self._get_json(url)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
        }
        proxies: tuple[str | None, ...] = (self.proxy, None) if self.proxy else (None,)
        for proxy in proxies:
            try:
                with httpx.Client(timeout=self.timeout, proxy=proxy, follow_redirects=True) as cli:
                    r = cli.get(url, headers=headers)
                    if r.status_code == 200:
                        return r.json()
            except Exception:
                continue
        return None

    def search(
        self,
        query: str,
        year: str = "",
        endpoint: str = "multi",
        *,
        languages: tuple[str, ...] = ("zh-CN", "en-US"),
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Search TMDB (`multi`, `movie`, or `tv`) and normalize candidate dictionaries."""
        q = (query or "").strip()
        if not self.api_key or not q:
            return []

        out: list[dict[str, Any]] = []
        for lang in languages:
            url = (
                f"https://api.themoviedb.org/3/search/{endpoint}"
                f"?api_key={self.api_key}&query={quote(q)}&language={lang}"
            )
            if year and endpoint in ("movie", "tv"):
                url += f"&{'year' if endpoint == 'movie' else 'first_air_date_year'}={quote(year)}"
            data = self._fetch_json(url)
            if not data or not data.get("results"):
                continue
            for item in data["results"]:
                mtype = item.get("media_type") or endpoint
                if mtype not in ("movie", "tv"):
                    continue
                rdate = item.get("release_date") or item.get("first_air_date") or ""
                iyr = rdate[:4] if len(rdate) >= 4 else ""
                if year and iyr and iyr != year:
                    continue
                poster_p = item.get("poster_path")
                back_p = item.get("backdrop_path")
                out.append({
                    "source": "tmdb",
                    "source_id": item.get("id"),
                    "media_type": mtype,
                    "title": (item.get("title") or item.get("name") or "").strip(),
                    "original_title": (item.get("original_title") or item.get("original_name") or "").strip(),
                    "year": iyr,
                    "rating": round(float(item.get("vote_average") or 0), 1),
                    "overview": (item.get("overview") or "").strip(),
                    "poster_url": f"{TMDB_IMAGE_BASE_POSTER}{poster_p}" if poster_p else "",
                    "fanart_url": f"{TMDB_IMAGE_BASE_ORIGINAL}{back_p}" if back_p else "",
                })
                if len(out) >= limit:
                    return out
            if out:
                return out
        return out

    def search_raw_movie(
        self,
        query: str,
        year: str | None = None,
        *,
        language: str = "zh-CN",
    ) -> dict[str, Any] | None:
        """Search TMDB movies and return the top raw item, falling back without year filter."""
        q = (query or "").strip()
        if not self.api_key or not q:
            return None
        base = f"https://api.themoviedb.org/3/search/movie?api_key={self.api_key}&query={quote(q)}&language={language}"
        if year:
            data = self._fetch_json(f"{base}&year={quote(str(year))}")
            if data and data.get("results"):
                return data["results"][0]
        data = self._fetch_json(base)
        if data and data.get("results"):
            return data["results"][0]
        return None

    def search_person(self, name: str) -> dict[str, Any] | None:
        """Look up a TMDB person profile (biography, original name, portrait URL)."""
        q = (name or "").strip()
        if not self.api_key or not q:
            return None
        for lang in ("zh-CN", "en-US"):
            url = f"https://api.themoviedb.org/3/search/person?api_key={self.api_key}&query={quote(q)}&language={lang}"
            data = self._fetch_json(url)
            results = (data or {}).get("results") or []
            if not results:
                continue
            top = results[0]
            pid = top.get("id")
            detail = (
                self._fetch_json(f"https://api.themoviedb.org/3/person/{pid}?api_key={self.api_key}&language={lang}")
                if pid
                else None
            ) or {}
            profile_p = detail.get("profile_path") or top.get("profile_path")
            aka = [str(x).strip() for x in (detail.get("also_known_as") or []) if str(x).strip()]
            orig = str(top.get("original_name") or detail.get("name") or (aka[0] if aka else "")).strip()
            return {
                "person_id": pid,
                "name": str(detail.get("name") or top.get("name") or q).strip(),
                "original_name": orig,
                "biography": str(detail.get("biography") or "").strip(),
                "birthday": str(detail.get("birthday") or "").strip(),
                "place_of_birth": str(detail.get("place_of_birth") or "").strip(),
                "profile_url": f"{TMDB_IMAGE_BASE_POSTER}{profile_p}" if profile_p else "",
            }
        return None

    def get_person_credits(self, person_id: int | str, *, limit: int = 36) -> list[dict[str, Any]]:
        """Fetch combined movie/TV credits for a TMDB person, deduplicated and ranked by popularity."""
        if not self.api_key or not person_id:
            return []
        url = (
            f"https://api.themoviedb.org/3/person/{person_id}/combined_credits"
            f"?api_key={self.api_key}&language=zh-CN"
        )
        data = self._fetch_json(url)
        if not isinstance(data, dict):
            return []

        exclude_genres = {10767, 10763, 10764}  # Talk, News, Reality TV noise
        self_role_re = r"\b(?:himself|herself|self|guest|panelist|presenter|host)\b"
        merged: dict[tuple[str, int], dict[str, Any]] = {}

        def _ingest(items: list[dict[str, Any]], is_director: bool) -> None:
            for item in items:
                mtype = str(item.get("media_type") or "")
                tid = item.get("id")
                if mtype not in ("movie", "tv") or not tid:
                    continue
                if is_director and str(item.get("job") or "") != "Director":
                    continue
                gids = set(item.get("genre_ids") or [])
                if gids & exclude_genres:
                    continue
                title = str(item.get("title") or item.get("name") or "").strip()
                if not title:
                    continue
                char_name = str(item.get("character") or "").strip()
                if not is_director and char_name and __import__("re").search(self_role_re, char_name, __import__("re").I):
                    continue
                if not is_director and 99 in gids and not char_name:
                    continue
                rdate = str(item.get("release_date") or item.get("first_air_date") or "")
                yr = rdate[:4] if len(rdate) >= 4 else ""
                pp = item.get("poster_path")
                key = (mtype, int(tid))
                role_label = "导演" if is_director else "演员"
                if key in merged:
                    if role_label not in merged[key]["roles"]:
                        merged[key]["roles"].append(role_label)
                    continue
                merged[key] = {
                    "tmdb_id": int(tid),
                    "media_type": mtype,
                    "title": title,
                    "original_title": str(item.get("original_title") or item.get("original_name") or "").strip(),
                    "year": yr,
                    "rating": round(float(item.get("vote_average") or 0), 1),
                    "vote_count": int(item.get("vote_count") or 0),
                    "popularity": float(item.get("popularity") or 0),
                    "poster_url": f"{TMDB_IMAGE_BASE_POSTER}{pp}" if pp else "",
                    "roles": [role_label],
                    "character": char_name,
                    "overview": str(item.get("overview") or "").strip(),
                }

        _ingest(data.get("cast") or [], False)
        _ingest(data.get("crew") or [], True)

        ordered = sorted(
            merged.values(),
            key=lambda x: (
                1 if x["poster_url"] else 0,
                min(int(x["vote_count"] or 0), 2000) >= 100,
                round(float(x["rating"] or 0) * 1.5 + min(float(x["popularity"] or 0), 80.0) * 0.25, 2),
                int(x["vote_count"] or 0),
                x["year"],
            ),
            reverse=True,
        )
        return ordered[:limit]

    def get_details(
        self,
        item_id: int | str,
        media_type: str = "movie",
        *,
        language: str = "zh-CN",
    ) -> dict[str, Any] | None:
        """Fetch full TMDB item details including `credits`."""
        if not self.api_key or not item_id:
            return None
        mtype = "tv" if media_type == "tv" else "movie"
        url = (
            f"https://api.themoviedb.org/3/{mtype}/{item_id}"
            f"?api_key={self.api_key}&append_to_response=credits&language={language}"
        )
        det = self._fetch_json(url)
        return det if isinstance(det, dict) else None

    def enrich_candidate(self, cand: dict[str, Any]) -> dict[str, Any]:
        """Enrich a normalized TMDB search candidate with director, cast, genres, and runtime."""
        sid = cand.get("source_id")
        if cand.get("source") != "tmdb" or not sid:
            return cand
        mtype = "tv" if cand.get("media_type") == "tv" else "movie"
        det = self.get_details(sid, media_type=mtype)
        if not det:
            return cand

        credits = det.get("credits") or {}
        directors = [c["name"] for c in credits.get("crew", []) if c.get("job") == "Director" and c.get("name")]
        if not directors and det.get("created_by"):
            directors = [c["name"] for c in det["created_by"] if c.get("name")]
        actors = [c["name"] for c in credits.get("cast", [])[:10] if c.get("name")]
        genres = [g["name"] for g in det.get("genres", []) if g.get("name")]
        ep_rt = det.get("episode_run_time")
        runtime = det.get("runtime") or (ep_rt[0] if isinstance(ep_rt, list) and ep_rt else 0) or 0
        rdate = det.get("release_date") or det.get("first_air_date") or ""
        poster_p = det.get("poster_path")
        back_p = det.get("backdrop_path")
        countries: list[str] = []
        for pc in det.get("production_countries") or []:
            iso = str(pc.get("iso_3166_1") or "").upper()
            cname = _COUNTRY_ZH_MAP.get(iso) or str(pc.get("name") or iso).strip()
            if cname and cname not in countries:
                countries.append(cname)
        if not countries:
            for oc in det.get("origin_country") or []:
                iso = str(oc).upper()
                cname = _COUNTRY_ZH_MAP.get(iso) or iso
                if cname and cname not in countries:
                    countries.append(cname)

        tmdb_seasons = []
        if mtype == "tv":
            for s in det.get("seasons") or []:
                s_num = s.get("season_number")
                if s_num is None:
                    continue
                sp = s.get("poster_path")
                tmdb_seasons.append({
                    "season": int(s_num),
                    "title": str(s.get("name") or "").strip(),
                    "year": str(s.get("air_date") or "")[:4],
                    "poster_url": f"{TMDB_IMAGE_BASE_POSTER}{sp}" if sp else "",
                })

        coll = det.get("belongs_to_collection")
        collection_name = str(coll.get("name") or "").strip() if isinstance(coll, dict) else ""

        return {
            **cand,
            "title": (det.get("title") or det.get("name") or cand.get("title") or "").strip(),
            "original_title": (det.get("original_title") or det.get("original_name") or cand.get("original_title") or "").strip(),
            "year": rdate[:4] if len(rdate) >= 4 else cand.get("year", ""),
            "rating": round(float(det.get("vote_average") or cand.get("rating") or 0), 1),
            "runtime_min": int(runtime),
            "overview": (det.get("overview") or cand.get("overview") or "").strip(),
            "genres": genres,
            "directors": directors,
            "actors": actors,
            "country": ", ".join(countries),
            "collection_name": collection_name,
            "tmdb_seasons": tmdb_seasons,
            "poster_url": f"{TMDB_IMAGE_BASE_POSTER}{poster_p}" if poster_p else cand.get("poster_url", ""),
            "fanart_url": f"{TMDB_IMAGE_BASE_ORIGINAL}{back_p}" if back_p else cand.get("fanart_url", ""),
        }

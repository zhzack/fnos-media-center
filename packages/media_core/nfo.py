"""Standard Kodi / Emby / Jellyfin / fnOS Video XML NFO generator (pure stdlib)."""

from __future__ import annotations

from typing import Any
from xml.dom import minidom
from xml.etree import ElementTree as ET


def build_movie_nfo_bytes(
    metadata: dict[str, Any],
    poster_name: str = "poster.jpg",
    fanart_name: str = "fanart.jpg",
    *,
    stem_fallback: str = "",
    include_extended: bool = False,
) -> bytes:
    """Build pretty-printed UTF-8 XML bytes for `movie.nfo` or `<stem>.nfo`."""
    root = ET.Element("movie")
    title = str(metadata.get("title") or stem_fallback or "")
    ET.SubElement(root, "title").text = title
    ET.SubElement(root, "originaltitle").text = str(metadata.get("original_title") or "")
    if include_extended:
        ET.SubElement(root, "sorttitle").text = title
    ET.SubElement(root, "year").text = str(metadata.get("year") or "")
    if include_extended and metadata.get("release_date") is not None:
        ET.SubElement(root, "premiered").text = str(metadata.get("release_date") or "")

    rating = metadata.get("rating")
    if include_extended or rating:
        ET.SubElement(root, "rating").text = str(rating if rating is not None else 0.0)

    runtime_val = metadata.get("runtime_min") if "runtime_min" in metadata else metadata.get("runtime")
    if include_extended or runtime_val:
        ET.SubElement(root, "runtime").text = str(runtime_val if runtime_val is not None else 0)

    plot_text = str(metadata.get("overview") if metadata.get("overview") is not None else (metadata.get("plot") or ""))
    ET.SubElement(root, "plot").text = plot_text
    if include_extended:
        ET.SubElement(root, "outline").text = plot_text

    for d in metadata.get("directors") or []:
        ET.SubElement(root, "director").text = str(d)
    for g in metadata.get("genres") or []:
        ET.SubElement(root, "genre").text = str(g)
    raw_country = metadata.get("country") or metadata.get("countries") or ""
    if isinstance(raw_country, str):
        country_list = [c.strip() for c in raw_country.split(",") if c.strip()]
    else:
        country_list = [str(c).strip() for c in raw_country if str(c).strip()]
    for c in country_list:
        ET.SubElement(root, "country").text = c
    coll_name = str(metadata.get("collection_name") or metadata.get("set_name") or "").strip()
    if coll_name:
        set_el = ET.SubElement(root, "set")
        ET.SubElement(set_el, "name").text = coll_name
    for a in metadata.get("actors") or []:
        ae = ET.SubElement(root, "actor")
        ET.SubElement(ae, "name").text = str(a)
        if include_extended:
            ET.SubElement(ae, "role").text = "Actor"

    if include_extended:
        ET.SubElement(root, "thumb").text = poster_name
    ET.SubElement(root, "poster").text = poster_name
    ET.SubElement(root, "fanart").text = fanart_name
    if include_extended:
        ET.SubElement(root, "landscape").text = fanart_name
        if metadata.get("tmdb_id") is not None:
            ET.SubElement(root, "tmdbid").text = str(metadata.get("tmdb_id"))

    raw_xml = ET.tostring(root, encoding="utf-8")
    return minidom.parseString(raw_xml).toprettyxml(indent="  ", encoding="utf-8")


def build_movie_nfo(
    metadata: dict[str, Any],
    poster_name: str = "poster.jpg",
    fanart_name: str = "fanart.jpg",
    *,
    stem_fallback: str = "",
    include_extended: bool = False,
) -> str:
    """Build pretty-printed UTF-8 XML string for `movie.nfo` or `<stem>.nfo`."""
    return build_movie_nfo_bytes(
        metadata,
        poster_name=poster_name,
        fanart_name=fanart_name,
        stem_fallback=stem_fallback,
        include_extended=include_extended,
    ).decode("utf-8")

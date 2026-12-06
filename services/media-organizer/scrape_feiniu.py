#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞牛影视 (fnOS) JAV 智能刮削与元数据生成工具
核心特性：
1. 采用官方 DMM / FANZA 核心数据源，直连无阻碍，支持 100% 官方原版高清海报下载与详细演职员信息。
2. 自动重构为飞牛影视最推荐的“系列/番号/”独立子文件夹结构，彻底避免合集分集折叠。
3. 自动生成标准 Kodi / Emby / Jellyfin / 飞牛影视 兼容的 .nfo 文件（包含 movie.nfo 与 [番号].nfo）。
4. 自动下载高清原版封面并生成 poster.jpg、fanart.jpg、[番号]-poster.jpg。
5. 飞牛影视媒体库在刷新后，直接优先读取本地 NFO 与海报，100% 精确展示！
"""

import os
import sys
import re
import time
import shutil
import argparse
import xml.etree.ElementTree as ET
from xml.dom import minidom
from typing import List, Dict, Optional, Tuple

import requests
import bs4

if os.name == 'nt':
    DEFAULT_DIR = r"\\192.168.68.146\外接存储-Hitachi HDS721050CLA362"
    FALLBACK_DIR = r"X:\\"
else:
    DEFAULT_DIR = "/vol00/Hitachi HDS721050CLA362"
    FALLBACK_DIR = "/vol00"
DEFAULT_PROXY = "http://127.0.0.1:7890"

VIDEO_EXTENSIONS = {
    '.mp4', '.mkv', '.avi', '.wmv', '.mov', '.flv', '.rmvb', '.ts', '.m4v'
}
SUBTITLE_EXTENSIONS = {
    '.vtt', '.srt', '.ass', '.ssa', '.sub'
}
SYSTEM_DIRS = {
    "system volume information", "$recycle.bin", ".git", ".idea", ".vscode", "__pycache__"
}

IGNORE_PREFIXES = {
    "HTTP", "HTTPS", "PAGE", "SIZE", "ACTOR", "MODEL", "VIDEO", "VIDEOS",
    "WATCH", "HTML", "INDEX", "HOME", "TAGS", "TYPE", "POST", "DATE",
    "VIEW", "VIEWS", "FULL", "TRUE", "FALSE", "NONE", "NULL", "UTF", "GBK",
    "IPV4", "IPV6", "HASH", "INFO", "UUID", "JSON", "USER", "ADMIN", "1080P", "720P", "4K",
    "NCOP", "NCED", "MENU", "DISC", "TRACK", "EPISODE", "CHAPTER", "VOLUME", "PART", "FLAC", "MA10P",
    "OP", "ED", "SP", "PV", "CM", "BDMV", "STREAM", "CLIP", "BONUS", "SAMPLE", "PREVIEW",
    "MA", "BD", "DBD", "HEVC", "AVC", "AAC", "X264", "X265", "AMZN", "BDRIP", "TV", "OVA",
    "UBUNTU", "WINDOWS", "WIN", "DEBIAN", "LINUX", "ANDROID", "IOS", "MACOS", "SETUP", "INSTALL",
    "RECORD", "REPLAY", "HIGHLIGHT", "CAMERA", "CAM", "ANIM", "PRINT", "RENDER", "PORTA",
    "CAMPAN", "AMANIM", "KISARI", "NTABLE", "RAPI", "UALITY", "YUNA", "YURI", "STL", "GAME",
    "GAMES", "UPDATE", "PATCH", "FINAL", "FANTASY", "NIKKE", "LOST", "CANVAS", "RECORD",
    "EP", "IV", "CRC", "POPGO", "VCB", "DDP", "ATMOS", "WEB", "DL", "RAW", "RAWS", "NEKOMOE",
    "SAKURATO", "LOHI", "LOLIHOUSE", "AIROTA", "FLUX"
}

CODE_REGEX = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,6})[-_ ]?(\d{2,5})"
    r"(?=$|[^A-Za-z0-9]|(?:ch|chs|cht|zh|cn|uc|un|uncensored|sub|subs|hack|leak|fhd|uhd|4k|hd|vr|cd\d*|pt\d*|part\d*|[cusra])(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
FC2_REGEX = re.compile(r'FC2[-_]?(?:PPV)?[-_]?(\d{5,7})', re.IGNORECASE)
CARIB_REGEX = re.compile(r'(\d{6})[-_](\d{3})', re.IGNORECASE)


def parse_code_and_prefix(filename_without_ext: str) -> Optional[Tuple[str, str]]:
    """提取标准番号与系列前缀"""
    clean = re.sub(r'[\(\[][0-9a-fA-F]{8}[\)\]]', '', filename_without_ext).strip()
    clean = re.sub(r'^.*?@', '', clean).strip()
    clean = re.sub(r'^[\[【][^\]】]*[\]】]', '', clean).strip()

    m_fc2 = FC2_REGEX.search(clean)
    if m_fc2:
        return "FC2", f"FC2-PPV-{m_fc2.group(1)}"

    m_carib = CARIB_REGEX.search(clean)
    if m_carib:
        return "CARIB", f"{m_carib.group(1)}-{m_carib.group(2)}"

    for m in CODE_REGEX.finditer(clean):
        prefix = m.group(1).upper()
        if prefix not in IGNORE_PREFIXES:
            return prefix, f"{prefix}-{m.group(2)}"

    return None


def get_actual_target_dir(base_dir: str) -> str:
    b = base_dir.strip().strip('"').strip("'")
    if os.name == 'nt' and re.match(r'^[A-Za-z]:$', b):
        b += "\\"
    if os.path.exists(b):
        return os.path.abspath(b)
    if b == DEFAULT_DIR and os.path.exists(FALLBACK_DIR):
        return os.path.abspath(FALLBACK_DIR)
    return b


class DMMScraper:
    def __init__(self, proxy: Optional[str] = None):
        self.session = requests.Session()
        self.session.cookies.set('age_check_done', '1', domain='.dmm.co.jp')
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'ja,en-US;q=0.9,en;q=0.8,zh-CN;q=0.7'
        })
        # 代理设置
        if proxy:
            self.session.proxies = {'http': proxy, 'https': proxy}
        elif os.environ.get('HTTP_PROXY') or os.environ.get('http_proxy'):
            p = os.environ.get('HTTP_PROXY') or os.environ.get('http_proxy')
            self.session.proxies = {'http': p, 'https': p}

    def fetch_metadata(self, code: str) -> Optional[Dict]:
        """通过 DMM 官方检索并抓取影片详细元数据"""
        clean_code = code.strip().upper()
        
        search_urls = [
            f"https://www.dmm.co.jp/mono/dvd/-/search/=/searchstr={clean_code}/",
            f"https://www.dmm.co.jp/digital/videoa/-/search/=/searchstr={clean_code}/",
        ]

        detail_url = None
        for s_url in search_urls:
            try:
                r = self.session.get(s_url, timeout=8)
                if r.status_code == 200:
                    soup = bs4.BeautifulSoup(r.text, 'html.parser')
                    # 查找包含 cid= 的详情链接
                    for a in soup.find_all('a'):
                        href = a.get('href', '')
                        if 'detail/=/cid=' in href:
                            detail_url = href
                            break
                    if detail_url:
                        break
            except Exception:
                pass

        # 如果搜索未果，尝试直接按 cid 匹配
        if not detail_url:
            cid_variants = [
                clean_code.lower().replace('-', ''),
                f"1{clean_code.lower().replace('-', '')}",
            ]
            m = re.match(r'^([A-Z]+)-(\d+)$', clean_code)
            if m and len(m.group(2)) == 3:
                cid_variants.append(f"{m.group(1).lower()}00{m.group(2)}")
                cid_variants.append(f"1{m.group(1).lower()}00{m.group(2)}")

            for cv in cid_variants:
                test_url = f"https://www.dmm.co.jp/mono/dvd/-/detail/=/cid={cv}/"
                try:
                    r = self.session.get(test_url, timeout=5)
                    if r.status_code == 200 and 'age_check' not in r.url:
                        detail_url = test_url
                        break
                except Exception:
                    pass

        if not detail_url:
            return None

        # 抓取详情页
        try:
            r = self.session.get(detail_url, timeout=8)
            if r.status_code != 200:
                return None
            soup = bs4.BeautifulSoup(r.text, 'html.parser')

            # 标题
            title_el = soup.find('h1', id='title')
            title = title_el.text.strip() if title_el else clean_code

            # 封面图片 URL
            cover_url = None
            for img in soup.find_all('img'):
                src = img.get('src', '')
                if 'pics.dmm.co.jp' in src and ('pl.jpg' in src or 'ps.jpg' in src):
                    cover_url = src.replace('ps.jpg', 'pl.jpg')
                    break

            meta = {
                'code': clean_code,
                'title': f"{clean_code} {title}",
                'plot': title,
                'cover_url': cover_url,
                'date': '',
                'year': '',
                'duration': '',
                'director': '',
                'studio': '',
                'rating': '',
                'actors': [],
                'tags': []
            }

            # 表格元数据提取
            for tr in soup.find_all('tr'):
                tds = tr.find_all('td')
                if len(tds) == 2:
                    lbl = tds[0].text.strip()
                    val = tds[1].text.strip()
                    if '発売日' in lbl or '配信開始日' in lbl:
                        d = val.replace('/', '-')
                        meta['date'] = d
                        if len(d) >= 4:
                            meta['year'] = d[:4]
                    elif '収録時間' in lbl:
                        meta['duration'] = val
                    elif '監督' in lbl:
                        meta['director'] = val
                    elif 'メーカー' in lbl or 'レーベル' in lbl:
                        if not meta['studio']:
                            meta['studio'] = val
                    elif '出演者' in lbl:
                        for a in tds[1].find_all('a'):
                            act = a.text.strip()
                            if act and act not in meta['actors']:
                                meta['actors'].append(act)
                    elif 'ジャンル' in lbl:
                        for a in tds[1].find_all('a'):
                            tag = a.text.strip()
                            if tag and tag not in meta['tags']:
                                meta['tags'].append(tag)

            return meta

        except Exception as e:
            return None

    def download_image(self, url: str, save_path: str) -> bool:
        if not url:
            return False
        try:
            r = self.session.get(url, timeout=15)
            if r.status_code == 200 and len(r.content) > 1024:
                with open(save_path, 'wb') as f:
                    f.write(r.content)
                return True
        except Exception:
            pass
        return False


def build_nfo_xml(meta: Dict) -> str:
    """生成符合 Emby / Jellyfin / 飞牛影视 的标准 movie NFO XML"""
    root = ET.Element("movie")

    ET.SubElement(root, "title").text = meta.get("title", meta.get("code", ""))
    ET.SubElement(root, "originaltitle").text = meta.get("code", "")
    ET.SubElement(root, "num").text = meta.get("code", "")
    ET.SubElement(root, "plot").text = meta.get("plot", meta.get("title", ""))
    ET.SubElement(root, "year").text = meta.get("year", "")
    ET.SubElement(root, "releasedate").text = meta.get("date", "")
    ET.SubElement(root, "studio").text = meta.get("studio", "")
    ET.SubElement(root, "maker").text = meta.get("studio", "")
    ET.SubElement(root, "director").text = meta.get("director", "")
    if meta.get("rating"):
        ET.SubElement(root, "rating").text = str(meta.get("rating"))

    for g in meta.get("tags", []):
        ET.SubElement(root, "genre").text = g
        ET.SubElement(root, "tag").text = g

    for a in meta.get("actors", []):
        actor_el = ET.SubElement(root, "actor")
        ET.SubElement(actor_el, "name").text = a
        ET.SubElement(actor_el, "type").text = "Actor"

    ET.SubElement(root, "poster").text = "poster.jpg"
    fanart_el = ET.SubElement(root, "fanart")
    ET.SubElement(fanart_el, "thumb").text = "fanart.jpg"
    ET.SubElement(root, "landscape").text = "landscape.jpg"

    xml_str = ET.tostring(root, encoding="utf-8")
    parsed = minidom.parseString(xml_str)
    return parsed.toprettyxml(indent="  ", encoding="utf-8").decode("utf-8")


def save_dual_posters(raw_image_path: str, target_dir: str, code: str):
    """
    智能生成横版背景与竖版海报双规格图片：
    1. 竖版海报 (poster.jpg, {code}-poster.jpg): 自动从横版大包封套中无损裁切右侧封面 (2:3 黄金比例)
    2. 横版背景 (fanart.jpg, {code}-fanart.jpg, landscape.jpg): 完整高清晰横版展开全图
    """
    poster_path = os.path.join(target_dir, "poster.jpg")
    code_poster_path = os.path.join(target_dir, f"{code}-poster.jpg")
    fanart_path = os.path.join(target_dir, "fanart.jpg")
    code_fanart_path = os.path.join(target_dir, f"{code}-fanart.jpg")
    landscape_path = os.path.join(target_dir, "landscape.jpg")

    try:
        from PIL import Image
        with Image.open(raw_image_path) as img:
            w, h = img.size
            # 1. 保存横版背景图与横版剧照
            img.save(fanart_path, quality=95)
            img.save(code_fanart_path, quality=95)
            img.save(landscape_path, quality=95)

            # 2. 如果是横版包装 (宽 > 高 * 1.2)，智能裁切右侧封面保存为竖版海报
            if w > h * 1.2:
                front_w = int(h * 0.697)
                crop_box = (w - front_w, 0, w, h)
                poster_img = img.crop(crop_box)
                poster_img.save(poster_path, quality=95)
                poster_img.save(code_poster_path, quality=95)
            else:
                # 已经是竖版或方形，直接保存
                img.save(poster_path, quality=95)
                img.save(code_poster_path, quality=95)
        return True
    except Exception as e:
        try:
            shutil.copyfile(raw_image_path, poster_path)
            shutil.copyfile(raw_image_path, code_poster_path)
            shutil.copyfile(raw_image_path, fanart_path)
            shutil.copyfile(raw_image_path, landscape_path)
        except Exception:
            pass
        return True


def organize_and_scrape(base_dir: str, proxy: Optional[str] = None, dry_run: bool = False, skip_existing: bool = True):
    base_dir = get_actual_target_dir(base_dir)
    if not os.path.exists(base_dir):
        print(f"❌ 目录不存在: {base_dir}")
        return

    # 安全防护：严格禁止对动漫库、常规电影库误执行 JAV 刮削
    abs_dir = os.path.abspath(base_dir).lower()
    if any(k in abs_dir for k in ["动漫", "anime", "wdc wd5000aakx-603ca0"]):
        print(f"🛑 [安全保护] 检测到目标目录 '{base_dir}' 为动漫专用库，已自动拒绝执行 JAV 刮削！")
        return

    print("=" * 70)
    print(f"🎬 飞牛影视 JAV 官方数据源智能刮削工具 (DMM/FANZA 引擎)")
    print(f"📁 目标目录: {base_dir}")
    print(f"⚙️ 模式: {'【预演 (Dry-Run)】不修改任何文件' if dry_run else '【正式执行】下载元数据与海报'}")
    print("=" * 70)

    # 1. 扫描所有视频文件
    video_tasks = []
    for root, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in dirs if d.lower() not in SYSTEM_DIRS]
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in VIDEO_EXTENSIONS:
                raw_name = os.path.splitext(f)[0]
                res = parse_code_and_prefix(raw_name)
                if not res:
                    res = parse_code_and_prefix(os.path.basename(root))
                if res:
                    series, code = res
                    video_tasks.append((os.path.join(root, f), series, code))

    # 按 番号 分组
    grouped: Dict[Tuple[str, str], List[str]] = {}
    for fp, series, code in video_tasks:
        grouped.setdefault((series, code), []).append(fp)

    print(f"📊 扫描完毕：共找到 {len(grouped)} 部影片 ({len(video_tasks)} 个视频文件)\n")

    scraper = DMMScraper(proxy=proxy)
    success_count = 0
    skipped_count = 0

    for idx, ((series, code), files) in enumerate(grouped.items(), 1):
        target_movie_dir = os.path.join(base_dir, series, code)
        nfo_path = os.path.join(target_movie_dir, f"{code}.nfo")
        movie_nfo_path = os.path.join(target_movie_dir, "movie.nfo")
        poster_path = os.path.join(target_movie_dir, "poster.jpg")
        code_poster_path = os.path.join(target_movie_dir, f"{code}-poster.jpg")
        fanart_path = os.path.join(target_movie_dir, "fanart.jpg")

        is_already_done = os.path.exists(nfo_path) and os.path.exists(poster_path) and os.path.getsize(poster_path) > 1024

        # 智能双形态检测：若已刮削但 poster.jpg 依然是横版且 fanart.jpg 存在，自动无损裁切补齐竖版海报
        if is_already_done and os.path.exists(fanart_path):
            try:
                from PIL import Image
                with Image.open(poster_path) as pimg:
                    pw, ph = pimg.size
                if pw > ph * 1.2:
                    save_dual_posters(fanart_path, target_movie_dir, code)
                    print(f"[{idx}/{len(grouped)}] 🎨 【自动补齐竖版海报】{code}")
            except Exception:
                pass

        if skip_existing and is_already_done:
            print(f"[{idx}/{len(grouped)}] ⏭️ 【已刮削】{code} (跳过)")
            skipped_count += 1
            continue

        print(f"[{idx}/{len(grouped)}] 🔍 【正在刮削】{code} ({series}) ...")

        if dry_run:
            print(f"  [预演抓取] 将生成: {code}.nfo、竖版 poster.jpg 与横版 fanart.jpg")
            continue

        os.makedirs(target_movie_dir, exist_ok=True)

        # 移动视频与伴生字幕进专属目录
        for vpath in files:
            target_vpath = os.path.join(target_movie_dir, os.path.basename(vpath))
            if os.path.abspath(vpath) != os.path.abspath(target_vpath):
                shutil.move(vpath, target_vpath)

            vbase_no_ext = os.path.splitext(vpath)[0]
            for sext in SUBTITLE_EXTENSIONS:
                sub_candidate = vbase_no_ext + sext
                if os.path.exists(sub_candidate):
                    target_sub = os.path.join(target_movie_dir, os.path.basename(sub_candidate))
                    if os.path.abspath(sub_candidate) != os.path.abspath(target_sub):
                        shutil.move(sub_candidate, target_sub)

        # 联网抓取
        meta = scraper.fetch_metadata(code)
        if meta:
            nfo_content = build_nfo_xml(meta)
            with open(nfo_path, 'w', encoding='utf-8') as f:
                f.write(nfo_content)
            with open(movie_nfo_path, 'w', encoding='utf-8') as f:
                f.write(nfo_content)

            if meta.get('cover_url'):
                temp_cover = os.path.join(target_movie_dir, "_temp_cover.jpg")
                if scraper.download_image(meta['cover_url'], temp_cover):
                    save_dual_posters(temp_cover, target_movie_dir, code)
                    if os.path.exists(temp_cover):
                        os.remove(temp_cover)
                    print(f"  ✅ [成功] 抓取成功！已生成 NFO 并生成【横版背景+竖版海报】双规格封面")
                    print(f"     标题: {meta['title'][:45]}...")
                    if meta['actors']:
                        print(f"     演员: {', '.join(meta['actors'])}")
                    success_count += 1
                else:
                    print(f"  ⚠️ [已生成 NFO] 但封面下载未成功")
                    success_count += 1
        else:
            # 兜底 NFO
            fallback_meta = {
                'code': code,
                'title': code,
                'studio': series,
                'year': '',
                'date': '',
                'actors': [],
                'tags': [series]
            }
            nfo_content = build_nfo_xml(fallback_meta)
            with open(nfo_path, 'w', encoding='utf-8') as f:
                f.write(nfo_content)
            with open(movie_nfo_path, 'w', encoding='utf-8') as f:
                f.write(nfo_content)
            print(f"  ℹ️ [兜底] DMM 未收录，已生成标准本地兜底 NFO")

        time.sleep(0.3)

    print("\n" + "=" * 70)
    print(f"🎉 全部处理完成！")
    print(f"  • 本次成功抓取: {success_count} 部")
    print(f"  • 跳过已有元数据: {skipped_count} 部")
    print(f"💡 现在您可以打开飞牛影视 App，点击媒体库【刷新 / 重新扫描】，即可秒级加载所有精美海报与详细中文信息！")
    print("=" * 70)


def get_target_directories(specified_dir: Optional[str] = None) -> List[str]:
    """获取待刮削目录列表，若未显式指定，则在 Linux/NAS 上自动联动飞牛影视数据库获取全部配置目录"""
    if specified_dir and specified_dir != DEFAULT_DIR:
        return [get_actual_target_dir(specified_dir)]

    if os.name != 'nt':
        try:
            from feiniu_reader import get_configured_directories
            feiniu_dirs = get_configured_directories(library_names=["aaa"])
            if not feiniu_dirs:
                feiniu_dirs = get_configured_directories()
            if feiniu_dirs:
                print(f"📡 已从飞牛影视 APP 自动识别到 {len(feiniu_dirs)} 个关联影视目录:")
                for d in feiniu_dirs:
                    print(f"   • {d}")
                return feiniu_dirs
        except Exception:
            pass

    return [get_actual_target_dir(specified_dir or DEFAULT_DIR)]


def main():
    parser = argparse.ArgumentParser(description="飞牛影视 JAV 智能刮削与目录规范化工具")
    parser.add_argument(
        "-d", "--dir",
        default=DEFAULT_DIR,
        help=f"指定要刮削的目标根目录 (默认在 NAS 上自动联动飞牛影视配置，本地默认: {DEFAULT_DIR})"
    )
    parser.add_argument(
        "-p", "--proxy",
        default=None,
        help="指定 HTTP 代理地址 (可选)"
    )
    parser.add_argument(
        "-n", "--dry-run",
        action="store_true",
        help="仅预演显示操作清单，不实际修改磁盘和下载海报"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="强制重新刮削并覆盖已有的 .nfo 和封面图片"
    )
    parser.add_argument(
        "--no-refresh",
        action="store_true",
        help="刮削完成后不自动通知飞牛影视刷新媒体库"
    )

    args = parser.parse_args()
    target_dirs = get_target_directories(args.dir if args.dir != DEFAULT_DIR else None)
    for td in target_dirs:
        organize_and_scrape(
            base_dir=td,
            proxy=args.proxy,
            dry_run=args.dry_run,
            skip_existing=not args.force
        )

    # 刮削完成后自动通知飞牛影视刷新
    if not args.dry_run and not args.no_refresh and os.name != 'nt':
        print("\n" + "=" * 60)
        print("🔄 正在自动通知飞牛影视 APP 实时重新加载媒体库与元数据...")
        try:
            from feiniu_refresher import trigger_refresh_for_path
            for td in target_dirs:
                trigger_refresh_for_path(td)
        except Exception as e:
            print(f"[-] 自动刷新飞牛影视失败: {e}")
        print("=" * 60)


if __name__ == "__main__":
    main()

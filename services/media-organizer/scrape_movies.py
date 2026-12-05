# -*- coding: utf-8 -*-
"""
常规电影与影视元数据智能刮削工具 (TMDB + 豆瓣双引擎)
功能：
1. 自动递归扫描规范化后的电影目录；
2. 通过 TMDB 官方 API (zh-CN) 与 豆瓣 Suggest 双引擎精准匹配电影元数据；
3. 抓取中文片名、原名、上映年份、导演、主演阵容、剧情简介、分类标签与评分；
4. 自动生成标准本地 `movie.nfo` (飞牛影视 / Kodi / Emby / Jellyfin 通用)；
5. 自动下载保存 2:3 官方高清竖版海报 (`poster.jpg`) 与 16:9 横版背景壁纸 (`fanart.jpg`)；
6. 增量刮削：已存在 NFO 和海报的电影默认秒级跳过，支持 `--force` 强制重新拉取。
"""

import os
import re
import sys
import json
import time
import argparse
import urllib.request
import urllib.parse
from typing import Dict, List, Optional, Any, Tuple
from movie_parser import parse_movie_filename, is_movie_file, is_mac_junk

# 默认 TMDB 公用只读 API Key (来自官方 Kodi Scraper)
DEFAULT_TMDB_API_KEY = "f090bb54758cabf231fb605d3e3e0468"
TMDB_IMAGE_BASE_POSTER = "https://image.tmdb.org/t/p/w500"
TMDB_IMAGE_BASE_ORIGINAL = "https://image.tmdb.org/t/p/original"

# 默认扫描目录
DEFAULT_NAS_MOVIE_DIR = "/vol00/ST1000NM0033-9ZM173/电影"
DEFAULT_WIN_MOVIE_DIR = r"X:\电影"


def get_actual_target_dir(dir_path: str) -> str:
    if os.path.exists(dir_path):
        return os.path.abspath(dir_path)
    if os.name == 'nt' and dir_path == DEFAULT_NAS_MOVIE_DIR:
        if os.path.exists(DEFAULT_WIN_MOVIE_DIR):
            return DEFAULT_WIN_MOVIE_DIR
    return os.path.abspath(dir_path)


class MovieScraper:
    def __init__(self, api_key: str = DEFAULT_TMDB_API_KEY, proxy: Optional[str] = None):
        self.api_key = api_key
        self.proxy = proxy
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        self.opener = self._build_opener()

    def _build_opener(self):
        handlers = []
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({
                'http': self.proxy,
                'https': self.proxy
            }))
        return urllib.request.build_opener(*handlers)

    def _fetch_json(self, url: str, timeout: int = 8) -> Optional[Any]:
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode('utf-8'))
        except Exception:
            pass
        return None

    def search_tmdb(self, query: str, year: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """在 TMDB 中搜索电影"""
        if not query or not query.strip():
            return None
        q = query.strip()
        url = f"https://api.themoviedb.org/3/search/movie?api_key={self.api_key}&query={urllib.parse.quote(q)}&language=zh-CN"
        if year:
            url += f"&year={year}"
            
        data = self._fetch_json(url)
        if data and data.get('results'):
            # 优先返回 popularity 最高或第一条匹配
            results = data['results']
            return results[0]
            
        # 若带年份未找到，尝试不带年份容错
        if year:
            url_no_year = f"https://api.themoviedb.org/3/search/movie?api_key={self.api_key}&query={urllib.parse.quote(q)}&language=zh-CN"
            data2 = self._fetch_json(url_no_year)
            if data2 and data2.get('results'):
                return data2['results'][0]
                
        return None

    def search_douban_suggest(self, query: str) -> Optional[Dict[str, Any]]:
        """在豆瓣快速建议中搜索"""
        if not query or not query.strip():
            return None
        url = f"https://movie.douban.com/j/subject_suggest?q={urllib.parse.quote(query.strip())}"
        data = self._fetch_json(url)
        if data and isinstance(data, list) and len(data) > 0:
            return data[0]
        return None

    def get_tmdb_details(self, movie_id: int) -> Optional[Dict[str, Any]]:
        """获取 TMDB 电影完整详情（包括演职员演义表）"""
        url = f"https://api.themoviedb.org/3/movie/{movie_id}?api_key={self.api_key}&append_to_response=credits&language=zh-CN"
        return self._fetch_json(url)

    def scrape_movie(self, title_candidates: List[str], year: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        双引擎综合刮削策略：
        1. 遍历 title_candidates，依次在 TMDB 查询；
        2. 若未中，尝试在豆瓣查询获取标准中文译名，再反查 TMDB；
        3. 获取 TMDB 完整演职员表和背景高清图。
        """
        tmdb_item = None
        for cand in title_candidates:
            if not cand or len(cand) < 2:
                continue
            tmdb_item = self.search_tmdb(cand, year)
            if tmdb_item:
                break

        # 豆瓣辅助搜索
        if not tmdb_item:
            for cand in title_candidates:
                db_res = self.search_douban_suggest(cand)
                if db_res:
                    db_title = db_res.get('title')
                    db_year = db_res.get('year') or year
                    if db_title:
                        tmdb_item = self.search_tmdb(db_title, db_year)
                        if tmdb_item:
                            break

        if not tmdb_item:
            return None

        # 获取详情
        movie_id = tmdb_item.get('id')
        details = self.get_tmdb_details(movie_id) if movie_id else tmdb_item

        # 整理输出数据
        final_title = (details.get('title') or tmdb_item.get('title') or "").strip()
        original_title = (details.get('original_title') or tmdb_item.get('original_title') or "").strip()
        release_date = details.get('release_date') or tmdb_item.get('release_date') or ""
        release_year = release_date[:4] if len(release_date) >= 4 else (year or "")
        overview = (details.get('overview') or tmdb_item.get('overview') or "").strip()
        vote_average = details.get('vote_average') or tmdb_item.get('vote_average') or 0.0
        runtime = details.get('runtime') or 0
        genres = [g['name'] for g in details.get('genres', [])] if 'genres' in details else []

        credits_data = details.get('credits', {})
        directors = [c['name'] for c in credits_data.get('crew', []) if c.get('job') == 'Director']
        actors = [c['name'] for c in credits_data.get('cast', [])[:10]]

        poster_path = details.get('poster_path') or tmdb_item.get('poster_path')
        backdrop_path = details.get('backdrop_path') or tmdb_item.get('backdrop_path')

        poster_url = f"{TMDB_IMAGE_BASE_POSTER}{poster_path}" if poster_path else None
        fanart_url = f"{TMDB_IMAGE_BASE_ORIGINAL}{backdrop_path}" if backdrop_path else None

        return {
            'tmdb_id': movie_id,
            'title': final_title,
            'original_title': original_title,
            'year': release_year,
            'release_date': release_date,
            'overview': overview,
            'rating': round(float(vote_average), 1) if vote_average else 0.0,
            'runtime': runtime,
            'genres': genres,
            'directors': directors,
            'actors': actors,
            'poster_url': poster_url,
            'fanart_url': fanart_url
        }

    def download_image(self, url: str, save_path: str) -> bool:
        """安全下载海报/背景图"""
        if not url:
            return False
        try:
            req = urllib.request.Request(url, headers=self.headers)
            with self.opener.open(req, timeout=12) as resp:
                if resp.status == 200:
                    with open(save_path, 'wb') as f:
                        f.write(resp.read())
                    return True
        except Exception as e:
            # 下载重试一次
            try:
                time.sleep(1)
                req = urllib.request.Request(url, headers=self.headers)
                with self.opener.open(req, timeout=15) as resp:
                    if resp.status == 200:
                        with open(save_path, 'wb') as f:
                            f.write(resp.read())
                        return True
            except Exception:
                pass
        return False


def build_movie_nfo(metadata: Dict[str, Any], poster_name: str = "poster.jpg", fanart_name: str = "fanart.jpg") -> str:
    """生成标准 Kodi / Emby / Jellyfin / 飞牛影视 通用 movie.nfo"""
    import xml.sax.saxutils as saxutils

    def escape(s: Any) -> str:
        return saxutils.escape(str(s)) if s is not None else ""

    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<movie>',
        f'  <title>{escape(metadata.get("title"))}</title>',
        f'  <originaltitle>{escape(metadata.get("original_title"))}</originaltitle>',
        f'  <sorttitle>{escape(metadata.get("title"))}</sorttitle>',
        f'  <year>{escape(metadata.get("year"))}</year>',
        f'  <premiered>{escape(metadata.get("release_date"))}</premiered>',
        f'  <rating>{metadata.get("rating", 0.0)}</rating>',
        f'  <runtime>{metadata.get("runtime", 0)}</runtime>',
        f'  <plot>{escape(metadata.get("overview"))}</plot>',
        f'  <outline>{escape(metadata.get("overview"))}</outline>',
    ]

    for g in metadata.get('genres', []):
        lines.append(f'  <genre>{escape(g)}</genre>')

    for d in metadata.get('directors', []):
        lines.append(f'  <director>{escape(d)}</director>')

    for a in metadata.get('actors', []):
        lines.append('  <actor>')
        lines.append(f'    <name>{escape(a)}</name>')
        lines.append('    <role>Actor</role>')
        lines.append('  </actor>')

    lines.append(f'  <thumb>{poster_name}</thumb>')
    lines.append(f'  <poster>{poster_name}</poster>')
    lines.append(f'  <fanart>{fanart_name}</fanart>')
    lines.append(f'  <landscape>{fanart_name}</landscape>')
    lines.append(f'  <tmdbid>{metadata.get("tmdb_id")}</tmdbid>')
    lines.append('</movie>')

    return '\n'.join(lines)


def find_all_movie_targets(base_dir: str) -> List[Dict[str, Any]]:
    """递归扫描目标目录，提取待刮削电影列表"""
    targets = []
    if not os.path.exists(base_dir):
        return targets

    for root, dirs, files in os.walk(base_dir):
        for f in files:
            full_file = os.path.join(root, f)
            if is_movie_file(full_file):
                folder_name = os.path.basename(root)
                parsed = parse_movie_filename(f)
                parsed_dir = parse_movie_filename(folder_name)
                
                # 综合候选词
                queries = []
                for q in parsed['search_queries'] + parsed_dir['search_queries']:
                    if q and q not in queries and len(q) >= 2:
                        queries.append(q)
                
                year = parsed['year'] or parsed_dir['year']
                file_stem, _ = os.path.splitext(f)

                targets.append({
                    'video_path': full_file,
                    'dir_path': root,
                    'filename': f,
                    'file_stem': file_stem,
                    'folder_name': folder_name,
                    'search_queries': queries,
                    'year': year
                })
    return targets


def scrape_movies_in_dir(base_dir: str, proxy: Optional[str] = None, force: bool = False, dry_run: bool = False):
    actual_dir = get_actual_target_dir(base_dir)
    print("=" * 70)
    print(f"🎬 常规电影元数据与海报智能刮削工具 (TMDB + 豆瓣双引擎)")
    print(f"📁 目标目录: {actual_dir}")
    print(f"⚙️ 模式: {'【预演 (Dry-Run)】不修改任何文件' if dry_run else '【正式执行】开始抓取并写入'}")
    print(f"🔄 增量策略: {'强制覆盖全部已存在数据' if force else '默认跳过已有完整元数据的影片'}")
    print("=" * 70)

    if not os.path.exists(actual_dir):
        print(f"❌ 错误: 目标目录不存在: {actual_dir}")
        return

    targets = find_all_movie_targets(actual_dir)
    total = len(targets)
    print(f"📊 扫描完毕：共找到 {total} 部影片文件\n")

    if total == 0:
        print("未检测到任何符合规格的视频文件。")
        return

    scraper = MovieScraper(proxy=proxy)
    success_count = 0
    skipped_count = 0
    failed_count = 0

    for idx, t in enumerate(targets, 1):
        dir_path = t['dir_path']
        f_stem = t['file_stem']
        nfo_path = os.path.join(dir_path, "movie.nfo")
        alt_nfo = os.path.join(dir_path, f"{f_stem}.nfo")
        poster_path = os.path.join(dir_path, "poster.jpg")
        fanart_path = os.path.join(dir_path, "fanart.jpg")

        # 检查是否已刮削
        has_nfo = os.path.exists(nfo_path) or os.path.exists(alt_nfo)
        has_poster = os.path.exists(poster_path) or os.path.exists(os.path.join(dir_path, f"{f_stem}-poster.jpg"))
        
        if not force and has_nfo and has_poster:
            skipped_count += 1
            print(f"[{idx}/{total}] ⏭️ 【已刮削】{t['filename'][:40]} (跳过)")
            continue

        queries = t['search_queries']
        year = t['year']
        print(f"[{idx}/{total}] 🔍 【正在刮削】{t['filename'][:40]} (年份: {year or '未知'}) ...")
        
        if dry_run:
            print(f"  [预演检索] 检索词列表: {queries}")
            continue

        # 执行刮削
        meta = scraper.scrape_movie(queries, year)
        if not meta:
            failed_count += 1
            print(f"  ⚠️ [未找到匹配] TMDB 与 豆瓣 均未搜到匹配元数据 (检索词: {queries})")
            continue

        title = meta['title']
        m_year = meta['year']
        orig_title = meta['original_title']
        print(f"  ✅ [成功匹配] 【{title}】 ({m_year}) [原名: {orig_title}] 评分: {meta['rating']}")

        # 1. 写入 movie.nfo 与 {file_stem}.nfo
        nfo_content = build_movie_nfo(meta)
        try:
            with open(nfo_path, 'w', encoding='utf-8') as f:
                f.write(nfo_content)
            # 同步写一份 {file_stem}.nfo 确保 Emby / Jellyfin / 飞牛影视 绝对兼容
            if not os.path.exists(alt_nfo):
                with open(alt_nfo, 'w', encoding='utf-8') as f:
                    f.write(nfo_content)
        except Exception as e:
            print(f"  ❌ 写入 NFO 失败: {e}")

        # 2. 下载竖版海报 poster.jpg 与 {file_stem}-poster.jpg
        if meta.get('poster_url'):
            if scraper.download_image(meta['poster_url'], poster_path):
                # 镜像复制
                alt_poster = os.path.join(dir_path, f"{f_stem}-poster.jpg")
                if not os.path.exists(alt_poster):
                    try:
                        import shutil
                        shutil.copyfile(poster_path, alt_poster)
                    except Exception:
                        pass
                print("     🖼️ 竖版海报保存成功 (poster.jpg)")

        # 3. 下载横版背景壁纸 fanart.jpg 与 {file_stem}-fanart.jpg
        if meta.get('fanart_url'):
            if scraper.download_image(meta['fanart_url'], fanart_path):
                alt_fanart = os.path.join(dir_path, f"{f_stem}-fanart.jpg")
                if not os.path.exists(alt_fanart):
                    try:
                        import shutil
                        shutil.copyfile(fanart_path, alt_fanart)
                    except Exception:
                        pass
                print("     🌄 横版背景壁纸保存成功 (fanart.jpg)")

        success_count += 1
        time.sleep(0.3) # 保护限速

    print("=" * 70)
    print(f"🎉 全部处理完成！")
    print(f"  • 本次成功抓取并生成元数据: {success_count} 部")
    print(f"  • 跳过已有元数据: {skipped_count} 部")
    if failed_count > 0:
        print(f"  • 匹配失败: {failed_count} 部")
    print(f"💡 现在您可以打开飞牛影视 App，点击媒体库【刷新 / 重新扫描】，即可秒级加载所有精美海报与详细中文信息！")
    print("=" * 70)


def get_target_directories(specified_dir: Optional[str] = None) -> List[str]:
    """获取待刮削常规电影目录列表，若未显式指定，则在 Linux/NAS 上自动联动飞牛影视数据库获取全部电影目录"""
    if specified_dir and specified_dir != DEFAULT_NAS_MOVIE_DIR:
        return [get_actual_target_dir(specified_dir)]

    if os.name != 'nt':
        try:
            from feiniu_reader import get_movie_directories
            m_dirs = get_movie_directories()
            if m_dirs:
                print(f"📡 已从飞牛影视 APP 自动识别到 {len(m_dirs)} 个关联电影目录:")
                for d in m_dirs:
                    print(f"   • {d}")
                return m_dirs
        except Exception:
            pass

    return [get_actual_target_dir(specified_dir or DEFAULT_NAS_MOVIE_DIR)]


def main():
    parser = argparse.ArgumentParser(description="常规电影元数据智能刮削工具 (TMDB + 豆瓣双引擎)")
    parser.add_argument("-d", "--dir", default=DEFAULT_NAS_MOVIE_DIR, help="待刮削电影目录")
    parser.add_argument("--proxy", default=None, help="HTTP/HTTPS 代理地址")
    parser.add_argument("--force", action="store_true", help="强制重新抓取并覆盖已有元数据与海报")
    parser.add_argument("--dry-run", action="store_true", help="预演模式，仅扫描与模拟检索")
    parser.add_argument("--no-refresh", action="store_true", help="刮削完成后不自动通知飞牛影视刷新媒体库")

    args = parser.parse_args()
    target_dirs = get_target_directories(args.dir if args.dir != DEFAULT_NAS_MOVIE_DIR else None)
    for td in target_dirs:
        scrape_movies_in_dir(
            base_dir=td,
            proxy=args.proxy,
            force=args.force,
            dry_run=args.dry_run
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

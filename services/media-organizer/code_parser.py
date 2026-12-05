#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JAV 番号智能提取与网页解析器
支持从任意网页 URL、HTML、文本或系统剪贴板中自动嗅探、提取与规整化 JAV 番号，
并一键导入到 input_codes.txt 或直接调用磁力下载工具。
"""

import os
import sys
import re
import argparse
import subprocess
from typing import List, Set, Optional, Tuple

import requests
from bs4 import BeautifulSoup

try:
    from rich.console import Console
    from rich.table import Table
    console = Console()
    HAS_RICH = True
except ImportError:
    console = None
    HAS_RICH = False

# 常见番号正则规则：
# 1. 常规有码/无码番号: 如 CAWD-980, PRWF-017, SNOS-477, SSNI-123, MIDV-001 (支持横杠或无横杠)
# 2. FC2 系列: 如 FC2-PPV-1234567, FC2-1234567
# 3. 一本道/加勒比系列: 如 112214-123
CODE_REGEX = re.compile(
    r'\b(?:FC2[-_]?(?:PPV)?[-_]?\d{5,7}|\d{6}[-_]\d{3}|[A-Za-z]{2,6}[-_]?\d{2,5})\b',
    re.IGNORECASE
)

# 排除常见非番号的英文单词与缩写干扰
IGNORE_WORDS = {
    "HTTP", "HTTPS", "PAGE", "SIZE", "ACTOR", "MODEL", "VIDEO", "VIDEOS",
    "WATCH", "HTML", "INDEX", "HOME", "TAGS", "TYPE", "POST", "DATE",
    "VIEW", "VIEWS", "FULL", "TRUE", "FALSE", "NONE", "NULL", "UTF", "GBK",
    "IPV4", "IPV6", "HASH", "INFO", "UUID", "JSON", "USER", "ADMIN", "1080P", "720P", "4K"
}


def print_msg(msg: str, style: str = ""):
    if HAS_RICH and console:
        console.print(msg, style=style)
    else:
        print(msg)


def normalize_code(raw: str) -> Optional[str]:
    """将番号规整化为大写标准格式 (例如 cawd980 -> CAWD-980)"""
    c = raw.strip().upper()
    if c in IGNORE_WORDS or len(c) < 5:
        return None

    # FC2 特殊处理
    if c.startswith("FC2"):
        c = re.sub(r'FC2[-_]?(?:PPV)?[-_]?', 'FC2-PPV-', c)
        return c

    # 一本道 / 加勒比 纯数字组合 (如 112214-123)
    if re.match(r'^\d{6}[-_]\d{3}$', c):
        return c.replace('_', '-')

    # 标准番号 (字母+数字)
    # 例如 CAWD980 -> CAWD-980
    match_no_hyphen = re.match(r'^([A-Z]{2,6})(\d{2,5})$', c)
    if match_no_hyphen:
        prefix, num = match_no_hyphen.groups()
        if prefix not in IGNORE_WORDS:
            return f"{prefix}-{num}"

    # 例如 CAWD-980 或 CAWD_980
    match_hyphen = re.match(r'^([A-Z]{2,6})[-_](\d{2,5})$', c)
    if match_hyphen:
        prefix, num = match_hyphen.groups()
        if prefix not in IGNORE_WORDS:
            return f"{prefix}-{num}"

    return None


def extract_codes_from_text(text: str) -> List[str]:
    """从纯文本或 HTML 中提取所有番号并去重保持出现顺序"""
    raw_matches = CODE_REGEX.findall(text)
    codes = []
    seen = set()

    for item in raw_matches:
        norm = normalize_code(item)
        if norm and norm not in seen:
            seen.add(norm)
            codes.append(norm)

    return codes


def get_clipboard_text() -> str:
    """跨平台安全读取系统剪贴板内容"""
    try:
        # Windows PowerShell 原生读取剪贴板
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
            capture_output=True,
            text=True,
            timeout=3
        )
        return res.stdout
    except Exception:
        return ""


class WebParser:
    """网页番号嗅探抓取器"""

    @staticmethod
    def fetch_url(url: str, proxy: Optional[str] = None) -> Tuple[Optional[str], Optional[int]]:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
            "Referer": url
        }
        proxies = {"http": proxy, "https": proxy} if proxy else None

        try:
            resp = requests.get(url, headers=headers, proxies=proxies, timeout=12)
            return resp.text, resp.status_code
        except Exception as e:
            return None, None

    @classmethod
    def parse_url(cls, url: str, proxy: Optional[str] = None) -> List[str]:
        clean_url = url.strip()
        print_msg(f"[cyan]正在请求网址: {clean_url}...[/cyan]")

        html, status = cls.fetch_url(clean_url, proxy=proxy)

        # 针对 Cloudflare Turnstile 防火墙（例如 Jable.tv 等网站）进行智能提示与引导
        if status == 403 or (html and ("Just a moment..." in html or "challenges.cloudflare.com" in html)):
            print_msg(f"\n[bold yellow]⚠️ 目标网站（如 Jable.tv）开启了 Cloudflare 防爬人机验证 (HTTP 403 / Turnstile)。[/bold yellow]")
            print_msg("[green]👉 极简解决方式：[/green]")
            print_msg("   1. 在您的电脑浏览器中打开该页面；")
            print_msg("   2. 按 [bold cyan]Ctrl + A[/bold cyan] 全选，然后按 [bold cyan]Ctrl + C[/bold cyan] 复制整个页面文字；")
            print_msg("   3. 回到本工具按回车，即可[bold green]一秒自动从剪贴板提取出所有番号[/bold green]！\n")

            choice = input("是否现在直接读取您的剪贴板内容？(Y/n): ").strip().lower()
            if choice != "n":
                clip_text = get_clipboard_text()
                if clip_text:
                    codes = extract_codes_from_text(clip_text)
                    print_msg(f"[green]✓ 成功从剪贴板解析出 {len(codes)} 个番号！[/green]")
                    return codes
                else:
                    print_msg("[yellow]剪贴板为空，未能提取到番号。[/yellow]")
            return []

        if not html:
            print_msg(f"[red]请求网页失败，未获取到内容。[/red]")
            return []

        # 正常解析网页 HTML 文本
        codes = extract_codes_from_text(html)
        print_msg(f"[green]✓ 网页解析成功，共提取出 {len(codes)} 个番号[/green]")
        return codes


def display_codes(codes: List[str]):
    """展示解析出的番号表格"""
    if not codes:
        print_msg("[yellow]未发现任何有效番号。[/yellow]")
        return

    if HAS_RICH and console:
        table = Table(title=f"成功提取到 {len(codes)} 个番号", show_header=True, header_style="bold magenta")
        table.add_column("#", style="dim", width=4, justify="right")
        table.add_column("番号", style="bold green", width=16)

        for idx, c in enumerate(codes, 1):
            table.add_row(str(idx), c)
        console.print(table)
    else:
        print(f"\n--- 成功提取到 {len(codes)} 个番号 ---")
        for idx, c in enumerate(codes, 1):
            print(f"[{idx}] {c}")
        print("")


def save_to_input_file(codes: List[str], target_file: str = "input_codes.txt", append: bool = False):
    """保存提取结果到 input_codes.txt"""
    if not codes:
        return

    existing = set()
    if append and os.path.exists(target_file):
        with open(target_file, "r", encoding="utf-8") as f:
            for line in f:
                c = line.strip().upper()
                if c and not c.startswith("#"):
                    existing.add(c)

    new_codes = [c for c in codes if c not in existing]
    mode = "a" if append else "w"

    with open(target_file, mode, encoding="utf-8") as f:
        if not append:
            f.write(f"# 自动解析导入 (共 {len(codes)} 个番号)\n")
        for c in (new_codes if append else codes):
            f.write(c + "\n")

    print_msg(f"[bold green]✓ 已将 {len(new_codes if append else codes)} 个番号写入: [underline]{os.path.abspath(target_file)}[/underline] ({'追加' if append else '覆盖'})[/bold green]")


def main():
    parser = argparse.ArgumentParser(description="JAV 番号智能提取与网页解析器")
    parser.add_argument("-u", "--url", type=str, help="从目标网页 URL 解析番号 (如 x18r / 论坛 / 演员作品页)")
    parser.add_argument("-cb", "--clipboard", action="store_true", help="直接从系统剪贴板提取番号")
    parser.add_argument("-p", "--paste", action="store_true", help="控制台多行文本粘贴模式")
    parser.add_argument("-f", "--file", type=str, default="input_codes.txt", help="写入的目标文件 (默认: input_codes.txt)")
    parser.add_argument("--append", action="store_true", help="追加到目标文件，而不是覆盖")
    parser.add_argument("-m", "--magnet", "--auto", dest="auto_magnet", action="store_true", help="提取番号后自动检索所有最佳磁力链接并输出清单")
    parser.add_argument("--download", action="store_true", help="解析后直接调用磁力检索与下载工具")
    parser.add_argument("--proxy", type=str, default=None, help="HTTP 代理地址")

    args = parser.parse_args()

    codes = []

    if args.url:
        codes = WebParser.parse_url(args.url, proxy=args.proxy)
    elif args.clipboard:
        print_msg("[cyan]正在读取系统剪贴板...[/cyan]")
        clip = get_clipboard_text()
        codes = extract_codes_from_text(clip)
    elif args.paste:
        print_msg("[cyan]请粘贴文本（输入完成后另起一行输入 EOF 并按回车）：[/cyan]")
        lines = []
        while True:
            try:
                line = input()
                if line.strip().upper() == "EOF":
                    break
                lines.append(line)
            except EOFError:
                break
        codes = extract_codes_from_text("\n".join(lines))
    else:
        # 默认无参数时进入交互提示
        print_msg("[bold cyan]====== JAV 番号智能解析工具 ======[/bold cyan]")
        print_msg("[1] 输入网页网址解析 (如 x18r/Jable等)")
        print_msg("[2] 从剪贴板直接提取 (在网页按 Ctrl+A 复制后选此项)")
        print_msg("[3] 手动粘贴一段文字/HTML提取")
        choice = input("\n请选择 (1-3，直接回车默认 1): ").strip()
        if choice == "2":
            codes = extract_codes_from_text(get_clipboard_text())
        elif choice == "3":
            print_msg("请粘贴内容（回车后输入 EOF 结束）：")
            lines = []
            while True:
                line = input()
                if line.strip().upper() == "EOF":
                    break
                lines.append(line)
            codes = extract_codes_from_text("\n".join(lines))
        else:
            url_in = input("请输入网页完整 URL: ").strip()
            if url_in:
                codes = WebParser.parse_url(url_in, proxy=args.proxy)

    if not codes:
        print_msg("[yellow]未能提取到任何番号。[/yellow]")
        return

    display_codes(codes)
    save_to_input_file(codes, target_file=args.file, append=args.append)

    script_dir = os.path.dirname(os.path.abspath(__file__))
    dl_script = os.path.join(script_dir, "magnet_downloader.py")

    if args.auto_magnet:
        print_msg("\n[bold green]====== 自动衔接：开始检索最佳磁力链接 ======[/bold green]")
        subprocess.run([sys.executable, dl_script, "-zh", "-v"])
    elif args.download:
        print_msg("\n[bold green]====== 自动衔接：开始检索与极速下载 ======[/bold green]")
        subprocess.run([sys.executable, dl_script, "-zh", "--download"])
    else:
        # 如果是终端前台交互，友好询问是否立即查找磁力
        try:
            prompt = input("\n是否立即自动为上述番号查找最佳磁力链接？(Y/n，直接回车默认查找): ").strip().lower()
            if prompt != "n":
                print_msg("\n[bold green]====== 自动衔接：开始检索最佳磁力链接 ======[/bold green]")
                subprocess.run([sys.executable, dl_script, "-zh", "-v"])
        except (EOFError, KeyboardInterrupt):
            pass


if __name__ == "__main__":
    main()

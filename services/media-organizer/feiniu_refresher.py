import os
import sys
import time
import json
import random
import hashlib
import sqlite3
import urllib.request
import urllib.parse
import urllib.error

API_KEY = "16CCEB3D-AB42-077D-36A1-F355324E4237"
ACTIVITY_DB = "/usr/local/apps/@appdata/trim.media/database/trimactivity.db"
MEDIA_DB = "/usr/local/apps/@appdata/trim.media/database/trimmedia.db"
BASE_URL = "http://127.0.0.1:8005"

def calc_authx(method, path, body_str="", query_params=None):
    is_get = method.upper() == 'GET'
    if is_get:
        qp = query_params or {}
        sorted_keys = sorted(qp.keys())
        parts = []
        for k in sorted_keys:
            if qp[k] is not None:
                parts.append(f"{k}={qp[k]}")
        a = "&".join(parts)
        decoded = urllib.parse.unquote(a)
        o = hashlib.md5(decoded.encode('utf-8')).hexdigest()
    else:
        o = hashlib.md5(body_str.encode('utf-8')).hexdigest()

    nonce = str(random.randint(100000, 999999))
    ts = str(int(time.time() * 1000))
    raw_str = f"NDzZTVxnRKP8Z0jXg1VAMonaG8akvh_{path}_{nonce}_{ts}_{o}_{API_KEY}"
    sign = hashlib.md5(raw_str.encode('utf-8')).hexdigest()
    return f"nonce={nonce}&timestamp={ts}&sign={sign}"

def send_request(method, path, data=None, token=None):
    url = f"{BASE_URL}{path}"
    body_bytes = None
    body_str = ""
    
    if method.upper() == "POST" and data is not None:
        if isinstance(data, (dict, list)):
            body_str = json.dumps(data, separators=(',', ':'))
        else:
            body_str = str(data)
        body_bytes = body_str.encode('utf-8')
    
    authx = calc_authx(method, path, body_str=body_str)
    headers = {
        "X-Trim-Client": "web",
        "X-Trim-Client-Version": "631",
        "authx": authx
    }
    if token:
        headers["Authorization"] = token
    if body_bytes is not None:
        headers["Content-Type"] = "application/json"
        
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method.upper())
    with urllib.request.urlopen(req, timeout=10) as resp:
        res = resp.read().decode('utf-8')
        return json.loads(res)

def get_valid_token():
    if not os.path.exists(ACTIVITY_DB):
        return None
    try:
        conn = sqlite3.connect(f"file:{ACTIVITY_DB}?immutable=1", uri=True)
        c = conn.cursor()
        c.execute("SELECT token FROM user_token WHERE status=1 ORDER BY update_time DESC")
        rows = c.fetchall()
        conn.close()
    except Exception as e:
        print(f"[-] 读取 activity 数据库失败: {e}", file=sys.stderr)
        return None

    for (token,) in rows:
        try:
            res = send_request("GET", "/v/api/v1/user/info", token=token)
            if res.get("code") == 0:
                return token
        except Exception:
            pass
    return None

def get_libraries(token=None):
    if token:
        try:
            res = send_request("GET", "/v/api/v1/mdb/list", token=token)
            if res.get("code") == 0 and res.get("data"):
                return res["data"]
        except Exception as e:
            print(f"[-] API 获取媒体库列表失败，尝试直读数据库: {e}", file=sys.stderr)
            
    # 直读数据库回退
    if os.path.exists(MEDIA_DB):
        try:
            conn = sqlite3.connect(f"file:{MEDIA_DB}?immutable=1", uri=True)
            c = conn.cursor()
            c.execute("SELECT guid, name, category, dir_list FROM mediadb_config")
            libs = []
            for guid, name, category, dir_list_str in c.fetchall():
                try:
                    dir_list = json.loads(dir_list_str) if dir_list_str else []
                except Exception:
                    dir_list = [d.strip() for d in dir_list_str.split(',') if d.strip()]
                libs.append({
                    "guid": guid,
                    "name": name,
                    "category": category,
                    "dir_list": dir_list
                })
            conn.close()
            return libs
        except Exception as e:
            print(f"[-] 数据库获取媒体库失败: {e}", file=sys.stderr)
    return []

def scan_library(guid, token):
    path = f"/v/api/v1/mdb/scan/{guid}"
    try:
        res = send_request("POST", path, data="", token=token)
        code = res.get("code")
        if code == 0:
            print(f"[+] 媒体库 [{guid}] 目录扫描已触发 (成功)")
            return True
        elif code == -14: # Task duplicate
            print(f"[*] 媒体库 [{guid}] 正在扫描中 (无需重复提交)")
            return True
        else:
            print(f"[-] 媒体库 [{guid}] 扫描触发返回: {res.get('msg')} (code: {code})")
            return False
    except Exception as e:
        print(f"[-] 媒体库 [{guid}] 扫描请求异常: {e}")
        return False

def refresh_library(guid, token, refresh_mode=1):
    path = "/v/api/v1/mdb/refresh"
    data = {"mdb_guid": guid, "refresh_mode": refresh_mode}
    try:
        res = send_request("POST", path, data=data, token=token)
        code = res.get("code")
        if code == 0:
            print(f"[+] 媒体库 [{guid}] 元数据刷新已触发 (成功)")
            return True
        elif code == -14:
            print(f"[*] 媒体库 [{guid}] 刷新任务已在队列中")
            return True
        else:
            print(f"[-] 媒体库 [{guid}] 刷新触发返回: {res.get('msg')} (code: {code})")
            return False
    except Exception as e:
        print(f"[-] 媒体库 [{guid}] 刷新请求异常: {e}")
        return False

def trigger_refresh_for_path(target_path, mode="both"):
    """
    根据路径自动匹配对应的媒体库并执行刷新
    mode: 'scan' (仅扫描目录), 'refresh' (仅刷新元数据), 'both' (扫描+刷新)
    """
    token = get_valid_token()
    if not token:
        print("[-] 未能获取到飞牛影视有效会话 Token，请确认已在网页端登录过飞牛影视！")
        return False
        
    libs = get_libraries(token)
    matched_guids = set()
    norm_target = os.path.normpath(target_path).replace('\\', '/').rstrip('/')
    
    for lib in libs:
        for d in lib.get("dir_list", []):
            norm_d = os.path.normpath(d).replace('\\', '/').rstrip('/')
            if norm_target.startswith(norm_d) or norm_d.startswith(norm_target):
                matched_guids.add((lib["guid"], lib["name"]))
                break
                
    if not matched_guids:
        print(f"[*] 未在飞牛影视中找到与路径 [{target_path}] 匹配的媒体库")
        return False
        
    success = True
    for guid, name in matched_guids:
        print(f"[*] 正在通知飞牛影视刷新媒体库: 【{name}】 (GUID: {guid})")
        if mode in ("scan", "both"):
            scan_library(guid, token)
        if mode in ("refresh", "both"):
            time.sleep(1) # 短暂等待扫描任务入队
            refresh_library(guid, token, refresh_mode=1)
    return success

def trigger_refresh_for_category(category, mode="both"):
    """
    按类别刷新: 'movie', 'jav', 'all'
    """
    token = get_valid_token()
    if not token:
        print("[-] 未能获取到飞牛影视有效会话 Token，请确认已在网页端登录过飞牛影视！")
        return False
        
    libs = get_libraries(token)
    matched = []
    
    for lib in libs:
        name = lib.get("name", "")
        cat = lib.get("category", "")
        # 分类逻辑
        is_jav = "aaa" in name.lower() or "111" in str(lib.get("dir_list")) or "Hitachi" in str(lib.get("dir_list"))
        
        if category == "all":
            matched.append(lib)
        elif category == "jav" and is_jav:
            matched.append(lib)
        elif category == "movie" and not is_jav:
            matched.append(lib)
            
    if not matched:
        print(f"[*] 未找到类别 [{category}] 对应的媒体库")
        return False
        
    for lib in matched:
        guid = lib["guid"]
        name = lib["name"]
        print(f"\n[*] 正在通知飞牛影视刷新媒体库: 【{name}】 (GUID: {guid})")
        if mode in ("scan", "both"):
            scan_library(guid, token)
        if mode in ("refresh", "both"):
            time.sleep(1)
            refresh_library(guid, token, refresh_mode=1)
    return True

def trigger_all_libraries(mode="both"):
    """刷新所有飞牛媒体库的快捷别名函数"""
    return trigger_refresh_for_category("all", mode=mode)

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description="飞牛影视 (trim-media) 自动化媒体库扫描与元数据刷新工具")
    parser.add_argument("--path", "-p", help="按指定媒体路径触发对应库刷新")
    parser.add_argument("--category", "-c", choices=["movie", "jav", "all"], help="按媒体库类别刷新")
    parser.add_argument("--guid", "-g", help="按媒体库 GUID 刷新")
    parser.add_argument("--all", "-a", action="store_true", help="刷新全部媒体库")
    parser.add_argument("--mode", "-m", choices=["scan", "refresh", "both"], default="both", help="操作类型: scan=目录扫描, refresh=元数据刷新, both=两者皆执行")
    parser.add_argument("--list", "-l", action="store_true", help="列出所有飞牛影视媒体库及其状态")

    args = parser.parse_args()
    
    token = get_valid_token()
    if not token:
        print("[-] 错误: 无法获取有效的飞牛影视会话 Token，请确认飞牛影视服务正在运行且有已登录会话。")
        sys.exit(1)
        
    if args.list:
        libs = get_libraries(token)
        print(f"[+] 成功连接飞牛影视，发现 {len(libs)} 个媒体库:")
        for idx, lib in enumerate(libs, 1):
            print(f"  {idx}. 【{lib['name']}】 (GUID: {lib['guid']}, 类别: {lib.get('category')})")
            for d in lib.get("dir_list", []):
                print(f"     - 路径: {d}")
        sys.exit(0)

    if args.guid:
        if args.mode in ("scan", "both"):
            scan_library(args.guid, token)
        if args.mode in ("refresh", "both"):
            time.sleep(1)
            refresh_library(args.guid, token)
    elif args.path:
        trigger_refresh_for_path(args.path, mode=args.mode)
    elif args.category:
        trigger_refresh_for_category(args.category, mode=args.mode)
    elif args.all:
        trigger_refresh_for_category("all", mode=args.mode)
    else:
        # 默认刷新全部
        trigger_refresh_for_category("all", mode=args.mode)

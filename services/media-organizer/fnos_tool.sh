#!/usr/bin/env bash
# ==============================================================================
# 飞牛 NAS (fnOS) 影视智能整理、刮削与查重控制中枢
# 特性：
# 1. 常规电影专区 (TMDB + 豆瓣双引擎)：规范化单片独立目录，自动抓取官方中文海报、背景与 NFO
# 2. 番号/JAV 专区 (DMM 官方引擎)：规范番号分层，自动生成 2:3 竖版海报与 16:9 横版背景
# 3. 自动联动飞牛影视 (trimmedia.db) 配置，秒级读取已绑定的媒体库文件夹
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_CMD="python3"

# 颜色定义
GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m' # No Color

# 自动发现存储目录与飞牛影视媒体库
select_directory() {
    local prompt_msg="$1"
    local default_dir="$2"
    local filter_category="$3" # movie, jav, 或空
    
    echo -e "\n${CYAN}--------------------------------------------------${NC}"
    echo -e "${BOLD}${prompt_msg}${NC}"
    echo -e "${CYAN}--------------------------------------------------${NC}"

    declare -a DIRS=()
    local idx=1

    # 1. 优先读取飞牛影视 APP (trimmedia.db) 配置的媒体库目录
    local fn_libs_json=$($PYTHON_CMD "$SCRIPT_DIR/feiniu_reader.py" --json 2>/dev/null)
    if [ -n "$fn_libs_json" ] && [ "$fn_libs_json" != "[]" ]; then
        echo -e "${YELLOW}🌟 已从飞牛影视 APP 自动读取到以下媒体库：${NC}"
        while IFS= read -r line; do
            local lib_name=$(echo "$line" | cut -d'|' -f1)
            local lib_dir=$(echo "$line" | cut -d'|' -f2)
            if [ -d "$lib_dir" ]; then
                DIRS+=("$lib_dir")
                echo -e "  [${GREEN}$idx${NC}] 媒体库【${BOLD}$lib_name${NC}】: $lib_dir"
                idx=$((idx + 1))
            fi
        done < <($PYTHON_CMD -c "
import sys, json
try:
    libs = json.loads('''$fn_libs_json''')
    cat_filter = '$filter_category'.lower()
    for lib in libs:
        name = lib.get('name', '')
        if cat_filter == 'jav' and name not in ('aaa', 'JAV', 'jav', 'av', '111'):
            continue
        elif cat_filter == 'movie' and name in ('aaa', 'JAV', 'jav', 'av'):
            continue
        for d in lib.get('dirs', []):
            print(f\"{name}|{d}\")
except Exception:
    pass
")
        echo -e "${CYAN}--------------------------------------------------${NC}"
    fi

    # 2. 补充扫描 /vol00/ 下的外接硬盘
    echo -e "${CYAN}💾 其他检测到的存储路径：${NC}"
    if [ -d "/vol00" ]; then
        for d in /vol00/*; do
            if [ -d "$d" ]; then
                local already_in=0
                for existing in "${DIRS[@]}"; do
                    if [ "$existing" == "$d" ]; then
                        already_in=1
                        break
                    fi
                done
                if [ $already_in -eq 0 ]; then
                    DIRS+=("$d")
                    local bname=$(basename "$d")
                    echo -e "  [${GREEN}$idx${NC}] 外接硬盘: ${BOLD}$bname${NC} ($d)"
                    idx=$((idx + 1))
                fi
            fi
        done
    fi

    # 3. 扫描常用用户存储目录
    for extra_dir in "/vol1/1000/视频" "/vol1/1000/bt"; do
        if [ -d "$extra_dir" ]; then
            local already_in=0
            for existing in "${DIRS[@]}"; do
                if [ "$existing" == "$extra_dir" ]; then
                    already_in=1
                    break
                fi
            done
            if [ $already_in -eq 0 ]; then
                DIRS+=("$extra_dir")
                echo -e "  [${GREEN}$idx${NC}] 本地存储: ${BOLD}$(basename "$extra_dir")${NC} ($extra_dir)"
                idx=$((idx + 1))
            fi
        fi
    done

    echo -e "  [${YELLOW}A${NC}] ${BOLD}自动联动飞牛影视 APP 关联的所有目录 (推荐全量一键流)${NC}"
    echo -e "  [${YELLOW}C${NC}] 自定义输入其他路径"
    echo -e "${CYAN}--------------------------------------------------${NC}"

    if [ -n "$default_dir" ]; then
        echo -e "默认路径: ${YELLOW}$default_dir${NC}"
    fi

    if ! read -p "请选择序号 (1-$((idx - 1)))，或输入 A / C: " choice; then
        return 1
    fi
    choice=$(echo "$choice" | tr '[:lower:]' '[:upper:]')

    if [ "$choice" == "A" ]; then
        SELECTED_DIR="ALL_FEINIU"
        echo -e "已选定: ${GREEN}自动联动飞牛影视全部配置目录${NC}\n"
        return 0
    elif [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le "${#DIRS[@]}" ]; then
        SELECTED_DIR="${DIRS[$((choice - 1))]}"
    elif [ "$choice" == "C" ]; then
        read -p "请输入完整绝对路径: " custom_dir
        SELECTED_DIR="$custom_dir"
    elif [ -z "$choice" ] && [ -n "$default_dir" ]; then
        SELECTED_DIR="$default_dir"
    else
        echo -e "${RED}输入无效，使用默认路径或退出${NC}"
        SELECTED_DIR="$default_dir"
    fi

    if [ "$SELECTED_DIR" != "ALL_FEINIU" ] && [ ! -d "$SELECTED_DIR" ]; then
        echo -e "${RED}错误：所选目录不存在: $SELECTED_DIR${NC}"
        return 1
    fi
    echo -e "已选定目录: ${GREEN}$SELECTED_DIR${NC}\n"
    return 0
}

# ==============================================================================
# 常规电影功能模块 (TMDB + 豆瓣引擎)
# ==============================================================================

do_movie_all_in_one() {
    select_directory "【常规电影一键流：选择目标电影目录】" "/vol00/ST1000NM0033-9ZM173/电影" "movie" || return

    echo -e "\n${BOLD}${CYAN}=== 第 1 步：常规电影智能整理与规范化 ===${NC}"
    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/organize_movies.py"
    else
        $PYTHON_CMD "$SCRIPT_DIR/organize_movies.py" -d "$SELECTED_DIR"
    fi

    echo -e "\n${BOLD}${CYAN}=== 第 2 步：TMDB / 豆瓣 官方元数据智能刮削 ===${NC}"
    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/scrape_movies.py"
    else
        $PYTHON_CMD "$SCRIPT_DIR/scrape_movies.py" -d "$SELECTED_DIR"
    fi

    echo -e "\n${GREEN}======================================================${NC}"
    echo -e "${GREEN}🎉 常规电影整理与刮削完成！已规范为独立目录并生成海报与NFO！${NC}"
    echo -e "${GREEN}🔄 已自动向飞牛影视 APP 下发媒体库实时刷新任务，无需手动点击！${NC}"
    echo -e "${GREEN}======================================================${NC}"
}

do_movie_organize() {
    select_directory "【选择要整理的常规电影目录】" "/vol00/ST1000NM0033-9ZM173/电影" "movie" || return
    echo -e "请选择运行模式："
    echo -e "  [1] ${GREEN}正式执行整理${NC} (建立专属独立文件夹、规范片名、迁移字幕、清理垃圾)"
    echo -e "  [2] ${YELLOW}预演模式 (Dry-Run)${NC} (仅预览规划调整清单，不修改任何文件)"
    read -p "请选择 (默认 1): " mode_choice

    local flags=""
    [ "$mode_choice" == "2" ] && flags="--dry-run"

    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/organize_movies.py" $flags
    else
        $PYTHON_CMD "$SCRIPT_DIR/organize_movies.py" -d "$SELECTED_DIR" $flags
    fi
}

do_movie_scrape() {
    select_directory "【选择要刮削的常规电影目录】" "/vol00/ST1000NM0033-9ZM173/电影" "movie" || return
    echo -e "请选择刮削模式："
    echo -e "  [1] ${GREEN}增量刮削${NC} (默认：跳过已有海报与NFO的电影)"
    echo -e "  [2] ${YELLOW}强制重新刮削${NC} (覆盖更新已有元数据与海报)"
    echo -e "  [3] ${CYAN}预演模式 (Dry-Run)${NC} (仅检索模拟，不下载)"
    read -p "请选择 (默认 1): " scrape_choice

    local flags=""
    [ "$scrape_choice" == "2" ] && flags="--force"
    [ "$scrape_choice" == "3" ] && flags="--dry-run"

    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/scrape_movies.py" $flags
    else
        $PYTHON_CMD "$SCRIPT_DIR/scrape_movies.py" -d "$SELECTED_DIR" $flags
    fi
}

# ==============================================================================
# JAV / 番号功能模块 (DMM 官方引擎)
# ==============================================================================

do_jav_all_in_one() {
    select_directory "【番号 JAV 一键流：选择目标影视目录】" "/vol00/Hitachi HDS721050CLA362" "jav" || return

    echo -e "\n${BOLD}${CYAN}=== 第 1 步：番号自动智能整理与规范化 ===${NC}"
    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/organize_videos.py"
    else
        $PYTHON_CMD "$SCRIPT_DIR/organize_videos.py" -d "$SELECTED_DIR"
    fi

    echo -e "\n${BOLD}${CYAN}=== 第 2 步：DMM 官方元数据智能刮削 (双规格封面) ===${NC}"
    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/scrape_feiniu.py"
    else
        $PYTHON_CMD "$SCRIPT_DIR/scrape_feiniu.py" -d "$SELECTED_DIR"
    fi

    echo -e "\n${GREEN}======================================================${NC}"
    echo -e "${GREEN}🎉 番号影片处理完成！已规范为独立目录并生成本地NFO与双海报！${NC}"
    echo -e "${GREEN}🔄 已自动向飞牛影视 APP 下发媒体库实时刷新任务，无需手动点击！${NC}"
    echo -e "${GREEN}======================================================${NC}"
}

do_jav_organize() {
    select_directory "【选择要整理的番号视频目录】" "/vol00/Hitachi HDS721050CLA362" "jav" || return
    echo -e "请选择运行模式："
    echo -e "  [1] ${GREEN}正式执行整理${NC} (规范番号、按系列/番号分目录、清理垃圾与空目录)"
    echo -e "  [2] ${YELLOW}预演模式 (Dry-Run)${NC} (仅查看待移动清单，不修改任何文件)"
    read -p "请选择 (默认 1): " mode_choice

    local flags=""
    [ "$mode_choice" == "2" ] && flags="--dry-run"

    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/organize_videos.py" $flags
    else
        $PYTHON_CMD "$SCRIPT_DIR/organize_videos.py" -d "$SELECTED_DIR" $flags
    fi
}

do_jav_scrape() {
    select_directory "【选择要刮削的番号视频目录】" "/vol00/Hitachi HDS721050CLA362" "jav" || return
    echo -e "请选择刮削模式："
    echo -e "  [1] ${GREEN}增量刮削${NC} (默认：跳过已有海报与NFO的影片，自动升级竖版海报)"
    echo -e "  [2] ${YELLOW}强制重新刮削${NC} (覆盖更新已有元数据与海报)"
    echo -e "  [3] ${CYAN}预演模式 (Dry-Run)${NC} (仅扫描影片列表，不下载)"
    read -p "请选择 (默认 1): " scrape_choice

    local flags=""
    [ "$scrape_choice" == "2" ] && flags="--force"
    [ "$scrape_choice" == "3" ] && flags="--dry-run"

    if [ "$SELECTED_DIR" == "ALL_FEINIU" ]; then
        $PYTHON_CMD "$SCRIPT_DIR/scrape_feiniu.py" $flags
    else
        $PYTHON_CMD "$SCRIPT_DIR/scrape_feiniu.py" -d "$SELECTED_DIR" $flags
    fi
}

# ==============================================================================
# 实用辅助工具模块
# ==============================================================================

do_compare() {
    echo -e "\n${BOLD}${CYAN}=== 多目录/多硬盘重复视频比对与挑选 ===${NC}"
    select_directory "【请选择第 1 个比对目录 (目录 A)】" "/vol00/Hitachi HDS721050CLA362" || return
    local dir_a="$SELECTED_DIR"

    select_directory "【请选择第 2 个比对目录 (目录 B)】" "/vol00/WDC WD5000AAKX-603CA0" || return
    local dir_b="$SELECTED_DIR"

    echo -e "请选择处理方式："
    echo -e "  [1] ${GREEN}交互式决策${NC} (在终端中逐个比对并按数字挑选保留哪一份)"
    echo -e "  [2] ${CYAN}全自动保留大文件${NC} (所有重复项自动保留体积最大/画质更优者，清理冗余副本)"
    echo -e "  [3] ${YELLOW}仅预演比对 (Dry-Run)${NC} (生成比对报告表格，不执行任何删除)"
    read -p "请选择 (默认 1): " comp_choice

    local flags=""
    [ "$comp_choice" == "2" ] && flags="--auto"
    [ "$comp_choice" == "3" ] && flags="--dry-run"

    $PYTHON_CMD "$SCRIPT_DIR/compare_videos.py" "$dir_a" "$dir_b" $flags
}

do_clean_mac_junk() {
    select_directory "【选择要深度清理垃圾的目录】" "/vol00/ST1000NM0033-9ZM173/电影" || return
    echo -e "\n${YELLOW}正在扫描并清理 macOS 隐藏垃圾 (._*)、迅雷临时文件与种子...${NC}"
    $PYTHON_CMD -c "
import sys
sys.path.insert(0, '$SCRIPT_DIR')
from organize_movies import clean_junk_in_dir
count = clean_junk_in_dir('$SELECTED_DIR', dry_run=False)
print(f'✅ 清理完毕！已成功清除 {count} 个隐藏垃圾与残留文件。')
"
}

do_refresh_feiniu() {
    echo -e "\n${BOLD}${CYAN}=== 飞牛影视 (trim-media) 媒体库实时刷新 ===${NC}\n"
    echo -e "请选择要刷新的媒体库范围："
    echo -e "  [1] ${GREEN}刷新全部媒体库${NC} (常规电影 + 番号/JAV + 动漫等)"
    echo -e "  [2] ${CYAN}仅刷新常规电影库${NC}"
    echo -e "  [3] ${YELLOW}仅刷新番号/JAV影视库${NC}"
    echo -e "  [4] 按指定目录刷新对应媒体库"
    echo -e "  [5] 查看飞牛影视当前挂载与媒体库状态"
    read -p "请选择 (默认 1): " ref_choice

    case "$ref_choice" in
        2)
            $PYTHON_CMD "$SCRIPT_DIR/feiniu_refresher.py" --category movie
            ;;
        3)
            $PYTHON_CMD "$SCRIPT_DIR/feiniu_refresher.py" --category jav
            ;;
        4)
            select_directory "【选择要刷新的媒体库目录】" "/vol00/ST1000NM0033-9ZM173/电影" || return
            $PYTHON_CMD "$SCRIPT_DIR/feiniu_refresher.py" --path "$SELECTED_DIR"
            ;;
        5)
            $PYTHON_CMD "$SCRIPT_DIR/feiniu_refresher.py" --list
            ;;
        *)
            $PYTHON_CMD "$SCRIPT_DIR/feiniu_refresher.py" --all
            ;;
    esac
    echo -e "\n${GREEN}✅ 飞牛影视媒体库刷新任务已成功下发，飞牛影视正在后台同步加载！${NC}"
}

do_show_feiniu_info() {
    echo -e "\n${BOLD}${CYAN}=== 飞牛影视 (fnOS Video) 媒体库配置信息 ===${NC}\n"
    $PYTHON_CMD "$SCRIPT_DIR/feiniu_reader.py"
}

do_smart_search() {
    echo -e "\n${BOLD}${CYAN}=== 🔍 智能万能磁力检索与下载 (番号 / 电影双引擎) ===${NC}\n"
    read -p "请输入番号、电影名或网页网址: " search_input
    if [ -z "$search_input" ]; then
        echo -e "${YELLOW}输入为空，返回主菜单。${NC}"
        return
    fi
    echo -e "\n${YELLOW}请选择下载与处理方式：${NC}"
    echo -e "  [1] ${GREEN}仅检索并展示磁力链接 (保存至 magnets.txt 与 history 台账)${NC}"
    echo -e "  [2] ${CYAN}检索并立即调用本地 aria2c 高速下载${NC}"
    echo -e "  [3] 优先匹配中文字幕/国语音轨 (-zh)"
    echo -e "  [4] 优先中字并直接调用 aria2c 下载 (-zh --download)"
    read -p "请选择 (默认 1): " search_mode

    case "$search_mode" in
        2)
            $PYTHON_CMD "$SCRIPT_DIR/search.py" "$search_input" --download
            ;;
        3)
            $PYTHON_CMD "$SCRIPT_DIR/search.py" "$search_input" -zh
            ;;
        4)
            $PYTHON_CMD "$SCRIPT_DIR/search.py" "$search_input" -zh --download
            ;;
        *)
            $PYTHON_CMD "$SCRIPT_DIR/search.py" "$search_input"
            ;;
    esac
}

do_movie_search() {
    echo -e "\n${BOLD}${CYAN}=== 🎬 电影磁力检索 (TMDB识别 + 4K/1080p/中字) ===${NC}\n"
    read -p "请输入想要搜索的电影名称 (如: 流浪地球 / 奥本海默 / Inception): " movie_name
    if [ -z "$movie_name" ]; then
        echo -e "${YELLOW}输入为空，返回主菜单。${NC}"
        return
    fi
    echo -e "\n${YELLOW}请选择画质与过滤偏好：${NC}"
    echo -e "  [1] ${GREEN}默认智能优选 (做种数 + 4K/1080p 均衡推荐)${NC}"
    echo -e "  [2] ${CYAN}优先中文字幕 / 国语配音 (-zh)${NC}"
    echo -e "  [3] 限定 4K UHD 超高清画质 (--res 4k)"
    echo -e "  [4] 4K UHD + 中文字幕/国语 (--res 4k -zh)"
    echo -e "  [5] 搜索并立即调用本地 aria2c 高速下载 (--download)"
    read -p "请选择 (默认 1): " movie_mode

    case "$movie_mode" in
        2)
            $PYTHON_CMD "$SCRIPT_DIR/movie_downloader.py" -q "$movie_name" -zh
            ;;
        3)
            $PYTHON_CMD "$SCRIPT_DIR/movie_downloader.py" -q "$movie_name" --res 4k
            ;;
        4)
            $PYTHON_CMD "$SCRIPT_DIR/movie_downloader.py" -q "$movie_name" --res 4k -zh
            ;;
        5)
            $PYTHON_CMD "$SCRIPT_DIR/movie_downloader.py" -q "$movie_name" -zh --download
            ;;
        *)
            $PYTHON_CMD "$SCRIPT_DIR/movie_downloader.py" -q "$movie_name"
            ;;
    esac
}

do_jav_search() {
    echo -e "\n${BOLD}${CYAN}=== 🔞 番号/JAV 专属磁力检索 ===${NC}\n"
    read -p "请输入番号 (支持多个以空格分隔，如 CAWD-980 SNOS-477): " jav_codes
    if [ -z "$jav_codes" ]; then
        echo -e "${YELLOW}输入为空，返回主菜单。${NC}"
        return
    fi
    echo -e "\n${YELLOW}请选择检索选项：${NC}"
    echo -e "  [1] ${GREEN}默认推荐最佳做种 (优先防死种)${NC}"
    echo -e "  [2] ${CYAN}优先匹配中文字幕 (-zh)${NC}"
    echo -e "  [3] 优先匹配无码破解 (-un)${NC}"
    echo -e "  [4] 开启实时 UDP Tracker 探针校验 (-v)${NC}"
    echo -e "  [5] 检索并立即调用本地 aria2c 高速下载 (--download)"
    read -p "请选择 (默认 1): " jav_mode

    case "$jav_mode" in
        2)
            $PYTHON_CMD "$SCRIPT_DIR/magnet_downloader.py" -c $jav_codes -zh
            ;;
        3)
            $PYTHON_CMD "$SCRIPT_DIR/magnet_downloader.py" -c $jav_codes -un
            ;;
        4)
            $PYTHON_CMD "$SCRIPT_DIR/magnet_downloader.py" -c $jav_codes -zh -v
            ;;
        5)
            $PYTHON_CMD "$SCRIPT_DIR/magnet_downloader.py" -c $jav_codes -zh --download
            ;;
        *)
            $PYTHON_CMD "$SCRIPT_DIR/magnet_downloader.py" -c $jav_codes
            ;;
    esac
}

# ==============================================================================
# 控制台中枢主菜单
# ==============================================================================

while true; do
    echo -e "\n${CYAN}======================================================${NC}"
    echo -e "${BOLD}${GREEN}   🐮 飞牛 NAS (fnOS) 影视全能管理与控制中枢${NC}"
    echo -e "${CYAN}======================================================${NC}"
    echo -e "${YELLOW}【🔍 磁力检索与极速下载 (内置 aria2c 高速下载)】${NC}"
    echo -e "  [${GREEN}1${NC}] ${BOLD}${CYAN}智能万能搜索 (输入番号或电影名，自动识别调度对应引擎)${NC}"
    echo -e "  [${GREEN}2${NC}] 电影多源磁力检索 (TMDB双语联动 + 4K/1080p/中字优选)"
    echo -e "  [${GREEN}3${NC}] 番号专属磁力检索 (Sukebei + 防死种算法 + Tracker探针)"
    echo -e ""
    echo -e "${YELLOW}【🎬 常规电影专区 (TMDB / 豆瓣双引擎)】${NC}"
    echo -e "  [${GREEN}4${NC}] ${BOLD}${CYAN}一键全流程：常规电影 自动整理 + 智能刮削${NC}"
    echo -e "  [${GREEN}5${NC}] 智能整理常规电影 (规范单片独立目录、按年份分类、迁移字幕)"
    echo -e "  [${GREEN}6${NC}] 智能刮削常规电影 (TMDB官方中文海报、16:9横版壁纸与NFO)"
    echo -e ""
    echo -e "${YELLOW}【🔞 番号 / JAV 专区 (DMM 官方引擎)】${NC}"
    echo -e "  [${GREEN}7${NC}] ${BOLD}${CYAN}一键全流程：番号视频 自动整理 + 智能刮削${NC}"
    echo -e "  [${GREEN}8${NC}] 智能整理番号视频 (规范番号、按系列/番号独立分层)"
    echo -e "  [${GREEN}9${NC}] 智能刮削番号视频 (DMM官方源极速下载双规格海报与NFO)"
    echo -e ""
    echo -e "${YELLOW}【🛠️ 辅助管理与飞牛影视联动】${NC}"
    echo -e "  [${GREEN}10${NC}] 多盘 / 多目录影视查重比对 (智能检测重复，保留高清画质)"
    echo -e "  [${GREEN}11${NC}] 执行后台自动计划任务 (全自动跨库整理与刮削)"
    echo -e "  [${GREEN}12${NC}] 🧹 深度清理 macOS 隐藏垃圾 (._* 缓存、种子与空目录)"
    echo -e "  [${GREEN}13${NC}] ${CYAN}🔄 实时刷新飞牛影视元数据 (强制触发重新扫描与加载)${NC}"
    echo -e "  [${GREEN}14${NC}] ${YELLOW}查看飞牛影视 APP 媒体库配置 (读取已绑定文件夹)${NC}"
    echo -e "  [${GREEN}15${NC}] ${BOLD}${CYAN}🌐 管理/重启 Web 控制台服务 (http://$(hostname -I | awk '{print $1}'):8090)${NC}"
    echo -e "  [${RED}0${NC}] 退出"
    echo -e "${CYAN}------------------------------------------------------${NC}"
    if ! read -p "请输入选项 [0-15]: " main_choice; then
        echo -e "\n检测到输入结束，退出。"
        exit 0
    fi

    case "$main_choice" in
        1) do_smart_search ;;
        2) do_movie_search ;;
        3) do_jav_search ;;
        4) do_movie_all_in_one ;;
        5) do_movie_organize ;;
        6) do_movie_scrape ;;
        7) do_jav_all_in_one ;;
        8) do_jav_organize ;;
        9) do_jav_scrape ;;
        10) do_compare ;;
        11)
            echo -e "\n${BOLD}正在执行计划任务全量处理...${NC}"
            bash "$SCRIPT_DIR/cron_organize_and_scrape.sh"
            ;;
        12) do_clean_mac_junk ;;
        13) do_refresh_feiniu ;;
        14) do_show_feiniu_info ;;
        15)
            echo -e "\n${CYAN}正在重启并查看 fnos-media-hub.service 状态...${NC}"
            sudo systemctl restart fnos-media-hub.service
            systemctl status fnos-media-hub.service --no-pager
            ;;
        0)
            echo -e "\n感谢使用，祝观影愉快！👋\n"
            exit 0
            ;;
        *)
            echo -e "\n${RED}无效输入，请输入 0-15 之间的数字。${NC}"
            ;;
    esac

    echo -e "\n按回车键继续..."
    if ! read -r; then
        exit 0
    fi
done

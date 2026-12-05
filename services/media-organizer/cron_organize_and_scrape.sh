#!/usr/bin/env bash
# ==============================================================================
# 飞牛 NAS (fnOS) 计划任务后台自动整理与刮削脚本
# 可配置于：fnOS Web 控制面板 -> 计划任务 (定时触发，如每晚 03:00 执行)
# 特性：
# 1. 自动读取飞牛影视 APP (trimmedia.db) 配置的所有媒体库目录，全自动分类处理；
# 2. 番号 JAV 专区：调用 DMM 官方引擎生成 2:3 竖版海报 + 16:9 横版背景 + NFO；
# 3. 常规电影专区：调用 TMDB + 豆瓣双引擎生成官方中文海报、背景壁纸与 NFO；
# 4. 支持传参: --jav (仅处理番号库), --movie (仅处理常规电影库), --all (默认全量处理)
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$SCRIPT_DIR/logs"
mkdir -p "$LOG_DIR"

TODAY=$(date "+%Y-%m-%d")
LOG_FILE="$LOG_DIR/task_${TODAY}.log"
PYTHON_CMD="python3"

log() {
    local msg="[$(date "+%Y-%m-%d %H:%M:%S")] $1"
    echo "$msg"
    echo "$msg" >> "$LOG_FILE"
}

log "=========================================================="
log "🚀 开始执行飞牛 NAS 影视智能自动整理与刮削任务..."
log "=========================================================="

MODE="ALL"
if [ "$1" == "--jav" ]; then
    MODE="JAV"
elif [ "$1" == "--movie" ]; then
    MODE="MOVIE"
fi

# ==============================================================================
# 1. 处理番号 / JAV 媒体库
# ==============================================================================
if [ "$MODE" == "ALL" ] || [ "$MODE" == "JAV" ]; then
    log "----------------------------------------------------------"
    log "🔞 [1/2] 正在检索并处理飞牛影视中的【番号/JAV】媒体库..."
    log "----------------------------------------------------------"

    declare -a JAV_DIRS=()
    while IFS= read -r line; do
        [ -n "$line" ] && JAV_DIRS+=("$line")
    done < <($PYTHON_CMD "$SCRIPT_DIR/feiniu_reader.py" --dirs-only --category jav 2>/dev/null)

    # 兜底
    if [ ${#JAV_DIRS[@]} -eq 0 ]; then
        if [ -d "/vol00/Hitachi HDS721050CLA362" ]; then
            JAV_DIRS+=("/vol00/Hitachi HDS721050CLA362")
        fi
    fi

    log "📋 番号库扫描目录列表 (${#JAV_DIRS[@]} 个):"
    for jd in "${JAV_DIRS[@]}"; do
        log "   • $jd"
    done

    for target in "${JAV_DIRS[@]}"; do
        # 安全防御：严禁扫描动漫、电影或非JAV目录
        target_lower=$(echo "$target" | tr '[:upper:]' '[:lower:]')
        if [[ "$target_lower" =~ 动漫|anime|wdc\ wd5000aakx-603ca0 ]]; then
            log "⚠️ [安全拦截] 发现非番号/动漫目录: $target，自动跳过番号整理与刮削！"
            continue
        fi
        log "📁 [番号库] 正在处理: $target"
        
        # 整理
        log "  -> 正在规范番号与目录分层..."
        $PYTHON_CMD "$SCRIPT_DIR/organize_videos.py" -d "$target" >> "$LOG_FILE" 2>&1
        
        # 刮削
        log "  -> 正在调用 DMM 官方引擎刮削双规格封面..."
        $PYTHON_CMD "$SCRIPT_DIR/scrape_feiniu.py" -d "$target" >> "$LOG_FILE" 2>&1
    done
    log "✅ 番号/JAV 媒体库处理完成！"
fi

# ==============================================================================
# 2. 处理常规电影媒体库
# ==============================================================================
if [ "$MODE" == "ALL" ] || [ "$MODE" == "MOVIE" ]; then
    log "----------------------------------------------------------"
    log "🎬 [2/2] 正在检索并处理飞牛影视中的【常规电影】媒体库..."
    log "----------------------------------------------------------"

    declare -a MOVIE_DIRS=()
    while IFS= read -r line; do
        [ -n "$line" ] && MOVIE_DIRS+=("$line")
    done < <($PYTHON_CMD "$SCRIPT_DIR/feiniu_reader.py" --dirs-only --category movie 2>/dev/null)

    # 兜底
    if [ ${#MOVIE_DIRS[@]} -eq 0 ]; then
        if [ -d "/vol00/ST1000NM0033-9ZM173/电影" ]; then
            MOVIE_DIRS+=("/vol00/ST1000NM0033-9ZM173/电影")
        fi
    fi

    log "📋 常规电影库扫描目录列表 (${#MOVIE_DIRS[@]} 个):"
    for md in "${MOVIE_DIRS[@]}"; do
        log "   • $md"
    done

    for target in "${MOVIE_DIRS[@]}"; do
        log "📁 [电影库] 正在处理: $target"
        
        # 整理
        log "  -> 正在规范单片独立目录与清除垃圾..."
        $PYTHON_CMD "$SCRIPT_DIR/organize_movies.py" -d "$target" >> "$LOG_FILE" 2>&1
        
        # 刮削
        log "  -> 正在调用 TMDB + 豆瓣双引擎抓取中文海报与 NFO..."
        $PYTHON_CMD "$SCRIPT_DIR/scrape_movies.py" -d "$target" >> "$LOG_FILE" 2>&1
    done
    log "✅ 常规电影媒体库处理完成！"
fi

log "----------------------------------------------------------"
log "🔄 正在通知飞牛影视 APP 实时重新加载媒体库与元数据..."
log "----------------------------------------------------------"
$PYTHON_CMD "$SCRIPT_DIR/feiniu_refresher.py" --all >> "$LOG_FILE" 2>&1
log "✅ 飞牛影视媒体库刷新任务已成功下发！"

log "=========================================================="
log "🎉 飞牛影视全部自动整理与刮削任务已顺利完成！"
log "💡 详情可查看日志文件: $LOG_FILE"
log "=========================================================="

# 清理超过 30 天的旧日志
find "$LOG_DIR" -name "task_*.log" -type f -mtime +30 -delete 2>/dev/null

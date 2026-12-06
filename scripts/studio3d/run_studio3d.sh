#!/bin/sh
# 8765 启动自检 + 启动。
#
# 为什么需要它：systemd 单元原先直接 ExecStart 相册应用的 venv 解释器。
# 相册被卸载/重装时 appdata 会一起清掉，venv 消失，systemd 只报
# `status=203/EXEC`，日志里看不出「是 venv 没了」还是「代码坏了」。
# 这里把三种失败（源码缺失 / 解释器缺失 / 导入失败）分别说清楚再退出。
#
# 退出码 78 = EX_CONFIG，systemd 会记为 config 错误，便于和崩溃区分。

set -eu

APP_ROOT="${SPATIAL_LAB_ROOT:-/vol1/@appdata/spatial-3d-lab}"
SRC_DIR="${APP_ROOT}/src"
PKG_DIR="${APP_ROOT}/packages"
PY_PATH="${SRC_DIR}:${PKG_DIR}"
PY="${SPATIAL_LAB_PYTHON:-/vol1/@appdata/spatial_album/.venv/bin/python}"
VIEWER="${APP_ROOT}/viewer/index.html"
# 用 mktemp 而不是固定路径：服务以 root 跑、手工排查常以普通用户跑，
# 固定路径会留下一个别人写不进去的文件，报错还会伪装成「导入失败」。
ERR_FILE="$(mktemp "${TMPDIR:-/tmp}/studio3d-import.XXXXXX" 2>/dev/null || true)"
[ -n "${ERR_FILE}" ] || ERR_FILE=/dev/null

log() { printf '[studio3d] %s\n' "$*" >&2; }

log "自检开始：APP_ROOT=${APP_ROOT} PY=${PY}"

if [ ! -d "${SRC_DIR}/spatial_lab" ]; then
    log "FATAL 源码目录不存在：${SRC_DIR}/spatial_lab"
    log "       修复：python scripts/deploy_studio3d.py（从仓库同步 src/ 与 viewer/）"
    exit 78
fi

if [ ! -x "${PY}" ]; then
    log "FATAL 解释器不可执行：${PY}"
    log "       8765 借用相册应用的 venv；相册被卸载/重装会把它一起带走。"
    log "       修复：重装相册应用，或用 SPATIAL_LAB_PYTHON 指定其它解释器"
    exit 78
fi

if [ ! -f "${VIEWER}" ]; then
    log "WARN 缺少 ${VIEWER}：工作台首页会 404，API 仍可用"
fi

if ! PYTHONPATH="${PY_PATH}" "${PY}" -c 'import spatial_lab.api_app' 2>"${ERR_FILE}"; then
    log "FATAL 模块导入失败（PYTHONPATH=${PY_PATH}）："
    [ "${ERR_FILE}" = /dev/null ] || sed 's/^/       /' "${ERR_FILE}" >&2
    exit 78
fi
[ "${ERR_FILE}" = /dev/null ] || rm -f "${ERR_FILE}"

log "自检通过，启动 uvicorn：port=${SPATIAL_LAB_PORT:-8765}"

# 显式导出 APP_ROOT：api_app 的根目录不再靠「目录层数」反推（M7b）。
# 少了这一行，源码挪一层就会首页 404 而 API 照常响应，问题极难定位。
exec env PYTHONPATH="${PY_PATH}" SPATIAL_LAB_ROOT="${APP_ROOT}" "${PY}" -m spatial_lab.api_app

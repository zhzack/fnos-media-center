#!/bin/bash
# 开机后按官方流程拉起自研 fnOS 应用（appcenter-cli start），并等待端口就绪。
# 安装位置：/usr/local/sbin/fnos-apps-autostart
# 由 fnos-apps-autostart.service 调用，日志：/var/log/fnos-apps-autostart.log
set -u

LOG=/var/log/fnos-apps-autostart.log
CLI=/usr/trim/bin/appcenter-cli
APPS="spatial_album:8810 fnos_hub:8899"
WAIT_ROUNDS=45
WAIT_STEP=2

log() { printf '%s %s\n' "$(date '+%F %T')" "$*" >>"${LOG}"; }

port_up() {
    (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null || return 1
    exec 3>&-
    return 0
}

if [ ! -x "${CLI}" ]; then
    log "ERROR appcenter-cli 不存在：${CLI}"
    exit 1
fi

for pair in ${APPS}; do
    app="${pair%%:*}"
    port="${pair##*:}"

    if port_up "${port}"; then
        log "${app} 已在监听 ${port}，跳过"
        continue
    fi

    log "启动 ${app}（appcenter-cli start）"
    if ! "${CLI}" start "${app}" >>"${LOG}" 2>&1; then
        log "WARN ${app} start 返回非零，继续等待端口"
    fi

    up=0
    i=0
    while [ "${i}" -lt "${WAIT_ROUNDS}" ]; do
        if port_up "${port}"; then up=1; break; fi
        sleep "${WAIT_STEP}"
        i=$((i + 1))
    done

    if [ "${up}" -eq 1 ]; then
        log "OK ${app} 已就绪：${port}"
    else
        log "ERROR ${app} 等待 ${port} 超时（${WAIT_ROUNDS}x${WAIT_STEP}s）"
    fi
done

exit 0

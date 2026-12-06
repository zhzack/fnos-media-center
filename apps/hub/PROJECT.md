---
name: fnos-hub
status: active
priority: P1
category: tools
group: ""
repo_mode: standalone
deploy: feiniu-nas
ports: [8899]
url: "http://192.168.68.146:8899"
---

# fnos-hub (飞牛总控中心)

> **一句话定位**：打包为飞牛 fnOS 原生 `.fpk` 桌面应用，统一聚合 NAS 系统运维、Clash/Mihomo 代理控制、Media Hub 媒体检索下载、空间相册与视频管理、Spatial 3D Lab 工作台为一体化单入口应用。

## 常用命令
```powershell
# 一键同步源码至飞牛 NAS、fnpack 打包并用 appcenter-cli 安装/升级
.\deploy_nas.ps1
```

## 当前进度与断点（最后更新：2026-12-06）
- **当前状态**：已完成 `v1.1.0` 一体化集成（含 Clash 原生控制面板、三路同源反代工作区、以及 `spatial_album` 视频索引与 Range 流播放升级），已在飞牛 NAS 运行。
- **已知问题 / 阻塞**：待接入远程仓库备份。

## 待办事项 (TODO)
- [ ] 初始化 Git 仓库并推送远程备份

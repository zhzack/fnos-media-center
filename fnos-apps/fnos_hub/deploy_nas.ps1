$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$NasHost = if ($env:FNOS_HOST) { $env:FNOS_HOST } else { "b1ue@192.168.68.146" }
$RemoteDir = "/home/b1ue/fnos_hub_build"
$LocalTar = Join-Path $env:TEMP "fnos_hub_src.tar.gz"
$SudoPass = $env:FNOS_SUDO_PASS
if (-not $SudoPass) {
    $sec = Read-Host "Enter NAS sudo password for $NasHost" -AsSecureString
    $SudoPass = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
}

function Assert-Ok($msg) {
    if ($LASTEXITCODE -ne 0) { throw "$msg (exit=$LASTEXITCODE)" }
}

Write-Host ">>> 1. 打包并上传源码至飞牛 NAS ($RemoteDir)..." -ForegroundColor Cyan
if (Test-Path $LocalTar) { Remove-Item $LocalTar -Force }
tar -C $ProjectDir --exclude="*.fpk" --exclude="__pycache__" --exclude=".git" -czf $LocalTar .
Assert-Ok "本地打包失败"

ssh -o BatchMode=yes $NasHost "rm -rf $RemoteDir && mkdir -p $RemoteDir"
Assert-Ok "创建远程目录失败"

scp -o BatchMode=yes $LocalTar "${NasHost}:${RemoteDir}/src.tar.gz"
Assert-Ok "SCP 上传失败"

Write-Host ">>> 2. 解压并执行 fnpack build 打包 .fpk..." -ForegroundColor Cyan
ssh -o BatchMode=yes $NasHost "cd $RemoteDir && tar -xzf src.tar.gz && rm -f src.tar.gz && sed -i 's/\r$//' manifest cmd/* config/privilege config/resource app/ui/config && chmod +x cmd/* app/server/app.py && fnpack build --nosign && test -f fnos_hub.fpk"
Assert-Ok "fnpack build 失败"

Write-Host ">>> 3. 通过 appcenter-cli 安装并启动 fnos_hub..." -ForegroundColor Cyan
ssh -o BatchMode=yes $NasHost "cd $RemoteDir && echo '$SudoPass' | sudo -S appcenter-cli install-fpk ./fnos_hub.fpk -v 1 && echo '$SudoPass' | sudo -S appcenter-cli start fnos_hub && echo '$SudoPass' | sudo -S appcenter-cli check fnos_hub"
Assert-Ok "appcenter-cli 安装或启动失败"

Remove-Item $LocalTar -Force -ErrorAction SilentlyContinue
Write-Host ">>> 完成！访问地址: http://192.168.68.146:8899" -ForegroundColor Green

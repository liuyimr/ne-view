<#
  打包 Windows 便携发行包：dist\ne-view-v<版本>-win64.zip
  用法（在仓库根目录）：
      powershell -ExecutionPolicy Bypass -File scripts\build-portable.ps1
      powershell -ExecutionPolicy Bypass -File scripts\build-portable.ps1 -Version 1.2.1

  前置条件：仓库根目录已有 runtime\（便携 Python + 依赖）。CI 里由 release.yml 负责生成。
  打包内容：start.bat / install.bat / backend / web / docs / LICENSE 等；排除 data、runtime 之外的开发产物。
#>
param(
    [string]$Version = "1.2.0",
    [string]$OutDir = "dist"
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Push-Location $repo
try {
    $name = "ne-view-v$Version-win64"
    $stage = Join-Path $OutDir $name

    if (-not (Test-Path "runtime\python.exe")) {
        throw "缺少 runtime\python.exe —— 请先准备便携运行时（CI 里由 release.yml 下载 embeddable Python 并安装依赖）。"
    }
    if (-not (Test-Path "web\img\logo.png")) { Write-Host "警告：缺少 web\img\logo.png，界面会回落到 NE 文字块" -ForegroundColor Yellow }

    Write-Host "==> 清理 $stage"
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
    New-Item -ItemType Directory -Path $stage -Force | Out-Null

    # 需要随包分发的条目（白名单，避免把 data / .git / dist 带进去）
    $items = @(
        "backend", "web", "docs", "runtime",
        "start.bat", "install.bat", "启动大屏.bat", "设置开机自启.bat", "取消开机自启.bat",
        "README.md", "README.en.md", "LICENSE", "THIRD_PARTY_LICENSES.md", "SECURITY.md", "CHANGELOG.md"
    )
    foreach ($i in $items) {
        if (-not (Test-Path $i)) { Write-Host "跳过（不存在）：$i" -ForegroundColor DarkYellow; continue }
        Write-Host "    + $i"
        Copy-Item $i -Destination $stage -Recurse -Force
    }

    # 运行时减肥：去掉字节码缓存
    $rt = Join-Path $stage "runtime"
    Get-ChildItem $rt -Recurse -Force -Directory |
        Where-Object { $_.Name -eq "__pycache__" } |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    Get-ChildItem $rt -Recurse -Force -File -Filter "*.pyc" -ErrorAction SilentlyContinue |
        Remove-Item -Force -ErrorAction SilentlyContinue

    # 干净的数据目录（首次启动自动建库）
    New-Item -ItemType Directory -Path (Join-Path $stage "data") -Force | Out-Null
    Get-ChildItem (Join-Path $stage "data") -Force | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

    # 版本号写进包内说明
    $stamp = @"
NE-View v$Version  ·  Windows x64 便携包
解压后双击 start.bat 启动，浏览器访问 http://127.0.0.1:8000/
默认账号 admin / admin123，登录后请立即修改密码。
详细说明见 README.md，许可见 LICENSE（Apache-2.0）。

打包时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
"@
    Set-Content -LiteralPath (Join-Path $stage "版本说明.txt") -Value $stamp -Encoding UTF8

    $zip = Join-Path $OutDir "$name.zip"
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Write-Host "==> 压缩 $zip"
    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip -CompressionLevel Optimal

    $hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    $size = [math]::Round((Get-Item $zip).Length / 1MB, 1)
    "$hash  $name.zip" | Set-Content -LiteralPath "$zip.sha256" -Encoding ASCII

    Write-Host ""
    Write-Host "完成：$zip（$size MB）" -ForegroundColor Green
    Write-Host "SHA256：$hash"
    Write-Host "校验文件：$zip.sha256"
}
finally {
    Pop-Location
}
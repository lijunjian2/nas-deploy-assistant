# 构建 NAS部署助手 一键安装包
# 用法（在本目录执行）：powershell -ExecutionPolicy Bypass -File .\build.ps1
# 可选参数：-Payload <客户端 exe 路径>，默认使用 ..\deploy-client\dist\NAS部署助手.exe
param(
  [string]$Payload = ''
)
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
if ([string]::IsNullOrEmpty($Payload)) {
  $Payload = Join-Path (Split-Path $root -Parent) 'deploy-client\dist\NAS部署助手.exe'
}
if (-not (Test-Path -LiteralPath $Payload)) { throw "找不到源程序：$Payload（请先执行 deploy-client\build_client.py 打包客户端）" }

$payloadTmp = Join-Path $env:TEMP ("nas_setup_payload_{0}.bin" -f $PID)
Copy-Item -LiteralPath $Payload -Destination $payloadTmp -Force
$out = Join-Path $root 'NAS部署助手-一键安装包.exe'

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) { throw "找不到 C# 编译器：$csc" }

$cscArgs = @(
  '/nologo'
  '/target:winexe'
  '/platform:anycpu'
  '/optimize+'
  '/codepage:65001'
  "/win32icon:$root\nas.ico"
  "/win32manifest:$root\app.manifest"
  "/resource:$payloadTmp,NASDeployPayload"
  "/resource:$root\nas.ico,NASIcon"
  "/out:$out"
  '/r:System.dll'
  '/r:System.Core.dll'
  '/r:System.Drawing.dll'
  '/r:System.Windows.Forms.dll'
  '/r:System.Security.dll'
  "$root\Installer.cs"
)

try {
  & $csc $cscArgs
  if ($LASTEXITCODE -ne 0) { throw "编译失败，退出码 $LASTEXITCODE" }
} finally {
  if ([IO.File]::Exists($payloadTmp)) { [IO.File]::Delete($payloadTmp) }
}

$fi = Get-Item -LiteralPath $out
"OK -> $($fi.FullName)  $([math]::Round($fi.Length/1MB,2)) MB"

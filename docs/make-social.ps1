# 生成 GitHub Social preview 图（1280x640）
# 用法：powershell -ExecutionPolicy Bypass -File .\make-social.ps1
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$root = Split-Path $PSScriptRoot -Parent
$shot = Join-Path $root 'docs\screenshots\deploy-page.png'
$out = Join-Path $root 'docs\screenshots\social-preview.png'
if (-not (Test-Path -LiteralPath $shot)) { throw "找不到截图：$shot" }

$W = 1280
$H = 640
$bmp = New-Object System.Drawing.Bitmap($W, $H, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::ClearTypeGridFit

# 背景渐变
$bg = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
    (New-Object System.Drawing.Point(0, 0)),
    (New-Object System.Drawing.Point($W, $H)),
    ([System.Drawing.Color]::FromArgb(255, 9, 15, 30)),
    ([System.Drawing.Color]::FromArgb(255, 22, 41, 92)))
$g.FillRectangle($bg, 0, 0, $W, $H)

# 右上角光晕
$glowPath = New-Object System.Drawing.Drawing2D.GraphicsPath
$gx = 760
$gy = -260
$glowPath.AddEllipse($gx, $gy, 900, 900)
$glow = New-Object System.Drawing.Drawing2D.PathGradientBrush($glowPath)
$glow.CenterColor = [System.Drawing.Color]::FromArgb(70, 59, 130, 246)
$glow.SurroundColors = @([System.Drawing.Color]::FromArgb(0, 59, 130, 246))
$g.FillPath($glow, $glowPath)

$yahei = New-Object System.Drawing.FontFamily('Microsoft YaHei')

function New-Font([single]$size, [System.Drawing.FontStyle]$style) {
    return New-Object System.Drawing.Font($yahei, $size, $style, [System.Drawing.GraphicsUnit]::Pixel)
}

# 顶部标签
$fTag = New-Font 20 ([System.Drawing.FontStyle]::Regular)
$bTag = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 96, 165, 250))
$g.DrawString('WINDOWS 客户端 · 1PANEL · DOCKER COMPOSE', $fTag, $bTag, 72, 132)

# 主标题
$fTitle = New-Font 62 ([System.Drawing.FontStyle]::Bold)
$bWhite = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 248, 250, 252))
$g.DrawString('NAS部署助手', $fTitle, $bWhite, 68, 172)

# 副标题
$fSub = New-Font 28 ([System.Drawing.FontStyle]::Regular)
$bSub = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 203, 213, 225))
$g.DrawString('点三下，把 Docker 项目装进你的 NAS', $fSub, $bSub, 70, 262)

# 分隔条
$bar = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 59, 130, 246))
$g.FillRectangle($bar, 72, 322, 84, 4)

# 特性
$fFeat = New-Font 21 ([System.Drawing.FontStyle]::Regular)
$bFeat = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 148, 163, 184))
$feats = @(
    '三个商店：Docker Hub / GitHub / 1Panel',
    '自动生成 Compose，上传、拉镜像、起容器',
    '凭据只存在本机，不经第三方服务器'
)
$y = 360
foreach ($t in $feats) {
    $g.DrawString('·', $fFeat, $bar, 72, $y)
    $g.DrawString($t, $fFeat, $bFeat, 92, $y)
    $y += 42
}

# 底部地址
$fUrl = New-Font 18 ([System.Drawing.FontStyle]::Regular)
$bUrl = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 100, 116, 139))
$g.DrawString('github.com/lijunjian2/nas-deploy-assistant', $fUrl, $bUrl, 72, 566)

# 右侧截图
$img = [System.Drawing.Image]::FromFile($shot)
$tw = 512
$th = [int]($tw * $img.Height / $img.Width)
$tx = 700
$ty = [int](($H - $th) / 2)

# 阴影
$shadow = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(90, 0, 0, 0))
$g.FillRectangle($shadow, $tx + 10, $ty + 12, $tw, $th)
$g.DrawImage($img, $tx, $ty, $tw, $th)
$border = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(255, 51, 65, 85), 2)
$g.DrawRectangle($border, $tx, $ty, $tw, $th)
$img.Dispose()
$g.Dispose()

$bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
"SOCIAL -> $out  $((New-Object IO.FileInfo($out)).Length) bytes"

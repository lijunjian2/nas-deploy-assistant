# Builds a multi-size NAS icon (nas.ico) for the installer.
# Usage: powershell -ExecutionPolicy Bypass -File .\make-icon.ps1
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

function New-RoundRect([single]$x, [single]$y, [single]$w, [single]$h, [single]$r) {
    $p = New-Object System.Drawing.Drawing2D.GraphicsPath
    $d = $r * 2
    $p.AddArc($x, $y, $d, $d, 180, 90)
    $p.AddArc($x + $w - $d, $y, $d, $d, 270, 90)
    $p.AddArc($x + $w - $d, $y + $h - $d, $d, $d, 0, 90)
    $p.AddArc($x, $y + $h - $d, $d, $d, 90, 90)
    $p.CloseFigure()
    return $p
}

$B = 256
$bmp = New-Object System.Drawing.Bitmap($B, $B, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$g.Clear([System.Drawing.Color]::Transparent)

# rounded blue background
$bg = New-RoundRect 6 6 244 244 58
$bgc = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
    (New-Object System.Drawing.Point(0, 0)),
    (New-Object System.Drawing.Point(0, 256)),
    ([System.Drawing.Color]::FromArgb(255, 59, 130, 246)),
    ([System.Drawing.Color]::FromArgb(255, 30, 64, 175)))
$g.FillPath($bgc, $bg)

# chassis
$body = New-RoundRect 36 24 184 208 28
$bodyc = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
    (New-Object System.Drawing.Point(0, 24)),
    (New-Object System.Drawing.Point(0, 232)),
    ([System.Drawing.Color]::FromArgb(255, 255, 255, 255)),
    ([System.Drawing.Color]::FromArgb(255, 203, 213, 225)))
$g.FillPath($bodyc, $body)
$edge = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(70, 15, 23, 42), [single]3)
$g.DrawPath($edge, $body)

# top panel
$st = $g.Save()
$g.SetClip($body)
$tp = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 226, 232, 240))
$g.FillRectangle($tp, 36, 24, 184, 38)
$g.Restore($st)

# three drive bays
$sb = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 71, 85, 105))
$hb = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 148, 163, 184))
foreach ($y in 74, 118, 162) {
    $sp = New-RoundRect 58 $y 140 40 8
    $g.FillPath($sb, $sp)
    $sp.Dispose()
    $hp = New-RoundRect 68 ($y + 9) 20 22 6
    $g.FillPath($hb, $hp)
    $hp.Dispose()
}

# status leds
$led = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 34, 197, 94))
$g.FillEllipse($led, 160, 206, 18, 18)
$led2 = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 56, 189, 248))
$g.FillEllipse($led2, 128, 212, 9, 9)
$g.Dispose()

$prev = Join-Path $env:TEMP 'nas_icon_preview.png'
$bmp.Save($prev, [System.Drawing.Imaging.ImageFormat]::Png)

$sizes = @(256, 128, 64, 48, 32, 16)
$png = @{}
foreach ($s in $sizes) {
    $t = New-Object System.Drawing.Bitmap($s, $s, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $gg = [System.Drawing.Graphics]::FromImage($t)
    $gg.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $gg.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $gg.Clear([System.Drawing.Color]::Transparent)
    $gg.DrawImage($bmp, 0, 0, $s, $s)
    $gg.Dispose()
    $ms = New-Object System.IO.MemoryStream
    $t.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
    $png[$s] = $ms.ToArray()
    $ms.Dispose()
    $t.Dispose()
}
$bmp.Dispose()

$icoPath = Join-Path $PSScriptRoot 'nas.ico'
$fs = [System.IO.File]::Create($icoPath)
$bw = New-Object System.IO.BinaryWriter($fs)
$bw.Write([UInt16]0)
$bw.Write([UInt16]1)
$bw.Write([UInt16]$sizes.Count)
$off = 6 + 16 * $sizes.Count
foreach ($s in $sizes) {
    $b = $png[$s]
    $dim = 0
    if ($s -lt 256) { $dim = $s }
    $bw.Write([byte]$dim)
    $bw.Write([byte]$dim)
    $bw.Write([byte]0)
    $bw.Write([byte]0)
    $bw.Write([UInt16]1)
    $bw.Write([UInt16]32)
    $bw.Write([UInt32]$b.Length)
    $bw.Write([UInt32]$off)
    $off += $b.Length
}
foreach ($s in $sizes) { $bw.Write($png[$s]) }
$bw.Flush()
$bw.Dispose()
$fs.Dispose()

"ICO -> $icoPath  $((New-Object IO.FileInfo($icoPath)).Length) bytes"
"PREVIEW -> $prev"

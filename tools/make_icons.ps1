# Rebuilds the raster icons from archway/data/ui/icon.svg (Windows, needs Microsoft Edge):
#
#   archway/data/ui/icon.png   256 px, the tile in the Archipelago Launcher
#   archway/data/icon.ico      16 to 256 px, for the desktop shortcut
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\make_icons.ps1
#
# Edge draws the SVG once at 1024 px; the smaller sizes are scaled down from that.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$root = Split-Path -Parent $PSScriptRoot
$svg = Join-Path $root 'archway\data\ui\icon.svg'
$png = Join-Path $root 'archway\data\ui\icon.png'
$ico = Join-Path $root 'archway\data\icon.ico'

$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
          "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $edge) { throw 'Microsoft Edge was not found' }

$work = Join-Path ([IO.Path]::GetTempPath()) ("archway-icons-" + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $big = Join-Path $work 'big.png'
    $url = ([Uri]$svg).AbsoluteUri
    # its own profile folder, so a running Edge is not asked to do this
    $arguments = @('--headless=new', '--disable-gpu', '--hide-scrollbars', "--user-data-dir=$work\profile",
                   '--default-background-color=00000000', '--window-size=1024,1024', "--screenshot=$big", $url)
    Start-Process -FilePath $edge -ArgumentList $arguments -Wait -WindowStyle Hidden
    if (-not (Test-Path $big)) { throw 'Edge did not write the picture' }

    $source = [Drawing.Image]::FromFile($big)
    function Resize([int]$size) {
        $bitmap = New-Object Drawing.Bitmap $size, $size, ([Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [Drawing.Graphics]::FromImage($bitmap)
        $g.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::HighQuality
        $g.CompositingQuality = [Drawing.Drawing2D.CompositingQuality]::HighQuality
        $attributes = New-Object Drawing.Imaging.ImageAttributes
        $attributes.SetWrapMode([Drawing.Drawing2D.WrapMode]::TileFlipXY)     # no dark fringe at the edges
        $rect = New-Object Drawing.Rectangle 0, 0, $size, $size
        $g.DrawImage($source, $rect, 0, 0, $source.Width, $source.Height, [Drawing.GraphicsUnit]::Pixel, $attributes)
        $g.Dispose()
        return $bitmap
    }
    function PngBytes($bitmap) {
        $stream = New-Object IO.MemoryStream
        $bitmap.Save($stream, [Drawing.Imaging.ImageFormat]::Png)
        return ,$stream.ToArray()
    }
    function BmpBytes($bitmap) {
        # the form small icons take inside an .ico: header, pixels bottom-up as BGRA, then a 1-bit mask
        $size = $bitmap.Width
        $rect = New-Object Drawing.Rectangle 0, 0, $size, $size
        $data = $bitmap.LockBits($rect, [Drawing.Imaging.ImageLockMode]::ReadOnly, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $pixels = New-Object byte[] ($size * $size * 4)
        [Runtime.InteropServices.Marshal]::Copy($data.Scan0, $pixels, 0, $pixels.Length)
        $bitmap.UnlockBits($data)
        $stream = New-Object IO.MemoryStream
        $w = New-Object IO.BinaryWriter $stream
        $maskRow = [int]([Math]::Ceiling($size / 32.0) * 4)
        $w.Write([int]40); $w.Write([int]$size); $w.Write([int]($size * 2)); $w.Write([int16]1); $w.Write([int16]32)
        $w.Write([int]0); $w.Write([int]($pixels.Length + $maskRow * $size)); $w.Write([int]0); $w.Write([int]0); $w.Write([int]0); $w.Write([int]0)
        for ($y = $size - 1; $y -ge 0; $y--) { $w.Write($pixels, $y * $size * 4, $size * 4) }
        for ($y = $size - 1; $y -ge 0; $y--) {
            $row = New-Object byte[] $maskRow
            for ($x = 0; $x -lt $size; $x++) {
                if ($pixels[($y * $size + $x) * 4 + 3] -eq 0) { $row[[int][Math]::Floor($x / 8)] = $row[[int][Math]::Floor($x / 8)] -bor (0x80 -shr ($x % 8)) }
            }
            $w.Write($row)
        }
        $w.Flush()
        return ,$stream.ToArray()
    }

    $tile = Resize 256
    $tile.Save($png, [Drawing.Imaging.ImageFormat]::Png)

    $sizes = 16, 20, 24, 32, 40, 48, 64, 128, 256
    $images = foreach ($size in $sizes) {
        $bitmap = Resize $size
        $bytes = if ($size -ge 256) { PngBytes $bitmap } else { BmpBytes $bitmap }
        $bitmap.Dispose()
        [pscustomobject]@{ Size = $size; Bytes = $bytes }
    }
    $out = New-Object IO.MemoryStream
    $w = New-Object IO.BinaryWriter $out
    $w.Write([int16]0); $w.Write([int16]1); $w.Write([int16]$images.Count)
    $offset = 6 + 16 * $images.Count
    foreach ($image in $images) {
        $w.Write([byte]($image.Size % 256)); $w.Write([byte]($image.Size % 256)); $w.Write([byte]0); $w.Write([byte]0)
        $w.Write([int16]1); $w.Write([int16]32); $w.Write([int]$image.Bytes.Length); $w.Write([int]$offset)
        $offset += $image.Bytes.Length
    }
    foreach ($image in $images) { $w.Write($image.Bytes) }
    $w.Flush()
    [IO.File]::WriteAllBytes($ico, $out.ToArray())
    $tile.Dispose(); $source.Dispose()
    "wrote $png ($((Get-Item $png).Length) bytes)"
    "wrote $ico ($((Get-Item $ico).Length) bytes, sizes: $($sizes -join ', '))"
}
finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}

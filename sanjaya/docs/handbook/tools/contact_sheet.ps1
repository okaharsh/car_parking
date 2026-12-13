# Tiles images into one sheet for review.
param([string[]]$Files, [string]$Out, [int]$Columns = 3, [int]$CellWidth = 640, [int]$CellHeight = 460)
Add-Type -AssemblyName System.Drawing
$rows = [math]::Ceiling($Files.Count / $Columns)
$sheet = New-Object System.Drawing.Bitmap ($Columns * $CellWidth), ($rows * $CellHeight)
$g = [System.Drawing.Graphics]::FromImage($sheet)
$g.InterpolationMode = "HighQualityBicubic"
$g.Clear([System.Drawing.Color]::Gray)
$font = New-Object System.Drawing.Font "Arial", 11
for ($i = 0; $i -lt $Files.Count; $i++) {
    $img = [System.Drawing.Image]::FromFile($Files[$i])
    $x = ($i % $Columns) * $CellWidth
    $y = [math]::Floor($i / $Columns) * $CellHeight
    $scale = [math]::Min(($CellWidth - 8) / $img.Width, ($CellHeight - 24) / $img.Height)
    $g.DrawImage($img, [int]($x + 4), [int]($y + 20), [int]($img.Width * $scale), [int]($img.Height * $scale))
    $g.FillRectangle([System.Drawing.Brushes]::White, $x, $y, $CellWidth, 18)
    $g.DrawString([IO.Path]::GetFileName($Files[$i]), $font, [System.Drawing.Brushes]::Black, $x + 4, $y)
    $img.Dispose()
}
$sheet.Save($Out, [System.Drawing.Imaging.ImageFormat]::Jpeg)
$g.Dispose()
$sheet.Dispose()

# Renders PDF pages to PNG with the PDF renderer built into Windows, then tiles them into contact sheets.
param(
  [string]$Pdf = (Join-Path (Split-Path -Parent $PSScriptRoot) "SANJAYA_Project_Handbook.pdf"),
  [Parameter(Mandatory = $true)][string]$OutDir,
  [int]$From = 1,
  [int]$To = 999,
  [int]$Width = 900,
  [int]$PerSheet = 8
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]

$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 }
$asTaskResult = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$asTaskAction = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Wait-Result($operation, [Type]$type) { $task = $asTaskResult.MakeGenericMethod($type).Invoke($null, @($operation)); $task.Wait(); $task.Result }
function Wait-Action($action) { $asTaskAction.Invoke($null, @($action)).Wait() }

New-Item -ItemType Directory -Force $OutDir | Out-Null
$file = Wait-Result ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Pdf)) ([Windows.Storage.StorageFile])
$doc = Wait-Result ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
$last = [Math]::Min($To, [int]$doc.PageCount)
$pages = @()
for ($n = $From; $n -le $last; $n++) {
  $page = $doc.GetPage($n - 1)
  $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
  $options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
  $options.DestinationWidth = $Width
  Wait-Action ($page.RenderToStreamAsync($stream, $options))
  $net = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream.GetInputStreamAt(0))
  $png = Join-Path $OutDir ("page_{0:D3}.png" -f $n)
  $target = [System.IO.File]::Create($png)
  $net.CopyTo($target)
  $target.Close()
  $page.Dispose()
  $pages += $png
}

$columns = [Math]::Min(4, $PerSheet)
$cellW = 440
$cellH = 622
$sheet = 0
for ($start = 0; $start -lt $pages.Count; $start += $PerSheet) {
  $sheet++
  $group = $pages[$start..([Math]::Min($start + $PerSheet, $pages.Count) - 1)]
  $rows = [Math]::Ceiling(@($group).Count / $columns)
  $bitmap = New-Object System.Drawing.Bitmap ($columns * $cellW), ($rows * $cellH)
  $g = [System.Drawing.Graphics]::FromImage($bitmap)
  $g.Clear([System.Drawing.Color]::FromArgb(90, 90, 100))
  $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
  $i = 0
  foreach ($path in $group) {
    $image = [System.Drawing.Image]::FromFile($path)
    $x = ($i % $columns) * $cellW + 4
    $y = [Math]::Floor($i / $columns) * $cellH + 4
    $g.FillRectangle([System.Drawing.Brushes]::White, $x, $y, $cellW - 8, $cellH - 8)
    $g.DrawImage($image, $x, $y, $cellW - 8, [int](($cellW - 8) * $image.Height / $image.Width))
    $image.Dispose()
    $i++
  }
  $g.Dispose()
  $out = Join-Path $OutDir ("sheet_{0:D2}.png" -f $sheet)
  $bitmap.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
  $bitmap.Dispose()
  Write-Output $out
}
Write-Output "pages=$($doc.PageCount)"

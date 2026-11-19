$Directory = $env:PEAKCUT_OCR_DIR
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
    $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Get-Result($Operation, [type]$ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
if (!$engine) { throw 'The Windows English OCR language pack is unavailable.' }
Get-ChildItem -LiteralPath $Directory -Filter '*.jpg' -File | Sort-Object Name | ForEach-Object {
    $file = [System.IO.File]::OpenRead($_.FullName)
    $stream = $null
    try {
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($file)
        $decoder = Get-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Get-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $result = Get-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            if ($env:PEAKCUT_OCR_MODE -eq 'adbreak') {
                [Console]::WriteLine(($result.Text -replace '[\r\n]+', ' '))
                return
            }
            if ($_.BaseName.StartsWith('feed-')) {
                $words = foreach ($line in $result.Lines) {
                    foreach ($word in $line.Words) {
                        $box = $word.BoundingRect
                        if ($word.Text -match '^[\p{L}][\p{L}\p{N}]{1,22}$' -and $box.Height -ge 13) {
                            [pscustomobject]@{ text=$word.Text; x=[int]($box.X + $box.Width/2); y=[int]($box.Y + $box.Height/2) }
                        }
                    }
                }
                foreach ($left in $words) {
                    if ($left.x -gt 540) { continue }
                    foreach ($right in $words) {
                        if ($right.x -lt 560 -or $right.x - $left.x -lt 225 -or [Math]::Abs($right.y - $left.y) -gt 13) { continue }
                        [Console]::WriteLine(('{0} {1} {2} {3} {4} {5}' -f $_.BaseName,$left.x,$left.y,$right.x,$left.text,$right.text))
                    }
                }
                return
            }
            foreach ($line in $result.Lines) {
                if ($line.Text -match '^[^\p{L}\p{N}]*(ACE|CLUTCH?)[^\p{L}\p{N}]*$') {
                    $label = if ($Matches[1] -eq 'ACE') { 'ACE' } else { 'CLUTCH' }
                    [Console]::WriteLine(('{0} {1}' -f $_.BaseName,$label))
                }
            }
        } finally { $bitmap.Dispose() }
    } finally {
        if ($stream) { $stream.Dispose() }
        $file.Dispose()
    }
}

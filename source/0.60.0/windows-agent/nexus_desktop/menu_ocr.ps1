
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$engineType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$async = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1
function Wait-MenuOperation($op, $type) {
    $task = $async.MakeGenericMethod($type).Invoke($null, @($op))
    return $task.GetAwaiter().GetResult()
}
$memory = [IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($memory)
$memory.Position = 0
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
$decoder = Wait-MenuOperation ($decoderType::CreateAsync($stream)) $decoderType
$bitmap = Wait-MenuOperation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
$language = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new($env:NEXUS_MENU_LANGUAGE)
$engine = $engineType::TryCreateFromLanguage($language)
if (!$engine) { $engine = $engineType::TryCreateFromUserProfileLanguages() }
if (!$engine) { exit 3 }
$result = Wait-MenuOperation ($engine.RecognizeAsync($bitmap)) $resultType
$words = foreach ($line in $result.Lines) {
    foreach ($word in $line.Words) {
        $r = $word.BoundingRect
        [pscustomobject]@{text=$word.Text; x=$r.X; y=$r.Y; w=$r.Width; h=$r.Height}
    }
}
ConvertTo-Json -InputObject @($words) -Compress

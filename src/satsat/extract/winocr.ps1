<#
  Windows 내장 OCR(Windows.Media.Ocr)로 폴더 안의 PNG를 읽는다.
  출력: 한 줄에 JSON 하나 {"file": 이름, "lines": [줄...], "error": 사유}  (UTF-8)
  원문은 표준 출력으로만 넘기고 파일로 쓰지 않는다. 호출하는 쪽이 작업 폴더를 지운다.
#>
param(
    [Parameter(Mandatory = $true)][string]$Dir,
    [string]$Lang = "ko"
)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
function Wait-WinRt($op, [Type]$resultType) {
    $task = $asTaskGeneric.MakeGenericMethod($resultType).Invoke($null, @($op))
    $null = $task.Wait(-1)
    return $task.Result
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($Lang))
if ($null -eq $engine) {
    [Console]::Out.WriteLine((@{ error = "ocr_language_missing" } | ConvertTo-Json -Compress))
    exit 2
}

Get-ChildItem -LiteralPath $Dir -Filter *.png | Sort-Object Name | ForEach-Object {
    $name = $_.Name
    try {
        $file = Wait-WinRt ([Windows.Storage.StorageFile]::GetFileFromPathAsync($_.FullName)) ([Windows.Storage.StorageFile])
        $stream = Wait-WinRt ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Wait-WinRt ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-WinRt ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-WinRt ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = @($result.Lines | ForEach-Object { $_.Text })
        $stream.Dispose()
        [Console]::Out.WriteLine((@{ file = $name; lines = $lines } | ConvertTo-Json -Compress))
    }
    catch {
        [Console]::Out.WriteLine((@{ file = $name; error = $_.Exception.GetType().Name } | ConvertTo-Json -Compress))
    }
}

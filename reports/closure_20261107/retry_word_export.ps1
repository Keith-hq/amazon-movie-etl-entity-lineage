$ErrorActionPreference='Stop'
$qaWord=[Runtime.InteropServices.Marshal]::GetActiveObject('Word.Application')
$qaWord.Options.PrintBackground=$false
$qaPdf=Join-Path (Split-Path $qaWord.ActiveDocument.Path -Parent) 'reports/closure_20261107/technical-preview.pdf'
Write-Output $qaPdf
$qaWord.ActiveDocument.ExportAsFixedFormat($qaPdf,17)
Write-Output 'exported'

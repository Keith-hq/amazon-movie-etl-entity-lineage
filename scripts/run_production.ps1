[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$DataRoot = 'D:/datasets/amazon-movie-etl-entity-lineage',
    [string]$PythonExe,
    [switch]$SkipIndependentAudit
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
if (-not $PythonExe) { $PythonExe = Join-Path $ProjectRoot '.venv/Scripts/python.exe' }
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
$rawDir = Join-Path $DataRoot 'raw'
$source = Join-Path $rawDir 'movies.txt.gz'
$metadataSource = Join-Path $rawDir 'meta_Movies_and_TV.json.gz'
$db = Join-Path $DataRoot 'warehouse.sqlite'
$reports = Join-Path $ProjectRoot 'reports/production'
$metadataOutput = Join-Path $DataRoot 'metadata/normalized.jsonl'
$auditOutput = Join-Path $reports 'source_audit.json'
$ingestOutput = Join-Path $reports 'ingest.json'
$metadataOutputReport = Join-Path $reports 'metadata.json'
$integrationOutput = Join-Path $reports 'integration.json'
$feedOutput = Join-Path $reports 'metadata_feed_sync.json'
$qualityOutput = Join-Path $reports 'quality.json'
$exportDir = Join-Path $reports 'export'

foreach ($path in @($source, $metadataSource)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Required verified input is missing: $path. Finish the immutable download before starting production."
    }
}
New-Item -ItemType Directory -Force -Path $reports,(Split-Path $metadataOutput) | Out-Null

function Invoke-PythonCapture {
    param([string[]]$Arguments, [string]$CapturePath)
    $tmp = "$CapturePath.$([guid]::NewGuid().ToString('N')).tmp"
    # Progress output is a log stream, not one JSON object. Structured stage
    # reports are written by Python to explicit report paths.
    $stdout = "$tmp.stdout"
    $stderr = "$tmp.stderr"
    $quotedArguments = @($Arguments | ForEach-Object { '"' + ($_ -replace '(\\*)"','$1$1\"' -replace '(\\+)$','$1$1') + '"' })
    $process = Start-Process -FilePath $PythonExe -ArgumentList $quotedArguments -WorkingDirectory $ProjectRoot -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    $process.WaitForExit()
    if (Test-Path -LiteralPath $stdout -PathType Leaf) { Move-Item -LiteralPath $stdout -Destination $tmp -Force }
    if (Test-Path -LiteralPath $stderr -PathType Leaf) { Add-Content -LiteralPath $tmp -Value (Get-Content -LiteralPath $stderr -Encoding UTF8 -ErrorAction SilentlyContinue) -Encoding UTF8 }
    Remove-Item -LiteralPath $stdout,$stderr -Force -ErrorAction SilentlyContinue
    if ($process.ExitCode -ne 0) {
        $failureLog = "$CapturePath.failed.$([guid]::NewGuid().ToString('N')).log"
        Move-Item -LiteralPath $tmp -Destination $failureLog -ErrorAction Stop
        $failureHash = (Get-FileHash -LiteralPath $failureLog -Algorithm SHA256).Hash.ToLowerInvariant()
        throw "Python stage failed ($($process.ExitCode)); diagnostics: $failureLog; SHA256: $failureHash"
    }
    Move-Item -LiteralPath $tmp -Destination $CapturePath -Force
    return (Get-Content -LiteralPath $CapturePath -Raw -Encoding UTF8)
}

function Start-CheckedProcess {
    param([string]$Name, [string[]]$Arguments, [string]$LogPath)
    $stdout = "$LogPath.stdout.tmp"
    $stderr = "$LogPath.stderr.tmp"
    # Windows Start-Process joins ArgumentList; quote every literal argument.
    $quotedArguments = @($Arguments | ForEach-Object { '"' + ($_ -replace '(\\*)"','$1$1\"' -replace '(\\+)$','$1$1') + '"' })
    $process = Start-Process -FilePath $PythonExe -ArgumentList $quotedArguments -WorkingDirectory $ProjectRoot -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    return [pscustomobject]@{Name=$Name; Process=$process; Stdout=$stdout; Stderr=$stderr; Log=$LogPath}
}

Write-Host "[production] validating and importing source review corpus; independent audit runs in parallel."
$ingestProc = Start-CheckedProcess 'ingest' @('-m','amazon_etl','ingest','--source',$source,'--db',$db) (Join-Path $reports 'ingest.log')
$auditProc = $null
if (-not $SkipIndependentAudit) {
    $auditProc = Start-CheckedProcess 'source_audit' @('-m','amazon_etl.source_audit',$source,'--output',$auditOutput) (Join-Path $reports 'source_audit.log')
}
$processes = @($ingestProc,$auditProc) | Where-Object { $_ }
$processes | ForEach-Object { $_.Process.WaitForExit() }
foreach ($item in $processes) {
    Get-Content -LiteralPath $item.Stdout -Encoding UTF8 | Add-Content -LiteralPath $item.Log -Encoding UTF8
    Get-Content -LiteralPath $item.Stderr -Encoding UTF8 | Add-Content -LiteralPath $item.Log -Encoding UTF8
    Remove-Item -LiteralPath $item.Stdout,$item.Stderr -Force -ErrorAction SilentlyContinue
    if ($item.Process.ExitCode -ne 0) { throw "Production $($item.Name) failed with exit code $($item.Process.ExitCode); inspect $($item.Log)" }
}

if (-not $SkipIndependentAudit) {
    $audit = Get-Content -LiteralPath $auditOutput -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $audit.certification_ready) { throw "Independent source census did not certify the downloaded corpus; inspect $auditOutput" }
}

Write-Host '[production] importing UCSD metadata and integrating in bounded JSONL batches.'
Invoke-PythonCapture @('-m','amazon_etl','metadata','--source',$metadataSource,'--db',$db,'--output',$metadataOutput) $metadataOutputReport | Out-Null
$integrationCode = 'import json,sys; from amazon_etl.__main__ import integrate_batches; from amazon_etl.quality import write_json; result=integrate_batches(sys.argv[1],sys.argv[2],sys.argv[3],batch_size=5000); write_json(sys.argv[4],result); print(json.dumps(result))'
Invoke-PythonCapture @('-c',$integrationCode,$db,$metadataOutput,'1.0.0',$integrationOutput) (Join-Path $reports 'integration.stdout.log') | Out-Null
$integrationManifest = Get-Content -LiteralPath $integrationOutput -Raw -Encoding UTF8 | ConvertFrom-Json
if ($integrationManifest.quarantined_count -ne 0) { throw 'Metadata integration quarantined records; feed synchronization is blocked.' }
$feedCode = 'import json,sys; from amazon_etl.entities import finalize_ucsd_feed; print(json.dumps(finalize_ucsd_feed(sys.argv[1],sys.argv[2],sys.argv[3])))'
$metadataManifest = Get-Content -LiteralPath $metadataOutputReport -Raw -Encoding UTF8 | ConvertFrom-Json
Invoke-PythonCapture @('-c',$feedCode,$db,$metadataManifest.file_sha256,'1.0.0') $feedOutput | Out-Null

Write-Host '[production] running strict quality gate and exporting product inventory.'
Invoke-PythonCapture @('-m','amazon_etl','quality','--db',$db,'--output',$qualityOutput,'--source-audit',$auditOutput,'--require-full') (Join-Path $reports 'quality.stdout.log') | Out-Null
Invoke-PythonCapture @('-m','amazon_etl','export','--db',$db,'--output',$exportDir) (Join-Path $reports 'export.json') | Out-Null
$quality = Get-Content -LiteralPath $qualityOutput -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $quality.raw_review_release_ready) { throw "Quality gate rejected production output; nothing was published." }
Write-Host "[production] completed and passed raw quality gate. Reports: $reports"

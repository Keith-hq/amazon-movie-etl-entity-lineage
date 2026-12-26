[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^(T(0[1-9]|1[0-2])|INIT|CRAWL|AUDIT|SUPPLEMENT|SNAP2006|REVIEWPARENT|VERIFY|FAIL)$')][string]$Stage,
    [Parameter(Mandatory=$true)][string]$ProjectRoot,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [Parameter(Mandatory=$true)][string]$DbPath,
    [Parameter(Mandatory=$true)][string]$SourcePath,
    [Parameter(Mandatory=$true)][string]$SnapshotDir,
    [Parameter(Mandatory=$true)][string]$MetadataPath,
    [Parameter(Mandatory=$true)][string]$ReportDir,
    [ValidateRange(1,100)][int]$CrawlLimit = 100
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
if ($Stage -eq 'FAIL') {
    [Console]::Error.WriteLine('PDI predecessor failed; inspect stage logs. No later stage was started.')
    exit 1
}
try {
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw 'Python executable does not exist.' }
    if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) { throw 'Project root does not exist.' }
    $logs = Join-Path $ReportDir 'pdi-stages'
    New-Item -ItemType Directory -Force -Path $logs | Out-Null
    $stamp = Get-Date -Format 'yyyyMMddTHHmmssfff'
    $logPath = Join-Path $logs ($Stage + '-' + $stamp + '-' + [guid]::NewGuid().ToString('N') + '.log')
    $pythonArgs = @('-m', 'amazon_etl')
    switch ($Stage) {
        'INIT' { $pythonArgs += @('init', '--db', $DbPath) }
        'CRAWL' { $pythonArgs += @('crawl-inventory', '--db', $DbPath, '--snapshots', $SnapshotDir, '--limit', $CrawlLimit.ToString(), '--output', (Join-Path $ReportDir 'acquisition')) }
        'AUDIT' { $pythonArgs += @('source-audit', '--source', $SourcePath, '--output', (Join-Path $ReportDir 'source_audit.json')) }
        'SUPPLEMENT' { $pythonArgs = @((Join-Path $ProjectRoot 'scripts/integrate_supplements.py'), '--db', $DbPath, '--output', (Join-Path $ReportDir 'supplement_integration.json')) }
        'SNAP2006' { $pythonArgs = @((Join-Path $ProjectRoot 'scripts/integrate_snap_2006.py'), '--db', $DbPath, '--output', (Join-Path $ReportDir 'snap_2006_integration.json')) }
        'REVIEWPARENT' { $pythonArgs = @((Join-Path $ProjectRoot 'scripts/integrate_review_parent_links.py'), '--db', $DbPath, '--output', (Join-Path $ReportDir 'review_parent_integration.json')) }
        'VERIFY' { $pythonArgs = @((Join-Path $ProjectRoot 'scripts/verify_pdi_production.py'), '--db', $DbPath, '--reports', $ReportDir, '--source-audit', (Join-Path $ReportDir 'source_audit.json')) }
        default { $pythonArgs += @('stage', '--name', $Stage, '--db', $DbPath, '--source', $SourcePath, '--snapshots', $SnapshotDir, '--input', $MetadataPath, '--output', $ReportDir, '--source-audit', (Join-Path $ReportDir 'source_audit.json')) }
    }
    Push-Location -LiteralPath $ProjectRoot
    try {
        # File redirection avoids PDI ExecProcess's sequential stdout/stderr pipe
        # reader filling up during a full import. Exit status is propagated.
        $priorPreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & $PythonExe @pythonArgs *> $logPath
        $stageExitCode = $LASTEXITCODE
        $ErrorActionPreference = $priorPreference
    } finally {
        Pop-Location
    }
    [pscustomobject]@{stage=$Stage; exit_code=$stageExitCode; log_path=$logPath} | ConvertTo-Json -Compress
    exit $stageExitCode
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}

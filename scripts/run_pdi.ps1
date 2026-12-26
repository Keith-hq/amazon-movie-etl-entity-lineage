[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$PdiHome,
    [string]$JavaHome = $env:PENTAHO_JAVA_HOME,
    [ValidatePattern('^J0[0-3]$')][string]$Job = 'J00',
    [string]$ProjectRoot,
    [string]$DbPath,
    [string]$SourcePath,
    [string]$SnapshotDir,
    [string]$MetadataPath,
    [string]$ReportDir,
    [ValidateRange(1,100)][int]$CrawlLimit = 100
)
$ErrorActionPreference = 'Stop'
if (-not $ProjectRoot) { $ProjectRoot = Split-Path -Parent $PSScriptRoot }
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$pythonExe = Join-Path $ProjectRoot '.venv/Scripts/python.exe'
if (-not $DbPath) { $DbPath = Join-Path $ProjectRoot 'data/etl.sqlite' }
if (-not $SourcePath) { $SourcePath = Join-Path $ProjectRoot 'data/raw/movies.txt.gz' }
if (-not $SnapshotDir) { $SnapshotDir = Join-Path $ProjectRoot 'data/snapshots' }
if (-not $ReportDir) { $ReportDir = Join-Path $ProjectRoot 'reports' }
if (-not $MetadataPath) { $MetadataPath = Join-Path $ReportDir 'live_metadata.jsonl' }
$launcher = Join-Path $PSScriptRoot 'invoke_pdi.ps1'
if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) { throw 'Run environment setup first: .venv/Scripts/python.exe is missing.' }
& $pythonExe (Join-Path $ProjectRoot 'pdi/validate_artifacts.py')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
New-Item -ItemType Directory -Force -Path $ReportDir | Out-Null
$logPath = Join-Path $ReportDir ('kitchen-' + $Job + '-' + (Get-Date -Format 'yyyyMMddTHHmmss') + '.log')
$kitchenArgs = @(('/file:' + (Join-Path $ProjectRoot ('pdi/' + $Job + '.kjb'))), '/level:Basic', ('/logfile:' + $logPath))
$values = @{PROJECT_ROOT=$ProjectRoot; PYTHON_EXE=$pythonExe; POWERSHELL_EXE=(Get-Command powershell.exe).Source; DB_PATH=$DbPath; SOURCE_PATH=$SourcePath; SNAPSHOT_DIR=$SnapshotDir; METADATA_PATH=$MetadataPath; REPORT_DIR=$ReportDir; CRAWL_LIMIT=$CrawlLimit.ToString()}
foreach ($entry in $values.GetEnumerator()) { $kitchenArgs += '/param:' + $entry.Key + '=' + $entry.Value }
& $launcher -PdiHome $PdiHome -JavaHome $JavaHome -Engine Kitchen -PdiArguments $kitchenArgs
exit $LASTEXITCODE

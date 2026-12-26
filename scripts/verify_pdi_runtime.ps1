[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$PdiHome,
    [Parameter(Mandatory=$true)][string]$JavaHome,
    [string]$OutputRoot = 'D:/tools/amazon-etl/pdi-smoke',
    [string]$EvidencePath,
    [string]$ProjectRoot
)
$ErrorActionPreference = 'Stop'
if (-not $ProjectRoot) { $ProjectRoot = Split-Path -Parent $PSScriptRoot }
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$PdiHome = (Resolve-Path -LiteralPath $PdiHome).Path
$JavaHome = (Resolve-Path -LiteralPath $JavaHome).Path
$python = Join-Path $ProjectRoot '.venv/Scripts/python.exe'
$launcher = Join-Path $PSScriptRoot 'invoke_pdi.ps1'
$run = Join-Path $OutputRoot ('run-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $run | Out-Null
$env:PENTAHO_JAVA_HOME = $JavaHome
$env:JAVA_HOME = $JavaHome
$env:KETTLE_HOME = Join-Path $run 'kettle-home'
$env:PENTAHO_DI_JAVA_OPTIONS = '-Xms256m -Xmx1024m -Dfile.encoding=UTF-8'
New-Item -ItemType Directory -Force -Path $env:KETTLE_HOME | Out-Null
$ErrorActionPreference = 'Continue' # Java prints its successful version to stderr.
& (Join-Path $JavaHome 'bin/java.exe') -version *> (Join-Path $run 'java-version.log')
$ErrorActionPreference = 'Stop'
if ($LASTEXITCODE -ne 0) { throw 'Java version check failed.' }
Push-Location -LiteralPath $ProjectRoot
try {
    & $python -m amazon_etl demo --output (Join-Path $run 'fixture') *> (Join-Path $run 'fixture.log')
    if ($LASTEXITCODE -ne 0) { throw 'Independent synthetic fixture preparation failed.' }
    $fixture = Get-Content -LiteralPath (Join-Path $run 'fixture/latest_demo.json') -Raw | ConvertFrom-Json
    $source = Join-Path (Split-Path -Parent $fixture.db) 'reviews.txt.gz'
    $values = [ordered]@{
        PROJECT_ROOT=$ProjectRoot; PYTHON_EXE=$python; POWERSHELL_EXE=(Get-Command powershell.exe).Source;
        DB_PATH=(Join-Path $run 'pan.sqlite'); SOURCE_PATH=$source;
        SNAPSHOT_DIR=(Join-Path $run 'snapshots'); METADATA_PATH=(Join-Path $ProjectRoot 'data/fixtures/entities.jsonl');
        REPORT_DIR=(Join-Path $run 'reports'); CRAWL_LIMIT='1'
    }
    $checks = [System.Collections.Generic.List[object]]::new()
    function Invoke-Check([string]$Name,[string]$Engine,[string]$Artifact,[bool]$ExpectSuccess,[System.Collections.IDictionary]$Parameters) {
        $output = Join-Path $run ($Name + '.log')
        $arguments = @(('/file:' + $Artifact), '/level:Basic', '/norep')
        foreach ($key in $Parameters.Keys) { $arguments += '/param:' + $key + '=' + $Parameters[$key] }
        $timer = [System.Diagnostics.Stopwatch]::StartNew()
        & $launcher -PdiHome $PdiHome -JavaHome $JavaHome -Engine $Engine -PdiArguments $arguments *> $output
        $code = $LASTEXITCODE
        $timer.Stop()
        $text = Get-Content -LiteralPath $output -Raw
        $engineStarted = $text -match 'Execute Python stage| - (J00|J01|J03|SMOKE) - ' -and $text -notmatch "Command Line Options|couldn't be loaded"
        $passed = $engineStarted -and $(if ($ExpectSuccess) { $code -eq 0 } else { $code -ne 0 })
        if ($Name -eq 'kitchen-J00-early-failure') {
            $passed = $passed -and $text -match 'Starting entry \[FAIL\]' -and $text -notmatch 'Starting entry \[J0[12]\]'
        }
        if ($Name -eq 'kitchen-J01-reject-partial-source') {
            $passed = $passed -and $text -match 'Starting entry \[AUDIT\]' -and $text -match 'Starting entry \[FAIL\]' -and $text -notmatch 'Starting entry \[T01\]'
        }
        $item = [pscustomobject]@{name=$Name;exit_code=$code;expected_success=$ExpectSuccess;passed=$passed;elapsed_seconds=$timer.Elapsed.TotalSeconds;log=$output;artifact=$Artifact}
        $item | Add-Member -NotePropertyName log_sha256 -NotePropertyValue (Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash.ToLowerInvariant()
        $item | Add-Member -NotePropertyName log_excerpt -NotePropertyValue ((Get-Content -LiteralPath $output -Tail 14) -join "`n")
        $checks.Add($item)
        [pscustomobject]@{name=$Name;exit_code=$code;passed=$passed;elapsed_seconds=$timer.Elapsed.TotalSeconds} | ConvertTo-Json -Compress
    }
    Invoke-Check 'pan-AUDIT-reject-partial-source' 'Pan' (Join-Path $ProjectRoot 'pdi/AUDIT.ktr') $false $values
    Invoke-Check 'pan-T01-success' 'Pan' (Join-Path $ProjectRoot 'pdi/T01.ktr') $true $values
    $values.PYTHON_EXE = Join-Path $run 'missing-python.exe'
    Invoke-Check 'pan-T01-invalid-python' 'Pan' (Join-Path $ProjectRoot 'pdi/T01.ktr') $false $values
    Invoke-Check 'kitchen-J00-early-failure' 'Kitchen' (Join-Path $ProjectRoot 'pdi/J00.kjb') $false $values
    $values.PYTHON_EXE = $python
    Invoke-Check 'pan-T12-reject-partial-source' 'Pan' (Join-Path $ProjectRoot 'pdi/T12.ktr') $false $values
    Invoke-Check 'kitchen-J01-reject-partial-source' 'Kitchen' (Join-Path $ProjectRoot 'pdi/J01.kjb') $false $values
    & $python (Join-Path $ProjectRoot 'scripts/pdi_smoke_support.py') generate $run
    if ($LASTEXITCODE -ne 0) { throw 'Smoke job generation failed.' }
    $values.DB_PATH = Join-Path $run 'kitchen.sqlite'
    Invoke-Check 'kitchen-smoke-success' 'Kitchen' (Join-Path $run 'SMOKE.kjb') $true $values
    Invoke-Check 'kitchen-J03-reject-partial-source' 'Kitchen' (Join-Path $ProjectRoot 'pdi/J03.kjb') $false $values
    $audit = Get-Content -LiteralPath (Join-Path $values.REPORT_DIR 'source_audit.json') -Raw | ConvertFrom-Json
    $counts = & $python (Join-Path $ProjectRoot 'scripts/pdi_smoke_support.py') counts (Join-Path $run 'pan.sqlite') (Join-Path $run 'kitchen.sqlite') | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Sample result validation failed.' }
    $postconditionsPassed = $audit.gzip_crc_verified -and -not $audit.certification_ready -and $audit.counts.reviews -eq 24 -and $audit.counts.products -eq 23
    foreach ($db in $counts) {
        $postconditionsPassed = $postconditionsPassed -and $db.counts.review -eq 24 -and $db.counts.product -eq 23 -and $db.integrity -eq 'ok'
    }
    $detail = (Get-ChildItem -LiteralPath (Join-Path $values.REPORT_DIR 'pdi-stages') -Filter 'T12-*.log' | Get-Content -Raw) -join "`n"
    $postconditionsPassed = $postconditionsPassed -and $detail -match 'Independent source census failed'
    $checks.Add([pscustomobject]@{name='sample-output-and-census-postconditions';passed=[bool]$postconditionsPassed;counts=$counts;independent_census=$audit.counts;partial_source_certified=$audit.certification_ready})
    $artifactHashes = [ordered]@{}
    $files = @((Get-ChildItem -LiteralPath (Join-Path $ProjectRoot 'pdi') -File | Where-Object { $_.Extension -in '.ktr','.kjb' } | ForEach-Object { 'pdi/' + $_.Name })) + @('pdi/invoke_stage.ps1','scripts/invoke_pdi.ps1','scripts/run_pdi.ps1','scripts/verify_pdi_runtime.ps1')
    foreach ($file in $files) { $artifactHashes[$file] = (Get-FileHash -LiteralPath (Join-Path $ProjectRoot $file) -Algorithm SHA256).Hash.ToLowerInvariant() }
    $versionLog = Get-Content -LiteralPath (Join-Path $run 'pan-T01-invalid-python.log') -Raw
    $version = [regex]::Match($versionLog,'version ([0-9.]+-[0-9]+)').Groups[1].Value
    $result = [ordered]@{scope='isolated_synthetic_sample_no_network_crawl';verified_at=(Get-Date).ToUniversalTime().ToString('o');run_directory=$run;java_home=$JavaHome;pdi_home=$PdiHome;pdi_version=$version;checks=@($checks.ToArray());passed=(@($checks | Where-Object {-not $_.passed}).Count -eq 0 -and $version -eq '9.4.0.0-343');artifact_sha256=$artifactHashes;full_production_pipeline_executed=$false;amazon_network_requests=0}
    $result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $run 'runtime.json') -Encoding UTF8
    if ($EvidencePath -and $result.passed) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $EvidencePath) | Out-Null
        $result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $EvidencePath -Encoding UTF8
    }
    $result | ConvertTo-Json -Depth 8
    if (-not $result.passed) { exit 1 }
} finally {
    Pop-Location
}

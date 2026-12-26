[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$PdiHome,
    [ValidateSet('Pan','Kitchen')][string]$Engine = 'Kitchen',
    [string]$JavaHome = $env:PENTAHO_JAVA_HOME,
    [string[]]$PdiArguments = @(),
    [string]$MaxHeap = '1024m'
)
$ErrorActionPreference = 'Stop'
$PdiHome = (Resolve-Path -LiteralPath $PdiHome).Path
if (-not $JavaHome) { $JavaHome = $env:JAVA_HOME }
if (-not $JavaHome) { throw 'Set PENTAHO_JAVA_HOME or pass -JavaHome for a 64-bit Java 11 runtime.' }
$java = Join-Path $JavaHome 'bin/java.exe'
if (-not (Test-Path -LiteralPath $java -PathType Leaf)) { throw "Java executable missing: $java" }
if (-not (Test-Path -LiteralPath (Join-Path $PdiHome 'launcher/launcher.jar'))) { throw 'PDI launcher/launcher.jar is missing.' }
$main = if ($Engine -eq 'Pan') { 'org.pentaho.di.pan.Pan' } else { 'org.pentaho.di.kitchen.Kitchen' }
# Match the official Spoon.bat Java 11 launcher without cmd.exe's argument rewriting or lost exit code.
$javaArgs = @(
    '--add-opens', 'java.base/java.net=ALL-UNNAMED',
    '--add-opens', 'java.base/java.lang=ALL-UNNAMED',
    '--add-opens', 'java.base/sun.net.www.protocol.jar=ALL-UNNAMED',
    '-Xms256m', ('-Xmx' + $MaxHeap), '-Dfile.encoding=UTF-8',
    '-Djava.library.path=libswt/win64', '-Djava.locale.providers=COMPAT,SPI',
    '-Duser.language=en', '-Duser.country=US'
)
if ($env:KETTLE_HOME) { $javaArgs += '-DKETTLE_HOME=' + $env:KETTLE_HOME }
$javaArgs += @('-jar', 'launcher/launcher.jar', '-lib', '../libswt/win64', '-main', $main)
$javaArgs += $PdiArguments
Push-Location -LiteralPath $PdiHome
try {
    # Windows PowerShell represents native stderr as ErrorRecord objects.
    # Preserve the process exit code even for intentionally failing jobs.
    $ErrorActionPreference = 'Continue'
    & $java @javaArgs 2>&1 | ForEach-Object { Write-Output $_.ToString() }
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
} finally {
    Pop-Location
}
exit $code

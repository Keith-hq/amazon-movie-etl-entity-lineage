$ErrorActionPreference = 'Stop'
$url = 'https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw/meta_categories/meta_Movies_and_TV.jsonl.gz'
$output = 'D:\datasets\amazon-movie-etl-entity-lineage\raw\meta_Movies_and_TV_2023.jsonl.gz'
$chunkDir = $output + '.pschunks'
$head = Invoke-WebRequest -Method Head -Uri $url -TimeoutSec 60
$size = [long]$head.Headers['Content-Length'][0]
$etag = [string]$head.Headers['ETag'][0]
$modified = [string]$head.Headers['Last-Modified'][0]
$chunkSize = 16MB
if (Test-Path -LiteralPath $output) { throw 'Output already exists; do not overwrite it.' }
New-Item -ItemType Directory -Path $chunkDir -Force | Out-Null
$count = [int][Math]::Ceiling($size / $chunkSize)
$indices = 0..($count - 1)
$results = $indices | ForEach-Object -Parallel {
    $index = $_
    $start = [long]$index * $using:chunkSize
    $end = [Math]::Min($using:size - 1, $start + $using:chunkSize - 1)
    $target = Join-Path $using:chunkDir ('{0:D5}.bin' -f $index)
    $temp = $target + '.part'
    $headers = @{ Range = "bytes=$start-$end"; 'If-Range' = $using:etag; 'Accept-Encoding' = 'identity' }
    $response = Invoke-WebRequest -Uri $using:url -Headers $headers -OutFile $temp -PassThru -TimeoutSec 900
    $expectedRange = "bytes $start-$end/$using:size"
    if ([int]$response.StatusCode -ne 206 -or [string]$response.Headers['Content-Range'][0] -ne $expectedRange -or [string]$response.Headers['ETag'][0] -ne $using:etag -or (Get-Item -LiteralPath $temp).Length -ne $end - $start + 1) {
        throw "Invalid response for range $expectedRange"
    }
    Move-Item -LiteralPath $temp -Destination $target
    [PSCustomObject]@{ Index = $index; Path = $target; Bytes = $end - $start + 1 }
} -ThrottleLimit 8
if (@($results).Count -ne $count) { throw 'Some chunks did not finish' }
$assembling = $output + '.assembling'
$destination = [System.IO.File]::Open($assembling, [System.IO.FileMode]::CreateNew)
try {
    foreach ($part in ($results | Sort-Object Index)) {
        $source = [System.IO.File]::OpenRead($part.Path)
        try { $source.CopyTo($destination) } finally { $source.Dispose() }
    }
} finally { $destination.Dispose() }
if ((Get-Item -LiteralPath $assembling).Length -ne $size) { throw 'Assembled file size differs from source' }
$hash = (Get-FileHash -LiteralPath $assembling -Algorithm SHA256).Hash.ToLowerInvariant()
Move-Item -LiteralPath $assembling -Destination $output
$manifest = [ordered]@{ url = $url; bytes = $size; etag = $etag; last_modified = $modified; chunk_size = $chunkSize; sha256 = $hash; acquired_at = [DateTimeOffset]::UtcNow.ToString('o'); integrity = 'HTTP size/range/ETag and SHA256 verified; gzip CRC pending ingestion' }
$manifest | ConvertTo-Json | Set-Content -LiteralPath ($output + '.manifest.json') -Encoding utf8
$manifest | ConvertTo-Json

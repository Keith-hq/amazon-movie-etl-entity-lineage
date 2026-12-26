param(
    [Parameter(Mandatory = $true)]
    [string[]]$DocumentPath,
    [string]$OutputDirectory = "reports/internal/docx-qa",
    [string]$PythonPath = "C:/Users/34894/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
)

$ErrorActionPreference = "Stop"
$workspace = Split-Path -Parent $PSScriptRoot
$outputRoot = [System.IO.Path]::GetFullPath((Join-Path $workspace $OutputDirectory))
$runDirectory = Join-Path $outputRoot (Get-Date -Format "yyyyMMdd-HHmmss-fff")
New-Item -ItemType Directory -Path $runDirectory -ErrorAction Stop | Out-Null
$documents = @($DocumentPath | ForEach-Object { (Resolve-Path -LiteralPath $_).Path })
$manifest = @()
$word = $null

try {
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.Options.PrintBackground = $false
    foreach ($source in $documents) {
        $document = $null
        try {
            Write-Output ("Opening " + $source)
            $document = $word.Documents.Open($source, $false, $false)
            Write-Output "Updating fields"
            $document.Fields.Update() | Out-Null
            foreach ($contents in $document.TablesOfContents) {
                $contents.Update()
            }
            foreach ($section in $document.Sections) {
                foreach ($header in $section.Headers) { $header.Range.Fields.Update() | Out-Null }
                foreach ($footer in $section.Footers) { $footer.Range.Fields.Update() | Out-Null }
            }
            $document.Repaginate()
            foreach ($contents in $document.TablesOfContents) { $contents.UpdatePageNumbers() }
            $document.Save()
            Write-Output "Saved updated Word document"
            $name = [System.IO.Path]::GetFileNameWithoutExtension($source)
            $pdf = Join-Path $runDirectory ($name + ".pdf")
            Write-Output ("Saving PDF " + $pdf)
            $document.SaveAs2($pdf, 17)
            Write-Output "PDF saved"
            $manifest += [ordered]@{
                document = $source
                document_sha256 = $null
                pdf = $pdf
                page_count = $document.ComputeStatistics(2)
                toc_count = $document.TablesOfContents.Count
                field_count = $document.Fields.Count
                word_version = $word.Version
            }
        }
        finally {
            if ($null -ne $document) {
                $document.Close(0)
                [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($document)
            }
        }
        # Word keeps an exclusive handle while the document is open. Hash the
        # final saved file only after Close has released that handle.
        $manifest[-1].document_sha256 = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant()
    }
}
finally {
    if ($null -ne $word) {
        $word.Options.PrintBackground = $true
        $word.Quit()
        [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($word)
    }
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
}

$manifestPath = Join-Path $runDirectory "word_export.json"
@{
    created_at = [DateTimeOffset]::UtcNow.ToString("o")
    renderer = "Microsoft Word COM ExportAsFixedFormat"
    documents = $manifest
} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
& $PythonPath (Join-Path $PSScriptRoot "qa_delivery_pdf.py") --manifest $manifestPath
if ($LASTEXITCODE -ne 0) { throw "PDF rendering or geometry checks failed ($LASTEXITCODE)." }
Write-Output $manifestPath

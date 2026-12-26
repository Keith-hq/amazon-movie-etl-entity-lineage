param([string]$ManifestPath = 'reports/closure_20261107/documents.json')
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$workspace = Split-Path -Parent $PSScriptRoot
$sourceManifest = Get-Content -LiteralPath (Join-Path $workspace $ManifestPath) -Raw -Encoding UTF8 | ConvertFrom-Json
$destination = Join-Path $workspace ('reports/internal/docx-qa/' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
New-Item -ItemType Directory -Path $destination | Out-Null
$word = $null
$results = @()
try {
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    # PDF export stalls on this host. Use a known local printer for layout and
    # Word's own page metafiles to preserve the editable document pagination.
    $word.ActivePrinter = 'Microsoft Print to PDF'
    foreach ($entry in $sourceManifest.outputs) {
        $document = $null
        try {
            Write-Output ('Opening ' + $entry.path)
            $document = $word.Documents.Open($entry.path, $false, $false)
            $document.Fields.Update() | Out-Null
            foreach ($toc in $document.TablesOfContents) {
                $toc.Update()
                # Word refresh regenerates direct formatting on TOC results.
                # Format the generated range to keep the last entry on page 2.
                $toc.Range.Font.Size = 9
                $toc.Range.ParagraphFormat.SpaceBefore = 0
                $toc.Range.ParagraphFormat.SpaceAfter = 0
                $toc.Range.ParagraphFormat.LineSpacingRule = 4
                $toc.Range.ParagraphFormat.LineSpacing = 11
            }
            foreach ($section in $document.Sections) {
                foreach ($header in $section.Headers) { $header.Range.Fields.Update() | Out-Null }
                foreach ($footer in $section.Footers) { $footer.Range.Fields.Update() | Out-Null }
            }
            $document.Repaginate()
            foreach ($toc in $document.TablesOfContents) { $toc.UpdatePageNumbers() }
            $document.Save()
            $document.ActiveWindow.View.Type = 3
            $pageCount = $document.ComputeStatistics(2)
            $pages = $document.ActiveWindow.Panes.Item(1).Pages
            if ($pages.Count -ne $pageCount) { throw 'Word page collections differ' }
            $folder = Join-Path $destination ('document-' + ($results.Count + 1))
            New-Item -ItemType Directory -Path $folder | Out-Null
            $images = @()
            for ($index = 1; $index -le $pageCount; $index++) {
                [byte[]]$bits = $pages.Item($index).EnhMetaFileBits
                $stream = [System.IO.MemoryStream]::new($bits, $false)
                $metafile = [System.Drawing.Imaging.Metafile]::new($stream)
                $bitmap = [System.Drawing.Bitmap]::new(1191, 1684)
                $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
                try {
                    $graphics.Clear([System.Drawing.Color]::White)
                    $graphics.DrawImage($metafile, [System.Drawing.Rectangle]::new(0, 0, 1191, 1684))
                    $image = Join-Path $folder ('page-{0:D3}.png' -f $index)
                    $bitmap.Save($image, [System.Drawing.Imaging.ImageFormat]::Png)
                    $images += $image
                } finally {
                    $graphics.Dispose(); $bitmap.Dispose(); $metafile.Dispose(); $stream.Dispose()
                }
                if (($index % 10) -eq 0 -or $index -eq $pageCount) { Write-Output ('Rendered ' + $index + '/' + $pageCount) }
            }
            $results += [ordered]@{document=$entry.path; page_count=$pageCount; toc_count=$document.TablesOfContents.Count; images=$images; visual_review='pending'}
        } finally {
            if ($null -ne $document) { $document.Close(0); [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($document) }
        }
        $results[-1].document_sha256 = (Get-FileHash -LiteralPath $entry.path -Algorithm SHA256).Hash.ToLowerInvariant()
    }
} finally {
    if ($null -ne $word) { $word.Quit(); [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($word) }
    [GC]::Collect()
}
$resultPath = Join-Path $destination 'word_pages.json'
[ordered]@{created_at=[DateTimeOffset]::UtcNow.ToString('o'); renderer='Microsoft Word native Enhanced Metafile pages'; documents=$results} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $resultPath -Encoding UTF8
Write-Output $resultPath

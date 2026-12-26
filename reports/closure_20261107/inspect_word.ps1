try {
 $qaWord=[Runtime.InteropServices.Marshal]::GetActiveObject('Word.Application')
 [ordered]@{Documents=$qaWord.Documents.Count;Name=$qaWord.ActiveDocument.Name;Path=$qaWord.ActiveDocument.FullName;Saving=$qaWord.BackgroundSavingStatus;Printing=$qaWord.BackgroundPrintingStatus} | ConvertTo-Json
} catch {Write-Output $_.Exception.Message}

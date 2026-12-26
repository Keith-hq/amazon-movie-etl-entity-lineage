try {
 $qaWord=[Runtime.InteropServices.Marshal]::GetActiveObject('Word.Application')
 [ordered]@{Words=$qaWord.ActiveDocument.Words.Count;Pages=$qaWord.ActiveDocument.ComputeStatistics(2);Ready=$qaWord.Ready;PrintBackground=$qaWord.Options.PrintBackground;SaveNormalPrompt=$qaWord.Options.SaveNormalPrompt;ViewType=$qaWord.ActiveWindow.View.Type} | ConvertTo-Json
} catch {Write-Output $_.Exception.Message}

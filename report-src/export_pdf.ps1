param([Parameter(Mandatory = $true)][string[]]$Paths)
# Export Word documents to PDF with Word itself, after updating fields.
$word = New-Object -ComObject Word.Application
$word.Visible = $false
try {
    foreach ($path in $Paths) {
        $full = (Resolve-Path $path).Path
        $doc = $word.Documents.Open($full, $false, $true)
        $doc.Fields.Update() | Out-Null
        $pdf = [System.IO.Path]::ChangeExtension($full, ".pdf")
        $doc.ExportAsFixedFormat($pdf, 17)
        $doc.Close($false)
        Write-Output "Exported $pdf"
    }
}
finally {
    $word.Quit()
}

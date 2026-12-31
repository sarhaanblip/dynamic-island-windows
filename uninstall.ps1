# Removes the island: its hooks in your AI agents' settings, its shortcuts and its folder. Settings > Apps runs this after the exe installer.
param([switch]$Quiet)
$dir = $PSScriptRoot
if (-not $Quiet) {
    Add-Type -AssemblyName System.Windows.Forms
    $answer = [System.Windows.Forms.MessageBox]::Show('Remove the Dynamic Island and disconnect it from your AI agents?', 'Dynamic Island', 'OKCancel', 'Question')
    if ($answer -ne 'OK') { exit }
}
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains("$dir\") } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& "$dir\.venv\Scripts\python.exe" "$dir\island.py" --remove
if ($LASTEXITCODE) {
    if (-not $Quiet) { [void][System.Windows.Forms.MessageBox]::Show("The island could not take its hooks out of every settings file, so nothing was deleted. Close your AI agents and try again.", 'Dynamic Island', 'OK', 'Warning') }
    exit 1
}
foreach ($place in 'Desktop', 'Programs') {
    $link = Join-Path ([Environment]::GetFolderPath($place)) 'Dynamic Island.lnk'
    # not the icon of a copy that lives in another folder
    if ((Test-Path -LiteralPath $link) -and (New-Object -ComObject WScript.Shell).CreateShortcut($link).WorkingDirectory -eq $dir) { Remove-Item -LiteralPath $link }
}
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\DynamicIsland' -ErrorAction SilentlyContinue
if ($dir -eq "$env:USERPROFILE\DynamicIsland") {  # only the folder that the installer made, never a copy of the code you put somewhere yourself
    Set-Location $env:TEMP
    Start-Sleep 1  # Windows lets go of a stopped program's files a moment later
    Remove-Item -LiteralPath $dir -Recurse -Force
}

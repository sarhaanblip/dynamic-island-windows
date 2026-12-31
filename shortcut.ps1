# Puts "Dynamic Island" on the desktop and in the Start menu. install.ps1 runs this; run it again if you lost the icon.
# island.py runs it with the word Startup, to start with Windows.
$dir = $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell
foreach ($place in $(if ($args) { $args } else { 'Desktop', 'Programs' })) {  # asks Windows, because OneDrive moves the desktop
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($place)) 'Dynamic Island.lnk'))
    $link.TargetPath = "$dir\.venv\Scripts\pythonw.exe"
    $link.Arguments = "`"$dir\island.py`""
    $link.WorkingDirectory = $dir
    $link.IconLocation = "$dir\island.ico"
    $link.Description = 'Start the Dynamic Island'
    $link.Save()
}

# Install or update:    irm https://raw.githubusercontent.com/sarhaanblip/dynamic-island-windows/main/install.ps1 | iex
# From a downloaded copy: powershell -ExecutionPolicy Bypass -File install.ps1
& {
    $repo = 'sarhaanblip/dynamic-island-windows'
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads many times slower

    function Find-IslandPython {
        $ErrorActionPreference = 'Continue'  # Windows has a fake python.exe that only prints an error
        foreach ($c in @(, @('py', '-3')) + @(, @('python'))) {
            if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
            $more = @($c | Select-Object -Skip 1)
            $found = & $c[0] @more -c 'import sys; print(sys.executable if sys.version_info >= (3, 11) and sys.maxsize > 2**32 else str())' 2>$null
            if ($found) { return "$found".Trim() }
        }
    }

    if ([Environment]::OSVersion.Version.Build -lt 17763) { throw 'The island needs Windows 11, or Windows 10 version 1809 or newer.' }

    $python = Find-IslandPython
    if (-not $python) {
        throw 'Python 3.11 or newer (64-bit) is needed. Install it with:  winget install Python.Python.3.12  (or from https://www.python.org/downloads/)  then open a new PowerShell window and run this again.'
    }

    # next to this script when it was downloaded with the code, else a folder of its own
    $dir = $PSScriptRoot
    $download = -not $dir -or -not (Test-Path -LiteralPath "$dir\island.py")
    if ($download) { $dir = "$env:USERPROFILE\DynamicIsland" }  # not AppData: some AI apps get a private copy of that

    # a running copy from this folder keeps its files locked, so an update has to close it
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains("$dir\island.py") } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

    if ($download) {
        Write-Host 'Downloading the island...'
        $tmp = Join-Path ([IO.Path]::GetTempPath()) "island-$([guid]::NewGuid())"
        New-Item -ItemType Directory -Path $tmp | Out-Null
        try {
            Invoke-WebRequest -UseBasicParsing "https://github.com/$repo/archive/refs/heads/main.zip" -OutFile "$tmp\main.zip"
            Expand-Archive -LiteralPath "$tmp\main.zip" -DestinationPath "$tmp\code"
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            Copy-Item -Path "$((Get-ChildItem -LiteralPath "$tmp\code" -Directory)[0].FullName)\*" -Destination $dir -Recurse -Force
        } finally {
            Remove-Item -LiteralPath $tmp -Recurse -Force
        }
    }

    Write-Host 'Installing its packages (about 80 MB the first time)...'
    $venv = "$dir\.venv\Scripts"
    & $python -m venv "$dir\.venv"
    if ($LASTEXITCODE) { throw 'Python could not create the .venv folder.' }
    & "$venv\python.exe" -m pip install --quiet --disable-pip-version-check --only-binary :all: -r "$dir\requirements.txt"
    if ($LASTEXITCODE) { throw 'The packages could not be installed. The reason is in the lines above.' }

    & "$venv\python.exe" "$dir\island.py" --autostart

    & powershell -NoProfile -ExecutionPolicy Bypass -File "$dir\shortcut.ps1"

    Start-Process "$venv\pythonw.exe" -ArgumentList "`"$dir\island.py`"" -WorkingDirectory $dir
    Write-Host 'Done. The island is at the top of your screen, starts with Windows and has an icon on your desktop.'
    Write-Host 'It connects to the AI agents on this PC by itself: it adds its hooks to their settings and keeps a backup of each file.'
    Write-Host 'To switch that off, or anything else: right-click its icon near the clock.'
}

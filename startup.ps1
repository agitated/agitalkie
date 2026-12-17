# Start the fxmic listener automatically when you log in to Windows (no console window, just the tray icon).
#
#   startup.ps1 install   add "fxmic" to your Startup folder
#   startup.ps1 remove    take it out again
#   startup.ps1 status    show whether it's installed and where it points
#
# You can also switch it off in Task Manager > Startup apps.
param([Parameter(Mandatory = $true)][ValidateSet('install', 'remove', 'status')][string]$Action)
$ErrorActionPreference = 'Stop'
$startup = [Environment]::GetFolderPath('Startup')
$link = Join-Path $startup 'fxmic.lnk'
$pythonw = Join-Path $env:USERPROFILE '.venvs\fxmic\Scripts\pythonw.exe'

switch ($Action) {
    'install' {
        if (-not (Test-Path $pythonw)) { Write-Host "Can't find $pythonw (the fxmic Python environment)."; exit 1 }
        $sh = New-Object -ComObject WScript.Shell
        $s = $sh.CreateShortcut($link)
        $s.TargetPath = $pythonw
        $s.Arguments = '-m fxmic'
        $s.WorkingDirectory = $PSScriptRoot
        $s.Description = 'fxmic: EP-2350 push-to-talk into Claude'
        $s.WindowStyle = 7  # minimized (pythonw shows no window anyway)
        $s.Save()
        Write-Host "Installed: fxmic will start at login."
        Write-Host "  shortcut: $link"
        Write-Host "  runs:     $pythonw -m fxmic   (in the fxmic project folder)"
        Write-Host "  log:      $env:USERPROFILE\.fxmic\fxmic.log"
    }
    'remove' {
        if (Test-Path $link) { Remove-Item $link; Write-Host "Removed: fxmic won't start at login any more." }
        else { Write-Host "Not installed." }
    }
    'status' {
        if (Test-Path $link) {
            $s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
            Write-Host "Installed: $link"
            Write-Host "  runs $($s.TargetPath) $($s.Arguments)"
            Write-Host "  in   $($s.WorkingDirectory)"
            Write-Host "  project folder still exists: $(Test-Path (Join-Path $s.WorkingDirectory 'fxmic\__main__.py'))"
        } else { Write-Host "Not installed." }
    }
}

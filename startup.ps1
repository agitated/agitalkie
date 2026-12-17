# Start the AGI Talkie listener automatically when you log in to Windows (no console window, just the tray icon).
#
#   startup.ps1 install   add "AGI Talkie" to your Startup folder
#   startup.ps1 remove    take it out again
#   startup.ps1 status    show whether it's installed and where it points
#
# You can also switch it off in Task Manager > Startup apps.
param([Parameter(Mandatory = $true)][ValidateSet('install', 'remove', 'status')][string]$Action)
$ErrorActionPreference = 'Stop'
$startup = [Environment]::GetFolderPath('Startup')
$link = Join-Path $startup 'agitalkie.lnk'
$pythonw = Join-Path $env:USERPROFILE '.venvs\agitalkie\Scripts\pythonw.exe'

switch ($Action) {
    'install' {
        if (-not (Test-Path $pythonw)) { Write-Host "Can't find $pythonw (the AGI Talkie Python environment)."; exit 1 }
        $sh = New-Object -ComObject WScript.Shell
        $s = $sh.CreateShortcut($link)
        $s.TargetPath = $pythonw
        $s.Arguments = '-m agitalkie'
        $s.WorkingDirectory = $PSScriptRoot
        $s.Description = 'AGI Talkie: EP-2350 push-to-talk into Claude'
        $s.WindowStyle = 7  # minimized (pythonw shows no window anyway)
        $s.Save()
        Write-Host "Installed: AGI Talkie will start at login."
        Write-Host "  shortcut: $link"
        Write-Host "  runs:     $pythonw -m agitalkie   (in the AGI Talkie project folder)"
        Write-Host "  log:      $env:USERPROFILE\.agitalkie\agitalkie.log"
    }
    'remove' {
        if (Test-Path $link) { Remove-Item $link; Write-Host "Removed: AGI Talkie won't start at login any more." }
        else { Write-Host "Not installed." }
    }
    'status' {
        if (Test-Path $link) {
            $s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
            Write-Host "Installed: $link"
            Write-Host "  runs $($s.TargetPath) $($s.Arguments)"
            Write-Host "  in   $($s.WorkingDirectory)"
            Write-Host "  project folder still exists: $(Test-Path (Join-Path $s.WorkingDirectory 'agitalkie\__main__.py'))"
        } else { Write-Host "Not installed." }
    }
}

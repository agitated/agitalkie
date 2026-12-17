# Install, remove or back up the AGI Talkie script on the EP-2350's USB disk (Windows port of fx-mic-claude's install_disk.sh).
#
#   install.ps1 backup    copy everything on the mic's disk to mic\backup\ (never overwrites an existing backup)
#   install.ps1 install   back up first, then copy main.py (boot stub), fxmic.py and the marker pack to the disk
#   install.ps1 remove    delete main.py and fxmic.py so the mic runs its stock startup again
#   install.ps1 restore   put the backed-up files back (restores your original samples/config)
#
# Mic on, USB-C data cable in, so the mic's disk shows up as a drive.
param([Parameter(Mandatory = $true)][ValidateSet('backup', 'install', 'remove', 'restore')][string]$Action)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot

$vol = Get-Volume | Where-Object { $_.FileSystemLabel -match 'FX.?MIC' -and $_.DriveLetter } | Select-Object -First 1
if (-not $vol) { Write-Host "The mic's disk isn't showing up as a drive (label like 'FX MIC DISK'). Mic on, USB-C data cable in?"; exit 1 }
$disk = "$($vol.DriveLetter):\"
Write-Host "Mic disk: $disk ($($vol.FileSystemLabel))"
$backup = Join-Path $here 'backup'

function Backup-Disk {
    if ((Test-Path $backup) -and (Get-ChildItem $backup -Force | Select-Object -First 1)) {
        Write-Host "Backup already exists in mic\backup, not overwriting."
    } else {
        New-Item -ItemType Directory -Force $backup | Out-Null
        Get-ChildItem $disk -Force | Where-Object { $_.Name -notin 'System Volume Information', '$RECYCLE.BIN' } |
            Copy-Item -Destination $backup -Recurse -Force
        Write-Host "Backed up the disk to mic\backup:"
        Get-ChildItem $backup -Force | Format-Table Name, Length -AutoSize | Out-String | Write-Host
    }
}

switch ($Action) {
    'backup' { Backup-Disk }
    'install' {
        $script = Join-Path $here 'build\fxmic.py'
        $markers = Join-Path $here 'build\markers'
        if (-not (Test-Path $script)) { Write-Host "mic\build\fxmic.py is missing. Run: mictool.py build"; exit 1 }
        if (-not (Test-Path "$markers\1.wav")) { Write-Host "Marker sounds missing. Run: mictool.py markers"; exit 1 }
        Backup-Disk
        # A config.json makes this firmware take its buggy loader (factory sounds instead of ours): remove it,
        # and the named marker files from the earlier install.
        foreach ($old in 'config.json', 'chirp.wav', 'press.wav', 'release.wav', 'cancel.wav') {
            Remove-Item (Join-Path $disk $old) -ErrorAction SilentlyContinue
        }
        Copy-Item $script (Join-Path $disk 'fxmic.py') -Force
        Copy-Item (Join-Path $here 'vendor\boot_main.py') (Join-Path $disk 'main.py') -Force
        Copy-Item "$markers\*" $disk -Force
        Write-Host "Installed:"
        Get-ChildItem $disk -Force | Where-Object { $_.Name -match '^(main\.py|fxmic\.py|[1-4]\.wav)$' } |
            Format-Table Name, Length -AutoSize | Out-String | Write-Host
        Write-Host "Now eject the drive in Explorer, unplug USB, power the mic off with the small button above the USB port, and squeeze to start."
    }
    'remove' {
        Remove-Item (Join-Path $disk 'main.py'), (Join-Path $disk 'fxmic.py') -ErrorAction SilentlyContinue
        Write-Host "Removed main.py and fxmic.py; the mic's stock startup runs at the next boot."
        Write-Host "The marker sounds are still on the disk. Run 'install.ps1 restore' to put your original files back."
    }
    'restore' {
        if (-not (Test-Path $backup)) { Write-Host "No backup in mic\backup."; exit 1 }
        foreach ($f in 'main.py', 'fxmic.py', '1.wav', '2.wav', '3.wav', '4.wav', 'chirp.wav', 'press.wav', 'release.wav', 'cancel.wav', 'config.json') {
            $p = Join-Path $disk $f
            if ((Test-Path $p) -and -not (Test-Path (Join-Path $backup $f))) { Remove-Item $p }
        }
        Copy-Item "$backup\*" $disk -Recurse -Force
        Write-Host "Restored the disk from mic\backup. Eject, unplug and power-cycle the mic."
    }
}

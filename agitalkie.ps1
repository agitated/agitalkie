# Launcher: runs AGI Talkie from this folder, whatever folder you call it from.
# Picks up API keys saved as user environment variables even if this terminal started before you saved them.
foreach ($name in 'GROQ_API_KEY', 'DEEPGRAM_API_KEY') {
    if (-not (Get-Item "env:$name" -ErrorAction SilentlyContinue)) {
        $v = [Environment]::GetEnvironmentVariable($name, 'User')
        if ($v) { Set-Item "env:$name" $v }
    }
}
Push-Location $PSScriptRoot
try { & "$env:USERPROFILE\.venvs\agitalkie\Scripts\python.exe" -m agitalkie @args }
finally { Pop-Location }

$ErrorActionPreference = "Stop"

$studioRoot = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $studioRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) {
    $pythonw = Join-Path $studioRoot "Scripts\pythonw.exe"
}
if (-not (Test-Path $pythonw)) {
    throw "pythonw.exe not found in .venv\Scripts or Scripts."
}
$launcherPy = Join-Path $studioRoot "src\ui\launcher.py"
if (-not (Test-Path $launcherPy)) {
    throw "launcher.py not found at '$launcherPy'."
}

$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "AlphaVision Studio.lnk"

$wsh = New-Object -ComObject WScript.Shell
$shortcut = $wsh.CreateShortcut($lnkPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "`"$launcherPy`""
$shortcut.WorkingDirectory = $studioRoot
$shortcut.Description = "Launch AlphaVision Studio Control Deck (console-free)"

$cfgPath = Join-Path $studioRoot "studio_config.json"
if (Test-Path $cfgPath) {
    try {
        $cfg = Get-Content -Path $cfgPath -Raw | ConvertFrom-Json
        if ($cfg -and $cfg.paths -and $cfg.paths.mateengine_dir) {
            $meExe = Join-Path $cfg.paths.mateengine_dir "MateEngineX.exe"
            if (Test-Path $meExe) {
                $shortcut.IconLocation = "$meExe,0"
            }
        }
    } catch { }
}
$shortcut.Save()
Write-Host "Created console-free Desktop shortcut: $lnkPath"

# Boann 9 acc9 GPU check on the Windows PC (Intel Arc, OpenCL). Writes only inside this folder.
# Run: powershell -ExecutionPolicy Bypass -File run_pc.ps1
$ErrorActionPreference = "Stop"
$Kit = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Kit
if (Test-Path "C:\ds\tools\mingw64\bin") { $env:PATH = "C:\ds\tools\mingw64\bin;" + $env:PATH }
function Test-Py($exe, $pre) {
    try { & $exe @pre -c "import numpy" 2>$null | Out-Null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}
$py = $null; $pre = @()
if (Test-Py "py" @("-3")) { $py = "py"; $pre = @("-3") }
elseif (Test-Py "python" @()) { $py = "python" }
else {
    $q = Get-ChildItem "C:\Program Files\QGIS*\bin\python-qgis*.bat" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($q -and (Test-Py $q.FullName @())) { $py = $q.FullName }
}
if (-not $py) { Write-Host "No Python with numpy found."; exit 1 }
if (-not (Test-Path "repo")) {
    git clone --quiet --depth 1 --single-branch --branch claude/boann9-acc-clean https://github.com/nickdbendickson/DWR_Plugins.git repo
} else {
    git -C repo pull --quiet
}
$env:DAMSAFETY_MF_CACHE = Join-Path $Kit ".cache"
& $py @pre kit.py (Join-Path $Kit "repo") opencl

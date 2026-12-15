# test_launcher_mock.ps1 - Windows-only end-to-end test of the PREPROCESS FIX in run_hec168.ps1 with a MOCK Ras.exe (a .cmd file). No HEC-RAS is started.
# It runs a COPY of the launcher from a throw-away folder under %TEMP% with -ProjectRoot / -RasExe / -PythonExe pointing at mock files; no real project folder is referenced.
# Usage: powershell -ExecutionPolicy Bypass -File test_launcher_mock.ps1 -Python <python with h5py>
param([Parameter(Mandatory)][string]$Python)
$src = Join-Path $PSScriptRoot 'run_hec168.ps1'
$base = Join-Path $env:TEMP ('rasmock_' + [guid]::NewGuid().ToString('N').Substring(0, 8)); [void](New-Item -ItemType Directory -Path $base)
$fail = 0
$mk = Join-Path $base 'mk.py'
Set-Content $mk @'
import sys, h5py, numpy as np
f = h5py.File(sys.argv[1], 'w')
f.create_group('Results/Unsteady/Output/Output Blocks')
f.create_group('Results/Summary')
f['Results/Summary'].create_dataset('Compute Messages (text)', data=np.array([b'x\r\nFinished Unsteady Flow Simulation\r\ny'], dtype='S100'))
f.close()
'@
$script:ctr = 0
function NewRoot($name) {
  # no spaces/parentheses in the path: cmd.exe would choke on them
  $script:ctr++; $r = Join-Path $base ('c' + $script:ctr); [void](New-Item -ItemType Directory -Path (Join-Path $r 'Terrain') -Force)
  Set-Content (Join-Path $r 'Terrain\Terrain.hdf') 'x'; Set-Content (Join-Path $r 'ND00199.p01') 'plan'
  $cmd = Join-Path $r 'mock_ras.cmd'
  $l1 = 'if "%QD_MOCK%"=="full" "' + $Python + '" "' + $mk + '" "' + $r + '\ND00199.p01.hdf"'
  $l2 = 'if "%QD_MOCK%"=="tmp" (echo g> "' + $r + '\ND00199.g01.hdf" & echo t> "' + $r + '\ND00199.p01.tmp.hdf" & echo x> "' + $r + '\ND00199.x01")'
  Set-Content $cmd -Value @('@echo off', $l1, $l2, 'if "%QD_MOCK%"=="fail" exit /b 3', 'exit /b 0') -Encoding ASCII
  return $r
}
function Launcher($root) {
  $out = Join-Path $base 'run_hec168.ps1'
  if (-not (Test-Path $out)) { Copy-Item $src $out; Copy-Item (Join-Path $PSScriptRoot 'ras_dialog_watchdog.ps1') $base -Force; Copy-Item (Join-Path $PSScriptRoot 'ras_run_check.ps1') $base -Force }
  return $out
}
function Case($name, $mode, $phase, $wantExit, $wantStatus, $mutate = $null, $wantLog = $null) {
  $root = NewRoot $name; $l = Launcher $root
  if ($mutate) { & $mutate $root }
  $env:QD_MOCK = $mode
  $o = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $l -ProjectRoot $root -RasExe (Join-Path $root 'mock_ras.cmd') -PythonExe $Python -Phase $phase -PreprocessTimeoutMinutes 3 2>&1 | Out-String
  $code = $LASTEXITCODE; $env:QD_MOCK = $null
  $st = ''; if (Test-Path (Join-Path $root 'STATUS.txt')) { $st = (Get-Content (Join-Path $root 'STATUS.txt') -Raw).Trim() }
  $dl = ''; if (Test-Path (Join-Path $root 'driver.log')) { $dl = (Get-Content (Join-Path $root 'driver.log') | Select-Object -Last 2) -join ' // ' }
  $ok = ($code -eq $wantExit) -and (($st -replace '^.*CST\s+', '') -match $wantStatus)
  if ($wantLog) { $full = ''; if (Test-Path (Join-Path $root 'driver.log')) { $full = Get-Content (Join-Path $root 'driver.log') -Raw }; if ($full -notmatch $wantLog) { $ok = $false; $dl += ' // MISSING IN driver.log: ' + $wantLog } }   # EXIT-CODE FIX: also assert the exit code the launcher actually read
  if (-not $ok) { $script:fail++ }
  '{0,-34} exit={1} (want {2}) status=[{3}] -> {4}' -f $name, $code, $wantExit, ($st -replace '^.*CST\s+', ''), $(if ($ok) { 'PASS' } else { 'FAIL' })
  '     driver.log tail: ' + ($dl -replace '\[[^\]]*\]\s*', '')
  if (-not $ok) { $o }
}
Case 'full run by Ras.exe -c (Preprocess)' 'full' 'Preprocess' 0 '^DONE \(Ras\.exe -c ran the full simulation'
Case 'full run by Ras.exe -c (All)' 'full' 'All' 0 '^DONE \(Ras\.exe -c ran the full simulation'
Case 'exit 0 but no output at all' 'none' 'Preprocess' 6 '^FAILED: preprocess'
Case 'Ras.exe -c exit 3, no output' 'fail' 'Preprocess' 6 '^FAILED: preprocess'
Case 'old flow: tmp.hdf + g01 + x01' 'tmp' 'Preprocess' 0 '^preprocess DONE \(unsteady not run yet\)'
Case 'stale p01.hdf from an old run' 'none' 'Preprocess' 6 '^FAILED: preprocess' { param($r) & $Python $mk (Join-Path $r 'ND00199.p01.hdf'); (Get-Item (Join-Path $r 'ND00199.p01.hdf')).LastWriteTime = (Get-Date).AddDays(-1) }
# EXIT-CODE FIX: an instantly-exiting Ras.exe must report its TRUE exit code (Windows PowerShell 5.1 used to lose it -> -1 = 'not proven').
Case 'instant exit 0: true code read' 'none' 'Preprocess' 6 '^FAILED: preprocess' $null 'Ras\.exe exit 0 in'
Case 'instant exit 3: true code read' 'fail' 'Preprocess' 6 '^FAILED: preprocess' $null 'Ras\.exe exit 3 in[\s\S]*exit code 3'
Remove-Item $base -Recurse -Force
'failures: ' + $fail
exit $fail

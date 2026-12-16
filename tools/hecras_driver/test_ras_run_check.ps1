# test_ras_run_check.ps1 - tests Test-RasRunComplete (ras_run_check.ps1) with MOCK files in a temp folder; optional read-only check of a real p01.hdf.
# Usage: pwsh|powershell -File test_ras_run_check.ps1 [-Python <python with h5py>] [-RealHdf <path to a finished p01.hdf>]
# Writes only inside its own temp folder (removed at the end). With -RealHdf the real file is opened read-only (h5py mode 'r', or a shared read stream).
param([string]$Python = '', [string]$RealHdf = '')
. (Join-Path $PSScriptRoot 'ras_run_check.ps1')
$td = Join-Path ([System.IO.Path]::GetTempPath()) ('rascheck_test_' + [guid]::NewGuid().ToString('N').Substring(0, 8)); [void](New-Item -ItemType Directory -Path $td)
$fail = 0; $n = 0
function Check($name, $res, $wantDone, $wantMethod = $null) {
  $script:n++
  $ok = ($res.Done -eq $wantDone) -and ((-not $wantMethod) -or ($res.Method -like $wantMethod))
  if (-not $ok) { $script:fail++ }
  '{0,-52} done={1} method=[{2}] reason=[{3}] -> {4}' -f $name, $res.Done, $res.Method, $res.Reason, $(if ($ok) { 'PASS' } else { 'FAIL' })
}
$M = 'Finished Unsteady Flow Simulation'
$since = (Get-Date).AddMinutes(-10)
$old = (Get-Date).AddDays(-2)
function MockBytes($path, $text, [datetime]$when) {   # fake 'HDF': magic + names + text (byte-search fallback only)
  $b = [byte[]](0x89, 0x48, 0x44, 0x46, 0x0d, 0x0a, 0x1a, 0x0a) + [System.Text.Encoding]::ASCII.GetBytes($text)
  [System.IO.File]::WriteAllBytes($path, $b); (Get-Item $path).LastWriteTime = $when
}
# ---- paths that never need an HDF reader
Check 'nonzero exit code' (Test-RasRunComplete -Hdf (Join-Path $td 'x.hdf') -ExitCode 1 -Since $since) $false
Check 'p01.hdf missing' (Test-RasRunComplete -Hdf (Join-Path $td 'missing.hdf') -Since $since) $false
$e = Join-Path $td 'empty.hdf'; [System.IO.File]::WriteAllBytes($e, [byte[]]@()); Check 'p01.hdf empty' (Test-RasRunComplete -Hdf $e -Since $since) $false
$stale = Join-Path $td 'stale.hdf'; MockBytes $stale ('Output Blocks ' + $M) $old; Check 'stale p01.hdf (older than the Ras.exe call)' (Test-RasRunComplete -Hdf $stale -Since $since) $false
# ---- byte-search fallback (no Python given)
$f1 = Join-Path $td 'f1.hdf'; MockBytes $f1 ('xx Output Blocks yy ' + $M + ' zz') (Get-Date); Check 'fallback: marker + Output Blocks' (Test-RasRunComplete -Hdf $f1 -Since $since) $true 'byte search*'
$f2 = Join-Path $td 'f2.hdf'; MockBytes $f2 ('Output Blocks only, run was cut off') (Get-Date); Check 'fallback: neither marker nor Solution attr' (Test-RasRunComplete -Hdf $f2 -Since $since) $false
$f2b = Join-Path $td 'f2b.hdf'; MockBytes $f2b 'Output Blocks ... Solution=Unsteady Finished Successfully'  (Get-Date); Check 'fallback: Solution attribute (compressed msgs) + Output Blocks' (Test-RasRunComplete -Hdf $f2b -Since $since) $true 'byte search*'
$f3 = Join-Path $td 'f3.hdf'; MockBytes $f3 ($M + ' but no output group') (Get-Date); Check 'fallback: marker but no Output Blocks' (Test-RasRunComplete -Hdf $f3 -Since $since) $false
# marker split across the 16 MB block boundary
$big = Join-Path $td 'big.hdf'; $pad = 'A' * (16MB - 8 - 7)   # 8 magic bytes + pad + 'Output Blocks' straddles; then marker straddles the next boundary
MockBytes $big ('Output Blocks' + ('B' * (16MB - 13 - 9)) + $M) (Get-Date); Check 'fallback: marker across a 16 MB block boundary' (Test-RasRunComplete -Hdf $big -Since $since) $true 'byte search*'
Remove-Item $big -Force
# ---- text file
$f4 = Join-Path $td 'f4.hdf'; MockBytes $f4 'Output Blocks' (Get-Date)
$t1 = Join-Path $td 'ND00199.comp_msgs.txt'; Set-Content $t1 ('...' + "`n" + $M); (Get-Item $t1).LastWriteTime = Get-Date
Check 'text file has marker (HDF msg missing)' (Test-RasRunComplete -Hdf $f4 -Since $since -MsgGlob @((Join-Path $td '*comp*msgs*.txt'))) $true 'text file*'
Set-Content $t1 'Computation aborted'; (Get-Item $t1).LastWriteTime = Get-Date
Check 'text file present without marker' (Test-RasRunComplete -Hdf $f1 -Since $since -MsgGlob @((Join-Path $td '*comp*msgs*.txt'))) $false
(Get-Item $t1).LastWriteTime = $old
Check 'stale text file ignored -> HDF used' (Test-RasRunComplete -Hdf $f1 -Since $since -MsgGlob @((Join-Path $td '*comp*msgs*.txt'))) $true 'byte search*'
# ---- h5py
if ($Python) {
  $mk = Join-Path $td 'mk.py'
  Set-Content $mk @'
import sys, h5py, numpy as np
path, group, msg = sys.argv[1], sys.argv[2] == '1', sys.argv[3]
f = h5py.File(path, 'w')
if group: f.create_group('Results/Unsteady/Output/Output Blocks')
f.create_group('Results/Summary')
if msg != '-': f['Results/Summary'].create_dataset('Compute Messages (text)', data=np.array([msg.encode()], dtype='S400'))
f.close()
'@
  function Mk($name, $group, $msg) { $p = Join-Path $td $name; & $Python $mk $p $group $msg; (Get-Item $p).LastWriteTime = Get-Date; return $p }
  $h1 = Mk 'h1.hdf' 1 ("a" + [char]13 + [char]10 + $M + [char]13 + [char]10 + "b"); Check 'h5py: group + marker' (Test-RasRunComplete -Hdf $h1 -Since $since -Python $Python) $true 'h5py'
  $h2 = Mk 'h2.hdf' 1 'no marker here'; Check 'h5py: group, message without marker' (Test-RasRunComplete -Hdf $h2 -Since $since -Python $Python) $false
  $h3 = Mk 'h3.hdf' 0 $M; Check 'h5py: marker but no Results/Unsteady' (Test-RasRunComplete -Hdf $h3 -Since $since -Python $Python) $false
  $h4 = Mk 'h4.hdf' 1 '-'; Check 'h5py: group, no compute-message dataset' (Test-RasRunComplete -Hdf $h4 -Since $since -Python $Python) $false
  Set-Content $t1 $M; (Get-Item $t1).LastWriteTime = Get-Date
  Check 'h5py: fresh text file marker + group' (Test-RasRunComplete -Hdf $h4 -Since $since -Python $Python -MsgGlob @((Join-Path $td '*comp*msgs*.txt'))) $true 'text file + h5py*'
  Check 'h5py: nonzero exit overrides everything' (Test-RasRunComplete -Hdf $h1 -ExitCode 2 -Since $since -Python $Python) $false
  Check 'h5py missing python path -> byte fallback' (Test-RasRunComplete -Hdf $f1 -Since $since -Python (Join-Path $td 'nope.exe')) $true 'byte search*'
} else { 'h5py cases skipped (no -Python)' }
# ---- real file, read only
if ($RealHdf) {
  $w0 = (Get-Item $RealHdf).LastWriteTime; $l0 = (Get-Item $RealHdf).Length
  Check 'REAL p01.hdf (default method)' (Test-RasRunComplete -Hdf $RealHdf -Python $Python) $true
  Check 'REAL p01.hdf (byte-search fallback, no python)' (Test-RasRunComplete -Hdf $RealHdf) $true 'byte search*'
  Check 'REAL p01.hdf but Since = after it was written' (Test-RasRunComplete -Hdf $RealHdf -Since ((Get-Date).AddMinutes(1)) -Python $Python) $false
  $u = ((Get-Item $RealHdf).LastWriteTime -eq $w0) -and ((Get-Item $RealHdf).Length -eq $l0); 'real file unchanged (mtime, length): ' + $u; if (-not $u) { $fail++ }
}
Remove-Item $td -Recurse -Force
'cases: ' + $n + '  failures: ' + $fail
exit $fail

# run_hec168.ps1 - guarded launcher for a HEC-RAS 7.0.2 2D unsteady run on Windows (developed for the Absaraka ND00199 168 h run).
# Phases:  Terrain    : RasProcess CreateTerrain (layers = -TerrainLayer, files in <ProjectRoot>\Terrain\src; default is the Absaraka set)
#          Preprocess : Ras.exe -c <Project>.prj <Project>.p01  (HEC-RAS 7.0.2: this runs the WHOLE simulation, see PREPROCESS FIX)
#          Run        : RasUnsteady.exe <Project>.p01.tmp.hdf x01 (headless; only used when Ras.exe -c did not already finish the run)
# Usage:   powershell -ExecutionPolicy Bypass -File run_hec168.ps1 -ProjectRoot <run folder> [-PythonExe <python with h5py>] [-Phase All|Terrain|Preprocess|Run] [-DryRun]
#          Other parameters: -Project (default ND00199), -RasHome, -VcRuntime, -RasExe (tests), -NoHeadlessCheck, -PreprocessTimeoutMinutes, -RunTimeoutHours, -NoProgressMinutes, -Screenshot.
# Refuses to start while another flood model (Boann ndbreach_cli, LISFLOOD, ANUGA, any HEC-RAS compute process) is running, or if free disk < 28 GB (18 GB floor + ~10 GB results).
# Writes only inside -ProjectRoot. Never touches the HEC-RAS GUI session (Ras.exe without -c).
# PRE-FLIGHT (done by a human, never by this script): the HEC-RAS "Terms and Conditions for Use (TCU)" dialog is cleared once by opening
#   HEC-RAS 7.0.2 interactively (Ras.exe, normal GUI) and accepting it by hand. If it is not cleared, Ras.exe -c opens the dialog and waits;
#   this script detects it (ras_dialog_watchdog.ps1), logs it to guard_logs\, terminates ONLY the process tree it started, and exits 7.
#   It never clicks, accepts or sends keys to any dialog.
# Guard exit codes: 7 blocked by a dialog, 8 timeout, 9 no progress, 10 watchdog/check file missing (2..6: 2 HEC-RAS missing, 3 busy, 4 terrain, 5 disk, 6 preprocess failed).
# PREPROCESS FIX: HEC-RAS 7.0.2 'Ras.exe -c' runs the WHOLE simulation and renames p01.tmp.hdf to p01.hdf, so an old 'p01.tmp.hdf must exist' test wrote a false
#   'FAILED: preprocess'. If Ras.exe -c exits 0 and p01.hdf is fresh, has Results/Unsteady and the message 'Finished Unsteady Flow Simulation'
#   (ras_run_check.ps1), the run is marked DONE and the separate RasUnsteady step is skipped. Otherwise the old behaviour is unchanged.
# KEEP-AWAKE FIX: SetThreadExecutionState needs [uint32] flags; the negative Int32 0x80000001 throws in Windows PowerShell 5.1.
# Needs ras_dialog_watchdog.ps1 and ras_run_check.ps1 in the same folder as this script.
param([Parameter(Mandatory=$true)][string]$ProjectRoot,   # run folder holding <Project>.prj, <Project>.p01 and Terrain\ ; example: D:\runs\MyDam_168h
      [string]$Project = 'ND00199',                          # HEC-RAS project base name (<Project>.prj, <Project>.p01)
      [string]$RasHome = 'C:\Program Files (x86)\HEC\HEC-RAS\7.0.2',
      [string]$PythonExe = '',                              # python with h5py (verifies p01.hdf); empty = fall back to the byte search
      [string]$VcRuntime = '',                              # optional folder with the VC2010 runtime DLLs, prepended to PATH for RasUnsteady
      [string]$RasExe = '',                                 # override Ras.exe (tests only)
      [string[]]$TerrainLayer = @('absaraka_lidar1m_2266_ft.tif', 'absaraka_ext1m_2266_ft.tif', 'absaraka_ext168_1m_2266_ft.tif'),   # Terrain phase: files in <ProjectRoot>\Terrain\src\
      [ValidateSet('All','Terrain','Preprocess','Run')][string]$Phase = 'All', [switch]$DryRun,
      [switch]$NoHeadlessCheck, [double]$PreprocessTimeoutMinutes = 180, [double]$RunTimeoutHours = 0, [double]$NoProgressMinutes = 0, [switch]$Screenshot)
$ErrorActionPreference = 'Continue'
$root = $ProjectRoot.TrimEnd('\'); Set-Location $root
if ($VcRuntime -and (Test-Path $VcRuntime)) { $env:PATH = "$VcRuntime;$env:PATH" }
$env:GDAL_PAM_ENABLED = 'NO'
$hec = $RasHome; $ras = $(if ($RasExe) { $RasExe } else { Join-Path $hec 'Ras.exe' }); $rp = Join-Path $hec 'RasProcess.exe'; $unsteady = Join-Path $hec 'x64\RasUnsteady.exe'
$py = $PythonExe
$q = [char]34
$log0 = Join-Path $root 'driver.log'
# The PC clock is UTC-8; CST (UTC-6) = PC clock + 2 h. Both are logged.
function Stamp { $n = Get-Date; '{0:yyyy-MM-dd hh:mm:ss tt} PC | {1:hh:mm:ss tt} CST' -f $n, $n.AddHours(2) }
function Say($m) { $l = '[{0}] {1}' -f (Stamp), $m; Add-Content -Path $log0 -Value $l; Write-Host $l }
function Status($m) { Set-Content -Path (Join-Path $root 'STATUS.txt') -Value ('{0}  {1}' -f (Stamp), $m) }
# GUARD: load the watchdog, define the failure handler
$guardLib = Join-Path $PSScriptRoot 'ras_dialog_watchdog.ps1'
if (-not (Test-Path $guardLib)) { Say ('GUARD: missing ' + $guardLib); exit 10 }
. $guardLib
$checkLib = Join-Path $PSScriptRoot 'ras_run_check.ps1'   # PREPROCESS FIX
if (-not (Test-Path $checkLib)) { Say ('GUARD: missing ' + $checkLib); exit 10 }   # PREPROCESS FIX
. $checkLib   # PREPROCESS FIX
$guardDir = Join-Path $root 'guard_logs'
$guardCommon = @{ LogDir = $guardDir; Headless = (-not $NoHeadlessCheck); Screenshot = $Screenshot }
function GuardFail($res, $what) {
  $d = ''
  if ($res.Dialog) { $d = ' pid=' + $res.Dialog.pid + ' exe=' + $res.Dialog.exe + ' class=' + $res.Dialog.class + ' title=[' + $res.Dialog.title + '] text=[' + ($res.Dialog.texts -join ' | ') + ']' }
  Say ('GUARD: ' + $what + ' stopped: ' + $res.Reason + $d + ' -> process tree terminated (nothing was clicked). See guard_logs\ras_guard.log')
  Status ('FAILED: ' + $what + ': ' + $res.Reason + $d)
  Done $res.Code
}
function Busy {
  $b = @()
  $b += Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^(RasUnsteady|RasGeomPreprocess|RasProcess)$' } | ForEach-Object { $_.ProcessName + ' ' + $_.Id }
  $b += Get-CimInstance Win32_Process -Filter "Name='Ras.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match ' -c ' } | ForEach-Object { 'Ras.exe -c ' + $_.ProcessId }
  $b += Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^(python|pythonw|lisflood\w*)\.exe$' -and $_.CommandLine -match 'ndbreach|lisflood|anuga_run|boann_run' } | ForEach-Object { $_.Name + ' ' + $_.ProcessId + ' (flood model)' }
  return $b
}
$busy = Busy
if ($busy) { Say ('BLOCKED: another model is running: ' + ($busy -join ', ')); Status 'blocked: model busy'; if (-not $DryRun) { exit 3 } }
$freeGB = [math]::Round((Get-PSDrive C).Free / 1GB, 1)
if ($freeGB -lt 28) { Say ('BLOCKED: only ' + $freeGB + ' GB free on C: (need 18 GB floor + ~10 GB for results)'); Status 'blocked: disk'; if (-not $DryRun) { exit 5 } }
if (-not (Test-Path $ras)) { Say 'HEC-RAS 7.0.2 not installed'; Status 'blocked: no HEC-RAS 7.0.2'; exit 2 }
Say ('start phase=' + $Phase + ' dryrun=' + $DryRun + ' free=' + $freeGB + ' GB')
Say 'PRE-FLIGHT: the HEC-RAS TCU dialog must already have been accepted by hand once in the interactive HEC-RAS GUI. This script will not accept it; if it appears the run fails with exit 7.'   # GUARD
if ($DryRun) { Say 'dry run: checks done, nothing executed'; exit 0 }
$lock = Join-Path $root 'RUN.lock'
if ((Test-Path $lock) -and ((Get-Content $lock -Raw) -match 'status=RUNNING')) { Say 'BLOCKED: RUN.lock says RUNNING'; exit 3 }
Add-Content $lock @(('owner=run_hec168_' + $Project), ('pid=' + $PID), ('started=' + (Stamp)), 'status=RUNNING')
Add-Type -Namespace W -Name P -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);' -ErrorAction SilentlyContinue
[void][W.P]::SetThreadExecutionState([uint32]2147483649)   # keep the PC awake while it runs  # GUARD: was 0x80000001, which Windows PowerShell 5.1 reads as a negative Int32 and refuses for a UInt32 parameter (keep-awake never worked)
function Done($code) { Add-Content $lock @(('finished=' + (Stamp)), 'status=RELEASED'); [void][W.P]::SetThreadExecutionState([uint32]2147483648); exit $code }
$doT = $Phase -in 'All','Terrain'; $doP = $Phase -in 'All','Preprocess'; $doR = $Phase -in 'All','Run'
# ---------------- Terrain
$th = Join-Path $root 'Terrain\Terrain.hdf'
if ($doT -and -not (Test-Path $th)) {
  Status 'building HEC terrain'
  $layers = @($TerrainLayer | ForEach-Object { $q + $root + '\Terrain\src\' + $_ + $q })
  $a1 = @('CreateTerrain', 'units=Feet', 'stitch=true', ('prj=' + $q + $root + '\GIS\Projection.prj' + $q), ('out=' + $q + $th + $q)) + $layers
  Say ('RasProcess ' + ($a1 -join ' '))
  $p = Start-Process -FilePath $rp -ArgumentList $a1 -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardOutput ($root + '\terrain_stdout.txt') -RedirectStandardError ($root + '\terrain_stderr.txt')
  $null = $p.Handle   # EXIT-CODE FIX: cache the process handle immediately; in Windows PowerShell 5.1 a process that exits instantly otherwise loses its ExitCode (reads $null/-1)
  $gr = Watch-RasProcess -Process $p -Label 'terrain' @guardCommon; if ($gr.Code -ne 0) { GuardFail $gr 'CreateTerrain' }   # GUARD (replaces -Wait)
  Say ('CreateTerrain exit ' + $p.ExitCode + '; Terrain.hdf ' + (Test-Path $th))
  if (-not (Test-Path $th)) { Status 'FAILED: terrain'; Done 4 }
}
# ---------------- Geometry preprocessing (mesh faces, hydraulic property tables)
function RunRasC($tag) {
  $s = Get-Date
  $p = Start-Process -FilePath $ras -ArgumentList @('-c', ($q + $root + ('\' + $Project + '.prj') + $q), ($q + $root + ('\' + $Project + '.p01') + $q)) -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardOutput ($root + '\ras_' + $tag + '_stdout.txt') -RedirectStandardError ($root + '\ras_' + $tag + '_stderr.txt')
  $null = $p.Handle   # EXIT-CODE FIX: cache the process handle immediately; in Windows PowerShell 5.1 a process that exits instantly otherwise loses its ExitCode (reads $null/-1)
  # GUARD: replaces -Wait AND the original 30 s straggler loop; WaitForTree + ExtraNameRegex wait for the same RasUnsteady/RasGeomPreprocess/RasProcess helpers (only ones started after this call).
  $gr = Watch-RasProcess -Process $p -Label ('ras-c-' + $tag) -WaitForTree -ExtraNameRegex '^(RasUnsteady|RasGeomPreprocess|RasProcess)$' -TimeoutMinutes $PreprocessTimeoutMinutes -PollSeconds 5 @guardCommon
  if ($gr.Code -ne 0) { GuardFail $gr 'Ras.exe -c' }
  [void]$p.WaitForExit(); $ec = $p.ExitCode; if ($null -eq $ec -or ([string]$ec) -eq '') { $ec = $gr.ProcessExitCode }   # EXIT-CODE FIX: WaitForExit() makes ExitCode final; fall back to the watcher's copy
  return @{ code = $ec; min = ((Get-Date) - $s).TotalMinutes; start = $s }   # PREPROCESS FIX: start time added
}
if ($doP) {
  if (-not (Test-Path $th)) { Say 'Terrain.hdf missing - run -Phase Terrain first'; Status 'blocked: no terrain'; Done 4 }
  Status 'preprocessing geometry (Ras.exe -c)'
  if (-not (Test-Path ($root + ('\' + $Project + '.p01.final')))) { Copy-Item ($root + ('\' + $Project + '.p01')) ($root + ('\' + $Project + '.p01.final')) }
  $r = RunRasC 'preprocess'
  $g = $root + ('\' + $Project + '.g01.hdf'); $n = -1
  if ((Test-Path $g) -and ($py -and (Test-Path $py))) { $n = & $py -c ("import h5py; f=h5py.File(r'" + $g + "','r'); print(f['Geometry/2D Flow Areas/Downstream/Cells Center Coordinate'].shape[0])") 2>$null }
  $ranByC = $false   # PREPROCESS FIX
  $chk = Test-RasRunComplete -Hdf ($root + ('\' + $Project + '.p01.hdf')) -ExitCode $(if ($null -eq $r.code -or ([string]$r.code) -eq '') { -1 } else { [int]$r.code }) -Since $r.start -MsgGlob @(($root + '\*comp*msgs*.txt'), ($root + '\*.computeMsgs.txt')) -Python $py   # PREPROCESS FIX (an unreadable exit code, possible in Windows PowerShell 5.1 for a process that exits instantly, counts as -1 = not proven)
  Say ('preprocess: Ras.exe exit ' + $r.code + ' in ' + [math]::Round($r.min, 1) + ' min; g01.hdf=' + (Test-Path $g) + '; mesh cells in HDF=' + $n + '; p01.tmp.hdf=' + (Test-Path ($root + ('\' + $Project + '.p01.tmp.hdf'))) + '; x01=' + (Test-Path ($root + ('\' + $Project + '.x01'))))
  if ($chk.Done) {   # PREPROCESS FIX: Ras.exe -c already ran the whole simulation (HEC-RAS 7.0.2)
    $ranByC = $true
    $mb = [math]::Round((Get-Item ($root + ('\' + $Project + '.p01.hdf'))).Length / 1MB, 1)
    Say ('preprocess: Ras.exe -c already completed the full simulation (' + $chk.Method + '); p01.hdf=' + $mb + ' MB has Results/Unsteady and "Finished Unsteady Flow Simulation" -> DONE, RasUnsteady step skipped')
    Status 'DONE (Ras.exe -c ran the full simulation; p01.hdf verified)'
  } else {
    Say ('preprocess: full-run check not satisfied: ' + $chk.Reason)   # PREPROCESS FIX
    if (-not ((Test-Path $g) -and (Test-Path ($root + ('\' + $Project + '.p01.tmp.hdf'))) -and (Test-Path ($root + ('\' + $Project + '.x01'))))) { Status 'FAILED: preprocess'; Done 6 }
    Status 'preprocess DONE (unsteady not run yet)'
  }
}
if ($ranByC) { $doR = $false }   # PREPROCESS FIX: nothing left to run
# ---------------- Unsteady run, headless (the working method of the 79 h run)
if ($doR) {
  $tmpHdf = $root + ('\' + $Project + '.p01.tmp.hdf'); $outHdf = $root + ('\' + $Project + '.p01.hdf')
  if (-not ((Test-Path $tmpHdf) -and (Test-Path ($root + ('\' + $Project + '.x01'))) -and (Test-Path ($root + ('\' + $Project + '.g01.hdf'))))) { Say 'not preprocessed - run -Phase Preprocess first'; Status 'blocked: not preprocessed'; Done 6 }
  Status 'running 168 h unsteady (headless RasUnsteady.exe)'; Say 'headless RasUnsteady.exe start (168 h)'
  $s = Get-Date
  $p = Start-Process -FilePath $unsteady -ArgumentList @(($Project + '.p01.tmp.hdf'), 'x01') -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardOutput ($root + '\unsteady_stdout.txt') -RedirectStandardError ($root + '\unsteady_stderr.txt')
  $null = $p.Handle   # EXIT-CODE FIX: cache the process handle immediately; in Windows PowerShell 5.1 a process that exits instantly otherwise loses its ExitCode (reads $null/-1)
  # GUARD (replaces -Wait). Timeout and no-progress checks are opt-in (0 = off): -RunTimeoutHours, -NoProgressMinutes.
  $gr = Watch-RasProcess -Process $p -Label 'unsteady' -TimeoutMinutes ($RunTimeoutHours * 60) -NoProgressMinutes $NoProgressMinutes -ProgressPath @(($root + ('\' + $Project + '.p01.tmp.hdf')), ($root + '\*.bco*')) @guardCommon
  if ($gr.Code -ne 0) { GuardFail $gr 'RasUnsteady.exe' }
  Say ('RasUnsteady.exe exit ' + $p.ExitCode + ' in ' + [math]::Round(((Get-Date) - $s).TotalMinutes, 1) + ' min')
  if ($p.ExitCode -eq 0 -and (Test-Path $tmpHdf)) { Copy-Item $tmpHdf $outHdf -Force }
  $has = $false
  if ((Test-Path $outHdf) -and ($py -and (Test-Path $py))) { $chk = & $py -c ("import h5py; f=h5py.File(r'" + $outHdf + "','r'); print('YES' if 'Results/Unsteady/Output/Output Blocks' in f else 'NO')") 2>$null; if ($chk -eq 'YES') { $has = $true } }
  $mb = 0; if (Test-Path $outHdf) { $mb = [math]::Round((Get-Item $outHdf).Length / 1MB, 1) }
  Say ('final check: p01.hdf=' + $mb + ' MB; hasUnsteady=' + $has)
  if ($has) { Status 'DONE' } else { Status ('FAILED: RasUnsteady exit ' + $p.ExitCode) }
}
Done 0

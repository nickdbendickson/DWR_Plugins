# HEC-RAS 7.0.2 run driver (Windows PowerShell 5.1)

Guarded launcher for a long HEC-RAS 2D unsteady run, plus the two fixes found on the Absaraka ND00199 168 h run (Dec 2026).
Review only - not merged, not run end to end against a real `Ras.exe -c` yet.

| File | Purpose |
|---|---|
| `run_hec168.ps1` | Launcher (phases Terrain / Preprocess / Run). Parameters: `-ProjectRoot` (required), `-Project`, `-RasHome`, `-PythonExe`, `-VcRuntime`, `-TerrainLayer`, guard switches. |
| `ras_run_check.ps1` | `Test-RasRunComplete`: read-only "did Ras.exe -c already finish the whole run?" check. |
| `ras_dialog_watchdog.ps1` | Detects a blocking dialog (e.g. the HEC-RAS TCU dialog), logs it, stops only the process tree the script started. Never clicks or sends keys. |
| `test_*.ps1` | Tests (below). |

Keep the three non-test scripts in one folder. Files are ASCII with LF line endings like the other .ps1 in this repo; Windows PowerShell 5.1 reads them fine.

## Usage
```
powershell -ExecutionPolicy Bypass -File run_hec168.ps1 -ProjectRoot D:\runs\MyDam -PythonExe C:\path\to\python.exe -DryRun
powershell -ExecutionPolicy Bypass -File run_hec168.ps1 -ProjectRoot D:\runs\MyDam -PythonExe C:\path\to\python.exe -Phase Preprocess -NoHeadlessCheck
```
Clear the HEC-RAS "Terms and Conditions for Use" dialog once by hand (open Ras.exe normally and accept it); the scripts never do that.
Exit codes: 2 HEC-RAS missing, 3 another model busy, 4 terrain, 5 disk, 6 preprocess failed, 7 blocked by a dialog, 8 timeout, 9 no progress, 10 helper script missing.
Logs: `<ProjectRoot>\driver.log`, `STATUS.txt`, `guard_logs\`.

## Fix 1 - false "FAILED: preprocess"
HEC-RAS 7.0.2 `Ras.exe -c` runs preprocessing AND the full unsteady solve, then renames `<Project>.p01.tmp.hdf` to `<Project>.p01.hdf`. The old driver required the tmp file, so a good 821.9 min run was reported as failed.
Now, after `Ras.exe -c`, the run counts as done only if ALL hold: exit code 0; `p01.hdf` is non-empty and newer than the call's start (an old result is never accepted); it has `Results/Unsteady`; and "Finished Unsteady Flow Simulation" appears in a fresh compute-messages text file or in `Results/Summary/Compute Messages (text)` (read with h5py). Then the separate RasUnsteady step is skipped. Otherwise the old behaviour is unchanged.
Fallback without h5py (python missing or no h5py): byte search of the HDF. The message dataset is gzip-compressed, so it accepts the uncompressed attribute `Solution = Unsteady Finished Successfully` plus the name "Output Blocks" instead. Weaker (cannot see the group tree); logged as "byte search (no h5py)".

## Fix 2 - keep-awake
`SetThreadExecutionState(0x80000001)` throws in Windows PowerShell 5.1 (negative Int32 for a UInt32 parameter), so keep-awake never worked. Now `[uint32]2147483649` / `[uint32]2147483648`.

## Tests
- `test_ras_run_check.ps1 -Python <python with h5py> [-RealHdf <p01.hdf>]` - mock files; optional read-only check of a real result.
- `test_launcher_mock.ps1 -Python <python with h5py>` - Windows only; runs a copy of the launcher against a mock .cmd instead of Ras.exe; no HEC-RAS started.
- `test_ras_dialog_watchdog.ps1` - Windows only; fake dialog processes, proves "detected, not clicked".

Results before the move into this repo: box (pwsh 7.4.6) test_ras_run_check 18/18 (one case was added later; re-run on this branch: 19/19); laptop (Windows PowerShell 5.1) test_ras_run_check incl. the real 168 h p01.hdf read-only 22/22; mocked launcher 6/6; watchdog 7/7.
Not tested: a real `Ras.exe -c` through the launcher; whether Ras.exe -c / RasUnsteady ever show a window of their own (if the headless rule flags one, use `-NoHeadlessCheck` - recommended for the first real run). After the ProjectRoot/Project/PythonExe parameterisation in this PR the launcher and test_launcher_mock were only parse-checked (pwsh 7.4.6), not re-run on Windows.

# test_ras_dialog_watchdog.ps1 - SAFE self-test of the watchdog with FAKE processes. Run it by hand on Windows (powershell -ExecutionPolicy Bypass -File .\test_ras_dialog_watchdog.ps1).
# It starts only its own throw-away powershell.exe children (a fake "TCU" MessageBox, a sleeper, a quick exit, a plain Form), never HEC-RAS, and kills only those.
# It needs an interactive desktop session. Do NOT run it while a real HEC-RAS run is live if you want zero doubt: it never touches Ras*.exe, but it does enumerate windows.
. (Join-Path $PSScriptRoot 'ras_dialog_watchdog.ps1')
try { (Get-Process -Id $PID).PriorityClass = 'BelowNormal' } catch { }   # children inherit the low priority
$ld = Join-Path $env:TEMP ('rasguard_test_' + (Get-Date -Format 'yyyyMMdd_HHmmss')); [void](New-Item -ItemType Directory -Path $ld -Force)
$clicked = Join-Path $ld 'tcu_dialog_returned.txt'   # written by the fake dialog process ONLY if its MessageBox returns, i.e. if a button was pressed
$ps = (Get-Command powershell.exe).Source
function Fake($cmd) { Start-Process -FilePath $ps -ArgumentList @('-NoProfile', '-Command', $cmd) -PassThru }
$fail = 0
function Check($name, $res, $want) { $ok = ($res.Code -eq $want); if (-not $ok) { $script:fail++ }; '{0,-34} code={1} reason={2} expected={3} -> {4}' -f $name, $res.Code, $res.Reason, $want, $(if ($ok) { 'PASS' } else { 'FAIL' }) }

# 1) fake TCU modal dialog (standard #32770 MessageBox) -> expect 7, tree killed, dialog text captured
$p = Fake ('Add-Type -AssemblyName System.Windows.Forms; $b = [System.Windows.Forms.MessageBox]::Show(''Fake licence text: you must accept the terms.'',''Terms and Conditions for Use (TCU)''); Set-Content -Path ''' + $clicked + ''' -Value $b')
$r = Watch-RasProcess -Process $p -Label 'test-dialog' -LogDir $ld -PollSeconds 2 -TimeoutMinutes 2 -Screenshot
Check 'fake TCU MessageBox' $r 7; 'dialog: ' + ($r.Dialog | ConvertTo-Json -Compress)
Start-Sleep -Seconds 2; $p.Refresh()
$a1 = ($p.HasExited); $a2 = -not (Test-Path $clicked)
'dialog process terminated by the guard: ' + $a1 + ' | dialog never returned a button result (not clicked/accepted): ' + $a2 + $(if ($a1 -and $a2) { ' -> PASS' } else { $script:fail++; ' -> FAIL' })

# 2) normal quick exit -> expect 0
$p = Fake "Start-Sleep -Seconds 3"
Check 'quick exit' (Watch-RasProcess -Process $p -Label 'test-ok' -LogDir $ld -PollSeconds 1) 0

# 3) hang with no window, overall timeout 0.1 min -> expect 8
$p = Fake "Start-Sleep -Seconds 120"
Check 'timeout' (Watch-RasProcess -Process $p -Label 'test-timeout' -LogDir $ld -PollSeconds 1 -TimeoutMinutes 0.1) 8

# 4) no progress on a file for 0.1 min -> expect 9
$f = Join-Path $ld 'progress.txt'; Set-Content $f 'x'
$p = Fake "Start-Sleep -Seconds 120"
Check 'no progress' (Watch-RasProcess -Process $p -Label 'test-noprog' -LogDir $ld -PollSeconds 1 -ProgressPath @($f) -NoProgressMinutes 0.1) 9

# 5) headless mode: a plain WinForms window (not #32770) is still a failure after the grace period -> expect 7
$p = Fake "Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.Application]::Run((New-Object System.Windows.Forms.Form))"
Check 'headless: unexpected window' (Watch-RasProcess -Process $p -Label 'test-headless' -LogDir $ld -PollSeconds 1 -Headless -HeadlessGraceSeconds 4) 7

# 6) bystander: a window of a process that is NOT in the watched tree (like Nick's own HEC-RAS GUI) must be ignored and left alone
$by = Fake "Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.MessageBox]::Show('Bystander, not started by the guard.','Terms and Conditions for Use (BYSTANDER)')"
Start-Sleep -Seconds 3
$p = Fake "Start-Sleep -Seconds 120"
Check 'bystander dialog ignored (timeout path)' (Watch-RasProcess -Process $p -Label 'test-bystander' -LogDir $ld -PollSeconds 1 -TimeoutMinutes 0.15 -Headless -HeadlessGraceSeconds 3) 8   # -Headless on: the sleeper's own console/pseudo-console window must NOT count, and the bystander (other process) must not be seen at all
$by.Refresh(); $ok6 = -not $by.HasExited; 'bystander still running and untouched: ' + $ok6 + $(if ($ok6) { ' -> PASS' } else { $script:fail++; ' -> FAIL' })
# clean up ONLY the bystander we started: polite close first, then stop by PID
if (-not $by.HasExited) { [void]$by.CloseMainWindow(); [void]$by.WaitForExit(3000); if (-not $by.HasExited) { Stop-Process -Id $by.Id } }
'logs: ' + $ld; 'failures: ' + $fail
exit $fail

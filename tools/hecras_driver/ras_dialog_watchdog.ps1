# ras_dialog_watchdog.ps1 - modal-dialog / hang guard for HEC-RAS child processes (Ras.exe -c, RasUnsteady.exe, RasProcess.exe ...).
# Drafted by QGIS Dev 2026-12-14. Dot-source it:   . .\ras_dialog_watchdog.ps1
# What it does: polls the process tree of ONE process that this script started, lists the visible top-level windows
# owned by those PIDs (read-only: EnumWindows/GetWindowText only, no SendMessage), and if a dialog appears it logs it,
# kills ONLY that process tree with Stop-Process and returns a distinct code. It NEVER clicks, accepts or sends keys.
# Windows PowerShell 5.1 and PowerShell 7 compatible (ASCII only, C# 5 only).
# Guard exit codes (the launcher uses 2..6 already): 0 ok, 7 blocked by a dialog, 8 overall timeout, 9 no progress.

if (-not ('RasGuard.Win' -as [type])) {
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
namespace RasGuard {
  public class WinInfo {
    public long Hwnd; public uint Pid; public string Title; public string ClassName;
    public long Owner; public bool OwnerDisabled; public uint Style; public uint ExStyle;
    public int Left; public int Top; public int Right; public int Bottom; public string[] Texts;
  }
  public static class Win {
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc p, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent, EnumProc p, IntPtr l);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint cmd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] static extern int GetWindowLong(IntPtr h, int idx);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
    static string Txt(IntPtr h) { StringBuilder sb = new StringBuilder(1024); GetWindowText(h, sb, sb.Capacity); return sb.ToString(); }
    static string Cls(IntPtr h) { StringBuilder sb = new StringBuilder(256); GetClassName(h, sb, sb.Capacity); return sb.ToString(); }
    // Visible top-level windows whose owning process id is in pids. Read-only.
    public static List<WinInfo> Enumerate(uint[] pids) {
      HashSet<uint> want = new HashSet<uint>(pids);
      List<WinInfo> res = new List<WinInfo>();
      EnumProc top = delegate(IntPtr h, IntPtr l) {
        uint pid; GetWindowThreadProcessId(h, out pid);
        if (!want.Contains(pid) || !IsWindowVisible(h)) return true;
        WinInfo w = new WinInfo();
        w.Hwnd = h.ToInt64(); w.Pid = pid; w.Title = Txt(h); w.ClassName = Cls(h);
        IntPtr o = GetWindow(h, 4);   // GW_OWNER
        w.Owner = o.ToInt64(); w.OwnerDisabled = (o != IntPtr.Zero) && !IsWindowEnabled(o);
        w.Style = unchecked((uint)GetWindowLong(h, -16)); w.ExStyle = unchecked((uint)GetWindowLong(h, -20));
        RECT r; if (GetWindowRect(h, out r)) { w.Left = r.Left; w.Top = r.Top; w.Right = r.Right; w.Bottom = r.Bottom; }
        List<string> texts = new List<string>();
        EnumProc child = delegate(IntPtr c, IntPtr l2) {
          string t = Txt(c).Trim();
          if (t.Length > 0 && texts.Count < 25) texts.Add(t.Length > 500 ? t.Substring(0, 500) : t);
          return true;
        };
        EnumChildWindows(h, child, IntPtr.Zero);
        w.Texts = texts.ToArray();
        res.Add(w);
        return true;
      };
      EnumWindows(top, IntPtr.Zero);
      return res;
    }
  }
}
'@
}

$script:DialogTitleRegex = 'TCU|Terms|Conditions|Agreement|EULA|Licen[sc]e|Error|Warning'

function Get-RasWindows {
  # Visible top-level windows owned by any of the PIDs. Read-only.
  param([Parameter(Mandatory)][int[]]$ProcessIds)
  if (-not $ProcessIds -or $ProcessIds.Count -eq 0) { return @() }
  return @([RasGuard.Win]::Enumerate([uint32[]]$ProcessIds))
}

function Get-RasTreePids {
  # Pure function. $Snapshot = objects with ProcessId, ParentProcessId, Name, Created ([datetime]).
  # Returns PIDs of: the root, every descendant (a child must be created at/after its parent, which guards PID reuse),
  # and processes whose name (without .exe, like Get-Process ProcessName) matches $ExtraNameRegex AND were created at/after $Since (so nothing older is ever included).
  param($Snapshot, [int]$RootPid, [string]$ExtraNameRegex, [datetime]$Since = [datetime]::MinValue, [hashtable]$Known = @{})
  $byPid = @{}; foreach ($p in $Snapshot) { $byPid[[int]$p.ProcessId] = $p }
  if ($byPid.ContainsKey($RootPid)) { $Known[$RootPid] = $byPid[$RootPid].Created } elseif (-not $Known.ContainsKey($RootPid)) { $Known[$RootPid] = $Since }
  $grew = $true
  while ($grew) {
    $grew = $false
    foreach ($p in $Snapshot) {
      $id = [int]$p.ProcessId
      if ($Known.ContainsKey($id)) { continue }
      $par = [int]$p.ParentProcessId
      if ($Known.ContainsKey($par) -and $p.Created -ge $Known[$par]) { $Known[$id] = $p.Created; $grew = $true; continue }
      if ($ExtraNameRegex -and (($p.Name -replace '\.exe$', '') -match $ExtraNameRegex) -and $p.Created -ge $Since) { $Known[$id] = $p.Created; $grew = $true }
    }
  }
  return $Known
}

function Get-RasProcessSnapshot {
  $out = @()
  foreach ($p in (Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
    $c = $p.CreationDate; if (-not $c) { $c = [datetime]::MinValue }
    $out += [pscustomobject]@{ ProcessId = [int]$p.ProcessId; ParentProcessId = [int]$p.ParentProcessId; Name = [string]$p.Name; Created = [datetime]$c }
  }
  return $out
}

function Test-RasWindowFlag {
  # Pure function. Returns the reason string if the window looks like a blocking dialog, else $null.
  param($Window, [switch]$Headless, [string]$TitleRegex = $script:DialogTitleRegex)
  if ($Window.ClassName -eq '#32770') { return 'dialog-class-32770' }
  if ($Window.Title -and $Window.Title -match $TitleRegex) { return 'title-match' }
  $isDlgFrame = (($Window.Style -band 0x00C00000) -eq 0x00C00000) -and ($Window.Owner -ne 0)   # captioned window with an owner = typical modal form
  if ($isDlgFrame -and $Window.OwnerDisabled) { return 'modal-owner-disabled' }
  if ($Headless) {
    # console plumbing is not a dialog: ConPTY/conhost/Windows Terminal helper windows and IME helpers (found by the 2026-12-14 Windows self-test: a child under a pseudo console showed a PseudoConsoleWindow)
    if ($Window.ClassName -match '^(PseudoConsoleWindow|ConsoleWindowClass|CASCADIA_HOSTING_WINDOW_CLASS|IME|MSCTFIME UI)$') { return $null }
    if (($Window.Right -le $Window.Left) -or ($Window.Bottom -le $Window.Top)) { return $null }   # zero-size window cannot be a dialog the user must answer
    return 'unexpected-window-in-headless-run'
  }
  return $null
}

function Save-RasWindowShot {
  param($Window, [string]$Path)
  try {
    Add-Type -AssemblyName System.Drawing -ErrorAction Stop
    $w = [int]($Window.Right - $Window.Left); $h = [int]($Window.Bottom - $Window.Top)
    if ($w -le 0 -or $h -le 0 -or $w -gt 4000 -or $h -gt 3000) { return $null }
    $bmp = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen([int]$Window.Left, [int]$Window.Top, 0, 0, $bmp.Size)
    $bmp.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
    return $Path
  } catch { return $null }
}

function Stop-RasTree {
  # Stop-Process on exactly the given PIDs, children first. Never by name. Never presses a button.
  param([int[]]$Pids, [int]$RootPid)
  $order = @($Pids | Where-Object { $_ -ne $RootPid }) + @($RootPid)
  foreach ($id in $order) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
}

function Watch-RasProcess {
  <#
  .SYNOPSIS  Watch a process this script started; fail clearly (never hang) if a modal dialog appears.
  .PARAMETER Process        The [Process] returned by Start-Process -PassThru (do NOT use -Wait).
  .PARAMETER Headless       Treat ANY visible top-level window of the tree as a failure (right for Ras.exe -c, RasUnsteady, RasProcess).
  .PARAMETER ExtraNameRegex Also watch/kill processes with these names, but only if created after the watchdog started (e.g. '^(RasUnsteady|RasGeomPreprocess|RasProcess)$').
  .PARAMETER WaitForTree    After the root exits, keep waiting until every process in the tree has exited (use for Ras.exe -c, which hands work to children).
  .PARAMETER ProgressPath   File(s)/wildcards whose mtime/length must change at least every NoProgressMinutes (e.g. '*.bco','*.hdf'). 0 disables.
  .OUTPUTS   pscustomobject: Code (0/7/8/9), Reason, ProcessExitCode, Elapsed, Dialog (window info), Pids.
  #>
  param(
    [Parameter(Mandatory)][System.Diagnostics.Process]$Process,
    [string]$Label = 'ras', [string]$LogDir = (Join-Path $env:TEMP 'rasguard'),
    [int]$PollSeconds = 5, [int]$ConfirmPolls = 2, [int]$HeadlessGraceSeconds = 30,
    [switch]$Headless, [string]$ExtraNameRegex = '', [switch]$WaitForTree,
    [double]$TimeoutMinutes = 0, [string[]]$ProgressPath = @(), [double]$NoProgressMinutes = 0,
    [string]$TitleRegex = $script:DialogTitleRegex, [switch]$Screenshot
  )
  New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
  $logFile = Join-Path $LogDir 'ras_guard.log'; $statusFile = Join-Path $LogDir 'ras_guard_status.json'
  $t0 = Get-Date; $rootPid = $Process.Id
  $null = $Process.Handle   # cache the handle so ExitCode stays readable after exit when -PassThru is used without -Wait
  $rootName = $Process.ProcessName
  function GLog($m) { Add-Content -Path $logFile -Value ('{0:yyyy-MM-dd HH:mm:ss} [{1}] {2}' -f (Get-Date), $Label, $m) }
  function GStatus($state, $extra) {
    $o = [ordered]@{ updated = (Get-Date).ToString('o'); label = $Label; state = $state; rootPid = $rootPid; root = $rootName; pids = @($known.Keys); elapsedMin = [math]::Round(((Get-Date) - $t0).TotalMinutes, 2) }
    if ($extra) { foreach ($k in $extra.Keys) { $o[$k] = $extra[$k] } }
    try { ($o | ConvertTo-Json -Depth 6) | Set-Content -Path $statusFile -Encoding ASCII } catch { }
  }
  $known = @{}; $seen = @{}; $progSig = ''; $progAt = Get-Date; $lastStatus = [datetime]::MinValue
  GLog ('watch start pid={0} {1} poll={2}s headless={3} timeout={4}min noProgress={5}min' -f $rootPid, $rootName, $PollSeconds, [bool]$Headless, $TimeoutMinutes, $NoProgressMinutes)
  while ($true) {
    $snap = Get-RasProcessSnapshot
    $known = Get-RasTreePids -Snapshot $snap -RootPid $rootPid -ExtraNameRegex $ExtraNameRegex -Since $t0.AddSeconds(-2) -Known $known
    $alive = @($snap | Where-Object { $known.ContainsKey([int]$_.ProcessId) } | ForEach-Object { [int]$_.ProcessId })
    $rootAlive = -not $Process.HasExited
    $done = (-not $rootAlive) -and ((-not $WaitForTree) -or ($alive.Count -eq 0))
    if ($done) { break }
    # --- dialog check (read-only enumeration)
    $wins = @(Get-RasWindows -ProcessIds $alive)
    $hit = $null; $nowSeen = @{}
    foreach ($w in $wins) {
      $reason = Test-RasWindowFlag -Window $w -Headless:$Headless -TitleRegex $TitleRegex
      if (-not $reason) { continue }
      $key = [string]$w.Hwnd; $nowSeen[$key] = $true
      if (-not $seen.ContainsKey($key)) { $seen[$key] = @{ first = Get-Date; n = 0 } }
      $seen[$key].n++
      $strong = $reason -ne 'unexpected-window-in-headless-run'
      $ready = if ($strong) { $seen[$key].n -ge $ConfirmPolls } else { ((Get-Date) - $seen[$key].first).TotalSeconds -ge $HeadlessGraceSeconds }
      if ($ready -and -not $hit) { $hit = @{ win = $w; reason = $reason } }
    }
    foreach ($k in @($seen.Keys)) { if (-not $nowSeen.ContainsKey($k)) { $seen.Remove($k) } }
    if ($hit) {
      $w = $hit.win
      $shot = $null; if ($Screenshot) { $shot = Save-RasWindowShot -Window $w -Path (Join-Path $LogDir ('dialog_{0:yyyyMMdd_HHmmss}_pid{1}.png' -f (Get-Date), $w.Pid)) }
      $exeName = ($snap | Where-Object { [int]$_.ProcessId -eq [int]$w.Pid } | Select-Object -First 1).Name
      $info = [ordered]@{ time = (Get-Date).ToString('o'); pid = [int]$w.Pid; exe = $exeName; title = $w.Title; class = $w.ClassName; reason = $hit.reason; texts = @($w.Texts); ownerDisabled = [bool]$w.OwnerDisabled; screenshot = $shot }
      GLog ('BLOCKED BY DIALOG: pid={0} exe={1} class={2} title="{3}" reason={4} text="{5}"' -f $w.Pid, $exeName, $w.ClassName, $w.Title, $hit.reason, ($w.Texts -join ' | '))
      GStatus 'blocked-by-dialog' @{ code = 7; dialog = $info }
      Stop-RasTree -Pids @($known.Keys | ForEach-Object { [int]$_ }) -RootPid $rootPid
      GLog 'process tree terminated with Stop-Process (no button was pressed)'
      return [pscustomobject]@{ Code = 7; Reason = 'dialog'; ProcessExitCode = $null; Elapsed = ((Get-Date) - $t0); Dialog = [pscustomobject]$info; Pids = @($known.Keys) }
    }
    # --- timeout
    if ($TimeoutMinutes -gt 0 -and ((Get-Date) - $t0).TotalMinutes -ge $TimeoutMinutes) {
      GLog ('TIMEOUT after {0} min; terminating tree' -f $TimeoutMinutes); GStatus 'timeout' @{ code = 8 }
      Stop-RasTree -Pids @($known.Keys | ForEach-Object { [int]$_ }) -RootPid $rootPid
      return [pscustomobject]@{ Code = 8; Reason = 'timeout'; ProcessExitCode = $null; Elapsed = ((Get-Date) - $t0); Dialog = $null; Pids = @($known.Keys) }
    }
    # --- no-progress (file mtime/length)
    if ($NoProgressMinutes -gt 0 -and $ProgressPath.Count -gt 0) {
      $sig = (@($ProgressPath | ForEach-Object { Get-ChildItem -Path $_ -File -ErrorAction SilentlyContinue }) | ForEach-Object { '{0}|{1}|{2}' -f $_.FullName, $_.LastWriteTimeUtc.Ticks, $_.Length } | Sort-Object) -join ';'
      if ($sig -ne $progSig) { $progSig = $sig; $progAt = Get-Date }
      if (((Get-Date) - $progAt).TotalMinutes -ge $NoProgressMinutes) {
        GLog ('NO PROGRESS for {0} min on {1}; terminating tree' -f $NoProgressMinutes, ($ProgressPath -join ', ')); GStatus 'no-progress' @{ code = 9 }
        Stop-RasTree -Pids @($known.Keys | ForEach-Object { [int]$_ }) -RootPid $rootPid
        return [pscustomobject]@{ Code = 9; Reason = 'no-progress'; ProcessExitCode = $null; Elapsed = ((Get-Date) - $t0); Dialog = $null; Pids = @($known.Keys) }
      }
    }
    if (((Get-Date) - $lastStatus).TotalSeconds -ge 60) { GStatus 'watching' @{ windows = $wins.Count; alive = $alive.Count }; $lastStatus = Get-Date }
    Start-Sleep -Seconds $PollSeconds
  }
  $ec = $null; try { $ec = $Process.ExitCode } catch { }
  GLog ('process tree finished; root exit code {0}' -f $ec); GStatus 'finished' @{ code = 0; processExitCode = $ec }
  return [pscustomobject]@{ Code = 0; Reason = 'exited'; ProcessExitCode = $ec; Elapsed = ((Get-Date) - $t0); Dialog = $null; Pids = @($known.Keys) }
}

function Invoke-GuardedProcess {
  # Drop-in for:  Start-Process ... -Wait -PassThru   (pass the same arguments through $StartArgs as a hashtable, without -Wait/-PassThru)
  param([Parameter(Mandatory)][hashtable]$StartArgs, [Parameter(Mandatory)][hashtable]$WatchArgs)
  $StartArgs.Remove('Wait'); $StartArgs.Remove('PassThru')
  $p = Start-Process @StartArgs -PassThru
  $null = $p.Handle   # EXIT-CODE FIX: cache the handle immediately (Windows PowerShell 5.1 loses ExitCode of an instantly-exiting process otherwise)
  return Watch-RasProcess -Process $p @WatchArgs
}


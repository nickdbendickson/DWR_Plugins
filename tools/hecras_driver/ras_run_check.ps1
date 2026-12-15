# ras_run_check.ps1 - "did Ras.exe -c already run the whole unsteady simulation?" (QGIS Dev, 2026-12-14). Dot-source it. READ-ONLY: never writes, renames or locks anything.
# Why: HEC-RAS 7.0.2 'Ras.exe -c prj plan' runs preprocess AND the full simulation, then renames <proj>.p01.tmp.hdf to <proj>.p01.hdf (exit 0).
# The old driver then looked for p01.tmp.hdf, did not find it and wrote 'FAILED: preprocess' although the run had finished (Absaraka 168 h run, 2026-12-14).
# Evidence of completion (all must hold):
#   1. exit code 0
#   2. <proj>.p01.hdf exists, is non-empty and was written at/after the start of this Ras.exe call (-Since) so an old result is never accepted
#   3. the HDF contains the group Results/Unsteady
#   4. the compute messages contain 'Finished Unsteady Flow Simulation'. Looked up in a fresh text file first (-MsgGlob, e.g. *comp*msgs*.txt), otherwise in the HDF dataset
#      'Results/Summary/Compute Messages (text)' (a 1-element fixed-length string dataset; confirmed on the real 168 h file). Read with h5py when -Python has it,
#      otherwise a plain byte search of the HDF. The byte search is weaker: it cannot see the group tree, only that its names are in the file, and on the real file the
#      message dataset is gzip-compressed, so the marker text is NOT visible to it. It therefore also accepts the uncompressed HDF attribute Results/Unsteady/Summary
#      'Solution' = 'Unsteady Finished Successfully' (written by HEC-RAS 7.0.2 only on a finished run; confirmed on the real file) together with 'Output Blocks'
#      (= Results/Unsteady/Output/Output Blocks). The method used is returned in .Method.
function Test-RasRunComplete {
  param([Parameter(Mandatory)][string]$Hdf, [int]$ExitCode = 0, [datetime]$Since = [datetime]::MinValue, [string[]]$MsgGlob = @(), [string]$Python = '',
        [string]$Marker = 'Finished Unsteady Flow Simulation')
  $res = [pscustomobject]@{ Done = $false; Method = ''; Reason = '' }
  if ($ExitCode -ne 0) { $res.Reason = 'exit code ' + $ExitCode; return $res }
  if (-not (Test-Path -LiteralPath $Hdf)) { $res.Reason = 'no p01.hdf'; return $res }
  $fi = Get-Item -LiteralPath $Hdf
  if ($fi.Length -le 0) { $res.Reason = 'p01.hdf is empty'; return $res }
  if ($fi.LastWriteTime -lt $Since) { $res.Reason = 'p01.hdf is older than this Ras.exe call (' + $fi.LastWriteTime.ToString('s') + ')'; return $res }
  # compute messages: fresh text file first
  $txtHit = $null; $txtSeen = $null
  foreach ($g in $MsgGlob) {
    foreach ($f in @(Get-ChildItem -Path $g -File -ErrorAction SilentlyContinue)) {
      if ($f.LastWriteTime -lt $Since) { continue }
      $txtSeen = $f.FullName
      $fs = $null; $sr = $null
      try {
        $fs = New-Object System.IO.FileStream($f.FullName, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        $sr = New-Object System.IO.StreamReader($fs)
        if ($sr.ReadToEnd().Contains($Marker)) { $txtHit = $f.FullName; break }
      } catch { } finally { if ($sr) { $sr.Dispose() } elseif ($fs) { $fs.Dispose() } }
    }
    if ($txtHit) { break }
  }
  if ($txtSeen -and -not $txtHit) { $res.Reason = 'compute messages text file has no "' + $Marker + '": ' + $txtSeen; return $res }
  # HDF: h5py if available
  $h5 = $null
  if ($Python -and (Test-Path -LiteralPath $Python)) {
    $code = "import os,h5py;f=h5py.File(os.environ['QD_HDF'],'r');u='Results/Unsteady' in f;k='Results/Summary/Compute Messages (text)';d=f[k][()] if k in f else b'';t=d.tobytes() if hasattr(d,'tobytes') else bytes(d);print('QDCHK GROUP='+str(u)+' MSG='+str(os.environ['QD_MARK'].encode() in t))"
    $old = @{ H = $env:QD_HDF; M = $env:QD_MARK; L = $env:HDF5_USE_FILE_LOCKING }
    try {
      $env:QD_HDF = $Hdf; $env:QD_MARK = $Marker; $env:HDF5_USE_FILE_LOCKING = 'FALSE'
      $out = (& $Python -c $code 2>$null | Out-String)
      if ($out -match 'QDCHK GROUP=(True|False) MSG=(True|False)') { $h5 = @{ Group = ($Matches[1] -eq 'True'); Msg = ($Matches[2] -eq 'True') } }
    } catch { } finally { $env:QD_HDF = $old.H; $env:QD_MARK = $old.M; $env:HDF5_USE_FILE_LOCKING = $old.L }
  }
  if ($h5) {
    if (-not $h5.Group) { $res.Reason = 'HDF has no Results/Unsteady group'; return $res }
    if ($txtHit) { $res.Done = $true; $res.Method = 'text file + h5py group (' + (Split-Path $txtHit -Leaf) + ')'; return $res }
    if (-not $h5.Msg) { $res.Reason = 'HDF compute messages have no "' + $Marker + '"'; return $res }
    $res.Done = $true; $res.Method = 'h5py'; return $res
  }
  # fallback: plain byte search of the HDF (documented, weaker)
  if (-not ('QdRasScan' -as [type])) {
    Add-Type -TypeDefinition @'
using System; using System.IO; using System.Text;
public static class QdRasScan {
  // true for each needle found anywhere in the file (read-only, shared; 16 MB blocks with overlap)
  public static bool[] Find(string path, string[] needles) {
    byte[][] n = new byte[needles.Length][]; int max = 1;
    for (int i = 0; i < needles.Length; i++) { n[i] = Encoding.ASCII.GetBytes(needles[i]); if (n[i].Length > max) max = n[i].Length; }
    bool[] hit = new bool[needles.Length]; int left = needles.Length;
    using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete, 1 << 20)) {
      int blk = 16 << 20; byte[] buf = new byte[blk + max]; int keep = 0; int got;
      while ((got = fs.Read(buf, keep, blk)) > 0) {
        int len = keep + got;
        for (int i = 0; i < n.Length; i++) {
          if (hit[i]) continue;
          for (int p = 0; p + n[i].Length <= len; p++) {
            if (buf[p] != n[i][0]) continue;
            int k = 1; while (k < n[i].Length && buf[p + k] == n[i][k]) k++;
            if (k == n[i].Length) { hit[i] = true; left--; break; }
          }
        }
        if (left == 0) break;
        keep = Math.Min(max - 1, len); Buffer.BlockCopy(buf, len - keep, buf, 0, keep);
      }
    }
    return hit;
  }
}
'@
  }
  $hit = $null
  try { $hit = [QdRasScan]::Find($Hdf, [string[]]@($Marker, 'Unsteady Finished Successfully', 'Output Blocks')) } catch { $res.Reason = 'cannot read p01.hdf: ' + $_.Exception.Message; return $res }
  if (-not $hit[2]) { $res.Reason = 'byte search: no "Output Blocks" in HDF (no Results/Unsteady/Output)'; return $res }
  if ($txtHit) { $res.Done = $true; $res.Method = 'text file + byte search (' + (Split-Path $txtHit -Leaf) + ')'; return $res }
  if (-not ($hit[0] -or $hit[1])) { $res.Reason = 'byte search: neither "' + $Marker + '" nor the attribute "Unsteady Finished Successfully" in HDF'; return $res }
  $res.Done = $true; $res.Method = 'byte search (no h5py)'; return $res
}

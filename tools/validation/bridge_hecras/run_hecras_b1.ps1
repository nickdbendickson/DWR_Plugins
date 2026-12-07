# Computes the four B1Bridge steady plans with the HEC-RAS 6.6 controller (COM).
# Usage:  powershell -ExecutionPolicy Bypass -File run_hecras_b1.ps1 -Prj "C:\New folder\boann_bridge_b1\hec\B1Bridge.prj"
# HEC-RAS shows its Terms window on launch: accept it (Nick allowed threads to click it).
# If the COM call fails, open B1Bridge.prj in HEC-RAS and use Run > Run Multiple Plans (all 4).
param([Parameter(Mandatory=$true)][string]$Prj)
$rc = New-Object -ComObject RAS66.HECRASController
$rc.Project_Open($Prj)
foreach ($t in @("B1 open channel", "B1 bridge matched to Boann", "B1 bridge HEC defaults", "B1 bridge HEC P/W")) {
    $null = $rc.Plan_SetCurrent($t)
    $n = 0; $msg = $null
    $ok = $rc.Compute_CurrentPlan([ref]$n, [ref]$msg, $true)
    Write-Output ("{0}: ok={1}" -f $t, $ok)
    if ($msg) { $msg | ForEach-Object { Write-Output ("   " + $_) } }
}
$rc.Project_Close()
$rc.QuitRas()

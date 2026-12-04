# Boann 9 acc9 GPU check (DWR-2801 30 m, 24 h)

Runs the clean-room acc9 engine (PR 617, branch `claude/boann9-acc-clean`) on this computer's GPU
and CPU on the same deck, plus Boann 8.x `acc` on the GPU for speed. Clones the branch into
`repo/` here, keeps compiled kernels in `.cache/` here, writes `runs/` and `RESULTS.txt` here and
nothing outside this folder. About 5-15 minutes.

- **Mac (Metal):** unzip anywhere, then in Terminal `bash run_mac.sh` from the folder.
- **Windows PC (Arc, OpenCL):** unzip to `C:\New folder\boann9_acc9_kit`, then in PowerShell
  `cd "C:\New folder\boann9_acc9_kit"; powershell -ExecutionPolicy Bypass -File run_pc.ps1`.

Send back `RESULTS.txt` (paste it or upload it).

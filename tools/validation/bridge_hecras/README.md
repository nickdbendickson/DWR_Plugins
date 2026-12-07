# Bridge check: Boann vs HEC-RAS 1D steady (B1 channel)

Checks Boann's bridge rules (DamSafety_Core/boann/hydro/bridge.py, ACC / NIT / FV1) against
HEC-RAS's own bridge routines on the B1 test channel, at nine steady flows that cover the
three regimes: low flow (piers only), pressure flow (water on the low chord) and overtopping.

**B1** (`culvert_cases.b1_channel`): flat 200 m x 20 m rectangular channel, bed 0, Manning n
0.02, inflow at x 0, tailwater held at x 200. Bridge across x 100: deck top 4 m, low chord 3 m,
3 piers 1 m wide (pier share 0.15). Boann's rules: pier Cd 1.2, sluice Cd 0.5, orifice Cd 0.8,
deck weir C 1.6 (SI), drowned past 0.5.

| Profile | Q m3/s | Tailwater m | Regime at the bridge (HEC-RAS, matched plan) |
|---|---|---|---|
| Q40T20 / Q80T20 / Q120T20 | 40 / 80 / 120 | 2.0 | low flow (piers), class A |
| Q160T25 | 160 | 2.5 | pressure flow, outlet free (sluice) |
| Q200T25 / Q160T35 | 200 / 160 | 2.5 / 3.5 | pressure + weir (energy just over the deck) |
| Q240T30 / Q280T35 / Q320T35 | 240 / 280 / 320 | 3.0 / 3.5 / 3.5 | pressure (orifice) + weir |

Every tailwater is above critical depth, so the outflow end stays subcritical in both models.

**HEC-RAS model** (`build_hecras_b1.py`, standard library only): SI, one reach, cross sections
every 5 m plus 2 m either side of a 1 m wide deck. The cross-section walls carry n 0.001 so that
HEC's composite n gives Boann's bed-only friction (R = depth). Four plans on one flow file:

| Plan | Geometry | Bridge methods |
|---|---|---|
| p01 Open | no bridge | friction check |
| p02 Matched | bridge | low flow momentum (pier Cd 1.2); high flow pressure/weir, sluice Cd 0.5, orifice Cd 0.8, weir C 1.6 |
| p03 HECdef | bridge | HEC defaults: energy / energy |
| p04 HECpw | bridge | energy low flow; pressure/weir with HEC's own sluice Cd curve, weir C 1.44 (2.6 US) |

The bridge text follows the layout of HEC's example project "Example 2 - Beaver Creek". Open the
bridge editor once and check that p02's coefficients read as above.

**Boann** (`boann_b1.py`): ACC, NIT (subgrid 2) and FV1 at 2 m cells, CPU, 2400 s to steady;
`boann_b1.json` holds the cloud run (Boann 10.12.0 bridge code = 10.11.0, ~4 min).

## Run (Windows PC, HEC-RAS 6.6)

```
python build_hecras_b1.py "C:\New folder\boann_bridge_b1\hec"
cd "C:\New folder\boann_bridge_b1\hec"
for %p in (p01 p02 p03 p04) do "C:\Program Files (x86)\HEC\HEC-RAS\6.6\Ras.exe" -c "%CD%\B1Bridge.prj" "%CD%\B1Bridge.%p"
python compare_b1.py "C:\New folder\boann_bridge_b1\hec" boann_b1.json "C:\New folder\boann_bridge_b1\out"
```

`Ras.exe -c` computes a plan and exits (4-9 s each). `run_hecras_b1.ps1` (HEC-RAS controller,
COM) failed on the PC with other HEC-RAS sessions open; use it only as a fallback. HEC-RAS writes
the compute messages into the plan HDF (Results/Summary/Compute Messages) and the bridge inputs
it read into Geometry/Structures/Bridge Coefficient Attributes. `compare_b1.py` reads
the plan HDFs with h5py, or GDAL's HDF5 driver (the ndqgis env), and writes COMPARE.md,
compare_b1.csv, the p02 HDF tree and the compute messages.

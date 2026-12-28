# Deck provenance checklist

Use this before launching any flood run that reuses or copies an earlier deck, and attach the filled-in checklist (or a copy of it) to the run report. It exists because the GB-71 Absaraka 168 h run (Dec 18, 2026) copied `run.breakline` from Run 4 fixed40b and so lost test10's 14-point road 26 bridge fix, without anyone noticing before launch. See the results log entry "Absaraka ND00199 (DWR-2801): GB-71 168 h test10 ACC run marked SUPERSEDED".

Read-only on source decks and run folders. Hash files without opening rasters in a way that writes sidecars (`GDAL_PAM_ENABLED=NO`).

## 1. List the inputs

- [ ] List every input file the run reads: `run.par`, `run.dem`/`run.dem.asc`, `run.bci`, `run.bdy`, `run.culvert`, `run.breakline`, channel/thalweg files, roughness files, and any other file named in `run.par`.
- [ ] For each file, record where it came from: the source deck folder (full path, machine), and whether it was copied unchanged, copied and edited, or newly made.

## 2. Diff every copied input against its source deck

- [ ] Diff each copied file against the deck it was copied from, and against the deck that holds the intended fixes (these can be different decks). For text and JSON inputs use a content diff; for rasters compare cell values, not just file size.
- [ ] Explain every difference in the run notes. A copied file that is "unchanged" from an older deck is a difference if the intended source deck had a fix.
- [ ] Pay special attention to breaklines and culvert files: check the crest or invert values at each named structure, not only the line count.

## 3. Record input hashes and origin

- [ ] Record an MD5 or SHA-256 hash for every input file in the run deck, and the hash of the same file in its source deck.
- [ ] Record the origin of each file next to its hash (source path and date).

| File | Hash in run deck | Source deck and path | Hash in source deck | Same? | Notes |
|---|---|---|---|---|---|
| | | | | | |

## 4. Confirm each named fix is present before launch

- [ ] Write down every fix the run is meant to carry (for example "test10 road 26 14-point bridge fix on NBI_9122221", "HEC culvert inverts", "thalweg channel file").
- [ ] For each fix, check the actual values in the run deck (crest elevations, inverts, file present and referenced in `run.par`), and record pass or fail. Do not rely on the folder name or on the run description.
- [ ] After launch, check the startup log for the expected counts (for example channel lines and cells loaded, culvert links read) and record them.
- [ ] If any named fix is missing, do not launch; fix the deck first.

## 5. Record solver, version and key run.par settings

- [ ] Solver and engine (for example Boann ACC, FV1), Boann version and engine version, backend (CPU/GPU), precision, and thread count.
- [ ] Code commit or branch, if known.
- [ ] Key `run.par` settings: `sim_time`, `saveint`, `initial_tstep`, `fpfric` or roughness file, `inittm_depth`, solver keyword (`acceleration`, `fv1`, ...), `culvertfile`, `breaklinefile`, `channelfile`, `channel_dem`, and any other non-default setting.
- [ ] Attach the full `run.par` or copy it into the run report.

## 6. After the run

- [ ] Record start and finish times (with time zone), exit status, step count, and volume error.
- [ ] Keep the filled checklist with the run report so later reviews can trace every input.

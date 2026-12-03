# Soukup synthetic deck kit

The scripts that built the synthetic Soukup steep-to-flat decks (strip, valley, meander and ravine) used for
the Boann / LISFLOOD-FP timing studies in `docs/RESULTS_LOG.md` (rounds 3-5). It was kept in agent work folders
until now. It is a study tool: no plugin imports it, and it runs no flood model.

- `make_decks.py` builds the decks (`python3 make_decks.py --help`; DEM, `.bci`, `.bdy`, `.par`, `deck.json`).
- `make_real_deck.py`, `make_variants.py` build the real-deck and variant sets; `analyze_boann.py`,
  `analyze_store.py` read run output.
- `breach_hydrograph.csv` is the Soukup breach hydrograph the decks inject.

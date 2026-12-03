# Soukup synthetic deck kit

The scripts that built the synthetic Soukup steep-to-flat decks (strip, valley, meander and ravine) used for
the Boann / LISFLOOD-FP timing studies in `docs/RESULTS_LOG.md` (rounds 3-5). It was kept in agent work folders
until now. It is a study tool: no plugin imports it, and it runs no flood model.

- `make_decks.py` builds the decks (`python3 make_decks.py --help`; DEM, `.bci`, `.bdy`, `.par`, `deck.json`).
- `make_real_deck.py`, `make_variants.py` build the real-deck and variant sets; `analyze_boann.py`,
  `analyze_store.py` read run output.
- `breach_hydrograph.csv` is the Soukup breach hydrograph the decks inject.

## Strip channel section (round 5)
The strip deck draws a 200 m flat channel with 20 % banks. `--strip-section fit` (the default) sets the channel
edge and wettable-bank rows so the drawn section's area and conveyance match that design at every dx;
`--strip-section point` reproduces the round 1-4 decks byte for byte (see `CHANGES.md`).

Check a deck's section straight from its written DEM:

    python3 section_check.py DECK_DIR [DECK_DIR ...] [--tol 1.0]

It prints wetted width, area and conveyance at stages 0.3-1.3 m against the analytic section, and exits 1 when
a panel-conveyance error is over `--tol` percent. Tests (short decks, no models, numpy only):

    python3 tools/soukup_kit/tests/test_strip_section.py

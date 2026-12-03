# Soukup synthetic deck kit: changes

## Round 5 (Dec 3, 2026): strip channel section matches the design at every dx
- `make_decks.py --strip-section {fit,mean,point}`, default `fit`. The strip deck's channel-edge
  and wettable-bank cell rows are set so the drawn section's panel conveyance and area match the
  analytic design section (200 m flat bottom, 20 % banks) over 0.2-1.5 m stages. The strip frame is
  laid out symmetrically about the axis when the round 1-4 frame put a cell centre on (or near)
  n = +-100 m (dx 6, 8, 16, ...); dx 2, 4, 5, 10, 20 keep their frame.
- Inflow is spread over exactly the 200 m design width (fractional weights on edge cells,
  extra `.bdy` series `breach_wNNNN`).
- New `section_check.py`: measures width, area and conveyance from the written DEM and compares
  them with the analytic section; `deck.json` carries a `section_check` summary.
- `--strip-section point` reproduces the round 1-4 decks byte for byte. Valley, meander and
  ravine decks are unchanged.
- Tests: `tests/test_strip_section.py` (short decks, no model runs).

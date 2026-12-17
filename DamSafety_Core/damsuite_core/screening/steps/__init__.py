"""Chain steps. All eight are built in.

prepare, terrain, storage, breach_direction, hydrograph, triage, flood and
classify are ports of the DamSafety Screening tools at DWR_Plugins 7e7a1cc
(each module's docstring names its source lines). default_steps() gives the
built-in function for every step; a keyword replaces one.

classify does not write the Dams folder (dam.json and the per-dam manifest):
the tool has that off by default, and the dam folder layout is still an
open decision (step 5).

terrain and flood reach the network only when the dam dict asks
(terrain_source / larger_clips = "3dep", or download = True). Pass
``terrain=terrain.make(fetch)`` or ``flood=flood.make(fetch)`` to supply the
3DEP download yourself. flood uses the built-in engine (science/fv_engine)
unless the dam dict names another; LISFLOOD-FP needs its executable.
"""
from damsuite_core.screening.chain import STEPS, ChainError
from damsuite_core.screening.steps import (breach_direction, classify, flood, hydrograph, prepare, storage,
                                           terrain, triage)

_PORTED = {
    "prepare": prepare.run,
    "terrain": terrain.run,
    "storage": storage.run,
    "breach_direction": breach_direction.run,
    "hydrograph": hydrograph.run,
    "triage": triage.run,
    "flood": flood.run,
    "classify": classify.run,
}
# Steps with no built-in function. Empty since classify landed; kept so a
# caller can check before run_chain.
INJECTED_ONLY = tuple(name for name in STEPS if name not in _PORTED)


def _unported(name):
    def fn(dam, work, reach):
        raise ChainError("{} is not ported yet; pass your own".format(name))

    return fn


def default_steps(**injected):
    """The full STEPS dict run_chain expects, every step built in.

    A keyword replaces that step. An unknown name is an error.
    """
    unknown = [name for name in injected if name not in STEPS]
    if unknown:
        raise ChainError("unknown steps: {}".format(", ".join(unknown)))
    steps = {name: _PORTED.get(name, _unported(name)) for name in STEPS}
    for name, fn in injected.items():
        steps[name] = fn
    return steps


__all__ = ["INJECTED_ONLY", "default_steps"]

"""3.121.0 (Nick, 2026-12-02): a fresh run starts on Boann, fast.

Index 0 stays LISFLOOD-FP. The list is not reordered. The wizard does not send
FLOOD_ENGINE, so the tool default is what a new wizard run uses. A saved index
is not rewritten here.
"""
from nd_breach_runner.tests import fake_qgis as _fq
_fq.install()

from nd_breach_runner import algorithms as algs  # noqa: E402
from nd_breach_runner import wizard_logic as wl  # noqa: E402
from nd_breach_runner.tests.registry import test  # noqa: E402


@test
def boann_fast_is_the_default_and_the_index_order_is_unchanged():
    assert algs.FLOOD_ENGINES == ("lisflood", "gpu", "gpu-fv", "gpu-fv2", "gpu-dg2",
                                  "gpu-sgc", "gpu-subfv", "auto", "gpu-subli")
    assert algs.FLOOD_ENGINES[1] == "gpu"
    assert algs.FLOOD_ENGINES_TEXT[1].startswith("Boann, fast")
    a = algs.RunDamAlgorithm()
    a.initAlgorithm()
    p = a.parameterDefinition("FLOOD_ENGINE")
    assert p.defaultValue() == 1, p.defaultValue()
    # the wizard must not force an engine; the tool default is the one place it is set
    params = wl.build_rundam_params({})
    assert "FLOOD_ENGINE" not in params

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
                                  "gpu-sgc", "gpu-subfv", "auto", "gpu-subli",
                                  "gpu-fvq", "gpu-accq")   # 3.144.0: quadtree engines appended
    assert algs.FLOOD_ENGINES[1] == "gpu"
    # 3.131.0: index 5 (gpu-sgc) is retired but keeps its slot; choosing it stops with a pointer
    assert algs.FLOOD_ENGINES_TEXT[5].startswith("Retired:")
    assert algs.FLOOD_ENGINES_TEXT[1].startswith("Boann, fast")
    a = algs.RunDamAlgorithm()
    a.initAlgorithm()
    p = a.parameterDefinition("FLOOD_ENGINE")
    assert p.defaultValue() == 1, p.defaultValue()
    # Runner 3.125.0 (D37): the wizard sends Boann, fast (index 1) itself, the same as the tool default; an answer
    # that names an engine wins
    params = wl.build_rundam_params({})
    assert params["FLOOD_ENGINE"] == p.defaultValue() == 1, params.get("FLOOD_ENGINE")
    assert wl.build_rundam_params({"engine": 0})["FLOOD_ENGINE"] == 0

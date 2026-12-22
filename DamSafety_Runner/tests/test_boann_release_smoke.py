"""Release smoke: a short valley run on the CPU build stays in a known mass/peak band.

Not a byte-identical check. It is the one-case floor a release or embedder can run to confirm the
engine still solves a realistic deck without diverging. Skips without the CPU build."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import cli
from nd_breach_runner.core.metalflood.cases import valley_deck
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_boann_accq import _need_cpu_build as need_cpu_build


@test
def boann_release_smoke_valley_acc_mass_and_peak():
    need_cpu_build()
    d = tempfile.mkdtemp(prefix="boann_release_smoke_")
    try:
        par = valley_deck(d, sim_s=1800.0, extra=["crs EPSG:26914", "massint 60"])
        st = cli.run(par, solver="acc", backend="cpu", quiet=True, products="none")
        assert st.get("steps", 0) > 0
        me = float(st.get("mass_error_m3") or 0.0)
        held = (float(st.get("injected_m3") or 0.0) + float(st.get("rain_m3") or 0.0)
                + float(st.get("initial_volume_m3") or 0.0))
        assert np.isfinite(me), "mass error is not finite (run diverged)"
        if held > 0:
            assert abs(me) < 0.05 * held, (me, held)
        peak = os.path.join(d, "results", "run.max")
        assert os.path.isfile(peak)
        g = np.loadtxt(peak, skiprows=6)
        assert float(np.nanmax(g)) > 0.05, "valley peak depth stayed dry"
    finally:
        shutil.rmtree(d, ignore_errors=True)

"""The Runner's core. Boann (the flood engine and the terrain conditioner) lives once in DamSafety
Core (DamSafety_Core/boann; core/metalflood and core/metalterrain here are shims onto it). The one
thing Boann used to reach up into this folder for is lent to it here, imported only when used: the
depression-fill oracle (core/terrain.priority_flood). See DamSafety_Core/boann/hydro/host.py."""


def _priority_flood(dem):
    from .terrain import priority_flood
    return priority_flood(dem)


def _lend_to_boann():
    try:
        from DamSafety_Core.boann.hydro import host
    except ImportError:            # DamSafety Core missing: the shims say so when Boann is used
        return
    host.register("priority_flood", _priority_flood)


_lend_to_boann()

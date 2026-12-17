"""Plain-Python core for DamIT Desk.

This package imports no QGIS. The QGIS plugins wrap it. The version here is
the core's own semver, not a plugin version. pyproject.toml carries the same
string; tests/test_version.py fails when the two differ. Code that records
the version reads ``damsuite_core.__version__``.
"""

__version__ = "0.1.0"

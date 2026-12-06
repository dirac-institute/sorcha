"""Importing sorcha.ephemeris must not load the post-processing stack.

Packages such as Layup import only sorcha.ephemeris. Each check runs in a
fresh interpreter, because other tests will already have imported everything.
"""

import subprocess
import sys
import textwrap


def _run(code):
    result = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_importing_ephemeris_does_not_load_the_post_processing_stack():
    out = _run("""
        import sys
        import sorcha.ephemeris
        heavy = ["sorcha.modules.PPCalculateApparentMagnitude", "sorcha.lightcurves",
                 "sbpy", "healpy", "matplotlib"]
        print(",".join(m for m in heavy if m in sys.modules))
        """)
    assert out.strip() == "", f"loaded by import sorcha.ephemeris: {out.strip()}"


def test_subpackages_and_cite_are_still_reachable_from_the_package():
    _run("""
        import sorcha
        assert callable(sorcha.cite)
        assert hasattr(sorcha.modules.PPOutput, "PPWriteOutput")
        assert hasattr(sorcha.readers, "CSVReader")
        assert hasattr(sorcha.lightcurves, "LC_METHODS")
        from sorcha.modules import PPAddUncertainties, PPTrailingLoss
        assert {"modules", "readers", "lightcurves", "cite"} <= set(dir(sorcha))
        assert "PPOutput" in dir(sorcha.modules)
        """)


def test_unknown_attributes_still_raise_attribute_error():
    _run("""
        import sorcha, sorcha.modules
        for mod in (sorcha, sorcha.modules):
            try:
                mod.no_such_thing
            except AttributeError:
                pass
            else:
                raise SystemExit("expected AttributeError")
        """)


def test_healpix_lookups_still_work():
    _run("""
        from sorcha.ephemeris.simulation_geometry import get_hp_neighbors
        pix = get_hp_neighbors(10.0, -5.0, 1.0)
        assert len(pix) > 0
        """)

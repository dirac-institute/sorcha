import importlib

# The subpackages are imported on first use, not here. Importing a package
# runs its __init__ first, so ``import sorcha.ephemeris`` (used, for example,
# by Layup) would otherwise also load sorcha.modules and its dependencies
# (sbpy, astropy.modeling, matplotlib), about a second per process.
# ``sorcha.modules``, ``sorcha.readers`` and ``sorcha.lightcurves`` still work
# as attributes after a plain ``import sorcha``, as before.
_LAZY_SUBMODULES = {"modules", "readers", "lightcurves"}


def __getattr__(name):
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    if name == "cite":
        from .sorcha import cite

        return cite
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | _LAZY_SUBMODULES | {"cite"})


# Attempt to import sorcha_community_utils [SCU]. Sorcha does not depend on SCU
# and will not include it during a typical installation. If plugins from SCU are
# desired, the user should install SCU manually in their virtual environment
# prior to executing Sorcha.
try:
    from sorcha_addons import *
except ModuleNotFoundError:
    pass

try:
    from ._version import version as __version__
    from ._version import version_tuple
except ImportError:
    __version__ = "unknown version"
    version_tuple = (0, 0, "unknown version")

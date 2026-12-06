import importlib

# Each module is imported on first use, not here, so that importing one of
# them (for example sorcha.modules.PPOutput, which sorcha.ephemeris needs)
# does not load all of them and their dependencies. ``sorcha.modules.PPX``
# and ``from sorcha.modules import PPX`` work as before.
_LAZY_SUBMODULES = {
    "PPAddUncertainties",
    "PPBrightLimit",
    "PPCalculateApparentMagnitude",
    "PPCalculateApparentMagnitudeInFilter",
    "PPCalculateSimpleCometaryMagnitude",
    "PPDetectionProbability",
    "PPDropObservations",
    "PPDetectionEfficiency",
    "PPLinkingFilter",
    "PPFootprintFilter",
    "PPReadPointingDatabase",
    "PPMatchPointingToObservations",
    "PPOutput",
    "PPRandomizeMeasurements",
    "PPTrailingLoss",
    "PPVignetting",
    "PPApplyFOVFilter",
    "PPSNRLimit",
    "PPFadingFunctionFilter",
    "PPMagnitudeLimit",
    "PPApplyColourOffsets",
    "PPGetMainFilterAndColourOffsets",
}


def __getattr__(name):
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | _LAZY_SUBMODULES)

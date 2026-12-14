"""Legacy import shim; implementation and state live only in motedeck."""
import importlib as _importlib
import sys as _sys
_sys.modules[__name__] = _importlib.import_module("motedeck.input_environment_diagnostics_windows")

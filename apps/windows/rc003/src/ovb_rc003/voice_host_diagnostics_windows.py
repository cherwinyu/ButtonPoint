"""Legacy import forwarding; canonical diagnostics owns the sole worker gate."""
import importlib as _importlib
import sys as _sys
_sys.modules[__name__] = _importlib.import_module("motedeck.voice_host_diagnostics_windows")

"""Compatibility command entry point; no second application instance."""
if __name__ == "__main__":
    from motedeck.__main__ import main
    raise SystemExit(main())
else:
    import importlib as _importlib
    import sys as _sys
    _sys.modules[__name__] = _importlib.import_module("motedeck.__main__")

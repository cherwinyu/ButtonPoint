"""Compatibility name for :mod:`motedeck`; never a second implementation.

Old launchers/imports remain usable, but every legacy submodule resolves to the
same canonical module object. Tiny sibling forwarding modules also cover the
cold concurrent-import window before this package can install its finder.
Keeping one identity is essential for mutex,
configuration, Qt caches, and test patch targets.
"""
from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import sys

_CANONICAL = "motedeck"
_LEGACY = __name__


class _CanonicalAliasLoader(importlib.abc.Loader):
    def __init__(self, canonical_name, canonical_spec):
        self.canonical_name = canonical_name
        self.canonical_spec = canonical_spec

    def create_module(self, spec):
        return importlib.import_module(self.canonical_name)

    def exec_module(self, module):
        # import machinery temporarily gives an existing module the alias
        # spec. Restore canonical metadata for resources/reload/introspection.
        module.__spec__ = self.canonical_spec
        module.__loader__ = self.canonical_spec.loader
        module.__package__ = self.canonical_spec.parent

    def get_code(self, fullname):
        # Supports the legacy `python -m ovb_rc003` without importing/executing
        # the command module twice.
        return self.canonical_spec.loader.get_code(self.canonical_name)

    def get_filename(self, fullname):
        return self.canonical_spec.origin

    def is_package(self, fullname):
        return self.canonical_spec.submodule_search_locations is not None


class _CanonicalAliasFinder(importlib.abc.MetaPathFinder):
    legacy_prefix = _LEGACY + "."

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(self.legacy_prefix):
            return None
        canonical_name = _CANONICAL + fullname[len(_LEGACY):]
        spec = importlib.util.find_spec(canonical_name)
        if spec is None:
            return None
        return importlib.util.spec_from_loader(
            fullname, _CanonicalAliasLoader(canonical_name, spec),
            is_package=spec.submodule_search_locations is not None,
        )


if not any(getattr(finder, "legacy_prefix", None) == _LEGACY + "."
           for finder in sys.meta_path):
    sys.meta_path.insert(0, _CanonicalAliasFinder())
sys.modules[_LEGACY] = importlib.import_module(_CANONICAL)

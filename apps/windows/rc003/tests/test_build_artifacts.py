"""Static checks over the build/installer/CI sources themselves - not a
Windows build, just structural/contract validation that runs anywhere.
"""

import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path, PureWindowsPath
from unittest import mock

from motedeck import config, logging_setup

_RC003_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = _RC003_ROOT.parents[2]
_SPEC_PATH = _RC003_ROOT / "build" / "RemoteMicRC003.spec"
_VERSION_PATH = _RC003_ROOT / "src" / "motedeck" / "VERSION"
_REQUIREMENTS_PATH = _RC003_ROOT / "requirements.txt"
_ISS_PATH = _RC003_ROOT / "installer" / "RemoteMicRC003Setup.iss"
_PACKAGE_MAIN_PATH = _RC003_ROOT / "src" / "motedeck" / "__main__.py"
_LAUNCHER_PATH = _RC003_ROOT / "src" / "launcher.py"
_HID_HELPER_LAUNCHER_PATH = _RC003_ROOT / "src" / "hid_helper_launcher.py"
_BUILD_CANDIDATE_PATH = _RC003_ROOT / "build" / "build-candidate.ps1"
_BUILD_PROVENANCE_PATH = _RC003_ROOT / "build" / "build-provenance.ps1"
_CYTHON_PREPARE_PATH = _RC003_ROOT / "build" / "prepare-cython-core.py"
_REQUIREMENTS_DEV_PATH = _RC003_ROOT / "requirements-dev.txt"
_PACKAGE_LOCAL_TEST_PATH = _RC003_ROOT / "build" / "package-local-test.ps1"
_PORTABLE_LAYOUT_PATH = _RC003_ROOT / "build" / "portable-layout.ps1"
_RUN_DEV_PATH = _RC003_ROOT / "build" / "run-dev.ps1"
_STOP_DEV_PATH = _RC003_ROOT / "build" / "stop-dev.ps1"
_INSTALL_DEV_SHORTCUT_PATH = _RC003_ROOT / "build" / "install-dev-shortcut.ps1"
_PUBLIC_BOUNDARY_PATH = _RC003_ROOT / "build" / "check-public-boundary.ps1"
_README_PATH = _RC003_ROOT / "README.md"
_INSTALLED_README_PATH = _RC003_ROOT / "installer" / "readme-rc003.txt"
_PORTABLE_README_PATH = (
    _RC003_ROOT / "installer" / "readme-portable-rc003.txt"
)
_ROOT_README_PATH = _REPO_ROOT / "README.md"
_DOCS_INDEX_PATH = _REPO_ROOT / "docs" / "README.md"
_FIRST_USE_PATH = _REPO_ROOT / "docs" / "guides" / "first-use.md"

_THIRD_PARTY_NOTICES_PATH = _REPO_ROOT / "THIRD_PARTY_NOTICES.md"


def _exec_as_top_level_no_package(path: Path, *, module_name: str) -> None:
    """Reproduces exactly the failure mode PyInstaller's bootloader creates
    for its ``Analysis()`` entry script: the script's own source is
    executed as a top-level module with no ``__package__`` at all,
    regardless of where the file lives on disk (XRBM-021 red baseline, see
    the XRBM-021 task book). A relative import (``from . import X``) inside
    that source then raises ``ImportError: attempted relative import with
    no known parent package`` - independent of what ``__name__`` happens to
    be, since Python's relative-import resolution keys off ``__package__``,
    not ``__name__``.

    ``module_name`` deliberately avoids the literal string ``"__main__"``
    so this stays side-effect-free even against a script that guards its
    own execution with ``if __name__ == "__main__":`` - the import-time
    failure this test targets fires (or doesn't) before any such guard
    could ever run, so a real duplicate of PyInstaller's own ``__name__ ==
    "__main__"`` is not needed to reproduce or verify the fix.
    """

    source = path.read_text(encoding="utf-8")
    code = compile(source, str(path), "exec")
    namespace = {"__name__": module_name, "__package__": None, "__file__": str(path)}
    exec(code, namespace)


def _strip_hash_comments(text: str) -> str:
    """Drop '#'-comment lines (Python/.spec files) before scanning for
    forbidden *directives* - this file's own comments legitimately explain,
    in prose, which things are deliberately excluded, and that explanation
    should not itself trip a "must not mention X" check.
    """

    return "\n".join(
        line for line in text.splitlines() if not line.strip().startswith("#")
    )


def _strip_semicolon_comments(text: str) -> str:
    """Same idea as _strip_hash_comments, for Inno Setup's ';' comments."""

    return "\n".join(
        line for line in text.splitlines() if not line.strip().startswith(";")
    )


def _iss_section(text: str, name: str) -> str:
    """Extracts one Inno Setup ``[Name]`` section's body.

    A naive ``text.split("[Files]")`` is unsafe here: several of this
    script's own prose comments legitimately mention another section by
    its bracketed name (e.g. "...which [UninstallRun] and the Stop
    shortcut..."), which would silently split on that comment occurrence
    instead of the real section header. This only matches an actual
    section header - a line containing nothing but ``[Name]``.
    """

    match = re.search(
        rf"(?m)^\[{re.escape(name)}\][ \t]*\r?$\n(.*?)(?=^\[[A-Za-z]+\][ \t]*\r?$|\Z)",
        text,
        re.DOTALL,
    )
    assert match is not None, f"[{name}] section header not found"
    return match.group(1)


_WINRT_PIN_RE = re.compile(r"^winrt-Windows\.([A-Za-z0-9.]+)==3\.2\.1$")


def _winrt_requirement_modules(text: str) -> set:
    """Maps every exact ``winrt-Windows.<Namespace>==3.2.1`` pin in
    requirements.txt to the ``winrt.windows.<namespace>`` module name it
    installs (e.g. ``winrt-Windows.Foundation.Collections==3.2.1`` ->
    ``winrt.windows.foundation.collections``). Deliberately excludes
    ``winrt-runtime`` (not a ``winrt.windows.*`` namespace import).
    """

    modules = set()
    for line in text.splitlines():
        match = _WINRT_PIN_RE.match(line.strip())
        if match:
            modules.add("winrt.windows." + match.group(1).lower())
    return modules


def _spec_hidden_import_winrt_modules(text: str) -> set:
    tree = ast.parse(text, filename=str(_SPEC_PATH))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "hiddenimports"
            for target in node.targets
        ):
            values = ast.literal_eval(node.value)
            return {value for value in values if value.startswith("winrt.")}
    raise AssertionError("hiddenimports assignment not found in spec")


class CythonCoreBuildContractTests(unittest.TestCase):
    def setUp(self):
        self.text = _CYTHON_PREPARE_PATH.read_text(encoding="utf-8")

    def test_prepare_script_defaults_to_complete_business_inventory(self):
        ast.parse(self.text, filename=str(_CYTHON_PREPARE_PATH))
        self.assertIn('choices=("full", "legacy"), default="full"', self.text)
        self.assertIn('module_sources(RC003_ROOT)', self.text)
        self.assertIn('native-build.json', self.text)

    def test_prepare_script_uses_the_proven_compatibility_directives(self):
        for directive in (
            '"language_level": 3',
            '"annotation_typing": False',
            '"binding": True',
            '"embedsignature": True',
            '"infer_types": False',
            '"always_allow_keywords": True',
        ):
            self.assertIn(directive, self.text)

    def test_prepare_script_builds_in_an_ignored_stage_without_mutating_src(self):
        self.assertIn('STAGE_ROOT = RC003_ROOT / "build" / "cython-stage"', self.text)
        self.assertIn('WORK_ROOT = RC003_ROOT / "build" / "cython-work"', self.text)
        self.assertIn("shutil.copytree(", self.text)
        self.assertIn("source.unlink()", self.text)
        self.assertIn("Path(os.path.commonpath((stage, work)))", self.text)
        self.assertIn("os.chdir(build_root)", self.text)
        self.assertIn("source.relative_to(build_root)", self.text)

    def test_build_tool_versions_are_pinned(self):
        requirements = _REQUIREMENTS_DEV_PATH.read_text(encoding="utf-8")
        self.assertIn("cython==3.2.8", requirements)
        self.assertIn("setuptools==84.1.0", requirements)



class WinRTDependencyClosureContractTests(unittest.TestCase):
    """XRBM-024: deterministic, cross-platform proof that every exact
    ``winrt-Windows.*==3.2.1`` pin in requirements.txt has a matching
    PyInstaller hidden import, and vice versa - so the source-test/
    frozen-build dependency closure this task fixed (Foundation and
    Foundation.Collections missing from both) cannot silently drift apart
    again for any winrt-Windows.* projection, present or future.
    """

    def setUp(self):
        self.requirements_text = _REQUIREMENTS_PATH.read_text(encoding="utf-8")
        self.spec_text = _SPEC_PATH.read_text(encoding="utf-8")

    def test_foundation_and_foundation_collections_are_pinned_at_exact_3_2_1(self):
        self.assertIn("winrt-Windows.Foundation==3.2.1", self.requirements_text)
        self.assertIn(
            "winrt-Windows.Foundation.Collections==3.2.1", self.requirements_text
        )

    def test_requirements_never_pulls_the_broad_all_extra(self):
        # XRBM-024 in-scope item 1: exact base-package pins only, never the
        # "[all]" extra, which would pull in every unrelated namespace those
        # packages' own "all" extras reference (ApplicationModel.Background,
        # Security.Credentials, UI, UI.Popups, Storage, System, Networking,
        # Radios, Rfcomm, ...). Checked against effective (non-comment)
        # content, since this file's own comment legitimately explains the
        # "not [all]" rule in prose.
        self.assertNotIn("[all]", _strip_hash_comments(self.requirements_text))

    def test_spec_declares_hidden_imports_for_foundation_and_foundation_collections(self):
        modules = _spec_hidden_import_winrt_modules(self.spec_text)
        self.assertIn("winrt.windows.foundation", modules)
        self.assertIn("winrt.windows.foundation.collections", modules)

    def test_every_pinned_winrt_windows_package_has_a_matching_hidden_import(self):
        pinned_modules = _winrt_requirement_modules(self.requirements_text)
        hidden_import_modules = _spec_hidden_import_winrt_modules(self.spec_text)
        self.assertTrue(
            pinned_modules, "no winrt-Windows.*==3.2.1 pins found in requirements.txt"
        )
        missing_hidden_imports = pinned_modules - hidden_import_modules
        self.assertEqual(
            missing_hidden_imports,
            set(),
            "requirements.txt pins a winrt-Windows.* projection with no "
            "matching PyInstaller hidden import - the frozen build would "
            "pass source tests and then crash at runtime: "
            f"{sorted(missing_hidden_imports)}",
        )

    def test_every_winrt_hidden_import_has_a_matching_requirements_pin(self):
        pinned_modules = _winrt_requirement_modules(self.requirements_text)
        hidden_import_modules = _spec_hidden_import_winrt_modules(self.spec_text)
        missing_pins = hidden_import_modules - pinned_modules
        self.assertEqual(
            missing_pins,
            set(),
            "PyInstaller hidden-imports a winrt.windows.* module with no "
            "matching requirements.txt pin - the frozen build's runtime "
            "closure is undocumented/unpinned: "
            f"{sorted(missing_pins)}",
        )


class PyInstallerSpecTests(unittest.TestCase):
    def test_spec_is_valid_python(self):
        text = _SPEC_PATH.read_text(encoding="utf-8")
        ast.parse(text, filename=str(_SPEC_PATH))  # raises SyntaxError on failure

    def test_qt_pruning_removes_optional_modules_and_keeps_settings_dependencies(self):
        tree = ast.parse(_SPEC_PATH.read_text(encoding="utf-8"))
        names = {
            "_UNUSED_QML_MODULES", "_UNUSED_QT_RUNTIME_STEMS",
            "_UNUSED_QT_STYLES", "_UNUSED_QT_ENTRY_PLUGINS",
            "_is_unused_qml_module", "_is_unused_qt_runtime",
        }
        nodes = [
            node for node in tree.body
            if (isinstance(node, ast.FunctionDef) and node.name in names)
            or (isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in names
                for target in node.targets
            ))
        ]
        namespace = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(_SPEC_PATH), "exec"), namespace)

        def removed(path):
            entry = ("PySide6/" + path, "unused", "DATA")
            return namespace["_is_unused_qml_module"](entry) or namespace["_is_unused_qt_runtime"](entry)

        for path in (
            "qml/QtMultimedia/qmldir", "qml/QtWebView/qmldir",
            "qml/QtQml/StateMachine/qmldir", "qml/Qt/labs/settings/qmldir",
            "Qt6Multimedia.dll", "Qt6SpatialAudio.dll", "Qt6StateMachine.dll",
            "Qt6WebViewQuick.dll", "Qt6LabsStyleKitImpl.dll",
            "Qt6QuickControls2MaterialStyleImpl.dll",
            "plugins/qmltooling/qmldbg_debugger.dll",
            "plugins/multimedia/windowsmediaplugin.dll", "translations/qtbase_zh_CN.qm",
        ):
            with self.subTest(removed=path):
                self.assertTrue(removed(path))
        for path in (
            "qml/QtQuick/Controls/FluentWinUI3/qmldir",
            "qml/QtQuick/Controls/Fusion/qmldir", "qml/QtQuick/Controls/Basic/qmldir",
            "qml/QtQuick/Dialogs/qmldir", "qml/QtQml/Models/qmldir",
            "qml/Qt/labs/platform/qmldir", "qml/Qt/labs/platform/plugin.dll",
            "Qt6LabsPlatform.dll", "Qt6QuickControls2FluentWinUI3StyleImpl.dll",
            "Qt6QuickControls2FusionStyleImpl.dll", "Qt6Widgets.dll", "Qt6Svg.dll",
            "Qt6OpenGL.dll", "opengl32sw.dll", "plugins/imageformats/qsvg.dll",
        ):
            with self.subTest(retained=path):
                self.assertFalse(removed(path))

    def test_spec_requires_and_bundles_the_shared_version_file(self):
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        self.assertTrue(_VERSION_PATH.is_file())
        self.assertRegex(
            _VERSION_PATH.read_text(encoding="ascii").strip(),
            r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$",
        )
        self.assertIn('VERSION_FILE = SRC_ROOT / "motedeck" / "VERSION"', text)
        self.assertIn('datas.append((str(VERSION_FILE), "motedeck"))', text)

    def test_spec_excludes_other_device_bridges(self):
        text = _SPEC_PATH.read_text(encoding="utf-8")
        self.assertIn("bridges.t1", text)
        self.assertIn("bridges.hanvon", text)

    def test_spec_requires_and_reverifies_the_pinned_frida_archive(self):
        # The archive is never stored in source control, but every frozen
        # build must fail closed unless the explicit fetch step supplied the
        # runtime module's exact pinned filename and hash.
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8")).lower()
        self.assertIn("frida_assets", text)
        self.assertIn("gadget_archive_name", text)
        self.assertIn("gadget_archive_sha256", text)
        self.assertIn("sha256_file", text)
        self.assertIn("raise systemexit", text)
        self.assertNotIn('glob("*.xz")', text)
        self.assertNotIn("frida-gadget-17.15.3-windows-x86_64.dll.xz", text)

    def test_spec_builds_a_self_contained_narrow_hid_helper(self):
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        helper_analysis = text[
            text.index("helper_a = Analysis(") : text.index("helper_pyz = PYZ(")
        ]
        self.assertTrue(_HID_HELPER_LAUNCHER_PATH.is_file())
        self.assertIn('SRC_ROOT / "hid_helper_launcher.py"', text)
        self.assertIn('HID_HELPER_NAME = "RemoteMicRC003HidHelper"', text)
        self.assertIn("WINDOWS_RUNTIME_DIRECTORY_NAME", text)
        self.assertIn("Path(WINDOWS_RUNTIME_DIRECTORY_NAME)", text)
        self.assertIn("helper_a = Analysis(", text)
        self.assertIn("helper_pyz = PYZ(", text)
        self.assertIn("helper_exe = EXE(", text)
        self.assertIn("helper_a.binaries", text)
        self.assertIn("helper_a.datas", text)
        self.assertIn('(str(VERSION_FILE), "motedeck")', helper_analysis)
        self.assertIn('"motedeck/frida_assets"', helper_analysis)
        self.assertIn('"motedeck.hid_elevation_windows"', helper_analysis)
        self.assertIn('"html"', helper_analysis)
        self.assertIn('"xml.etree.ElementTree"', helper_analysis)
        self.assertIn('"motedeck.frida_hid_tap_injector"', helper_analysis)
        self.assertIn('"comtypes"', helper_analysis)
        self.assertIn('"comtypes.client"', helper_analysis)
        self.assertIn("excludes=list(HELPER_EXCLUDES)", helper_analysis)
        inventory_text = (
            _RC003_ROOT / "build" / "native_inventory.py"
        ).read_text(encoding="utf-8")
        self.assertIn("HELPER_EXCLUDES", text)
        self.assertIn('"PySide6"', inventory_text)
        self.assertIn('"motedeck.qt_settings_app"', inventory_text)
        self.assertIn(
            '(str(HID_HELPER_RELATIVE_PATH), helper_exe.name, "EXECUTABLE")',
            text,
        )
        self.assertIn("*helper_exe.dependencies", text)
        self.assertNotIn("\n    helper_exe,\n", text)

    def test_spec_derives_unicode_name_layout_and_version_resources(self):
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        self.assertIn("product_identity.windows_executable_name(APP_VERSION)", text)
        self.assertIn("product_identity.windows_executable_stem(APP_VERSION)", text)
        self.assertIn("contents_directory=WINDOWS_RUNTIME_DIRECTORY_NAME", text)
        self.assertIn("version=MAIN_VERSION_INFO", text)
        self.assertIn("version=HID_HELPER_VERSION_INFO", text)
        self.assertIn('"FileDescription", metadata["file_description"]', text)
        self.assertIn('"OriginalFilename", metadata["original_filename"]', text)
        self.assertIn('versioninfo.VarStruct("Translation", [2052, 1200])', text)
        self.assertGreaterEqual(text.count('"motedeck.product_identity"'), 2)

    def test_spec_accepts_the_checked_cython_stage_as_its_source_root(self):
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        self.assertIn('os.environ.get("RC003_BUILD_SOURCE_ROOT"', text)
        self.assertIn("Path(source_root_override).resolve()", text)
        self.assertIn("required build source directory is missing", text)
        self.assertIn('"motedeck.hid_helper_consumers"', text)

    def test_main_and_helper_manifests_do_not_require_administrator(self):
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        self.assertGreaterEqual(text.count("uac_admin=False"), 2)
        self.assertNotIn("uac_admin=True", text)

    def test_spec_requires_and_bundles_the_remote_photo(self):
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        self.assertIn('REMOTE_PHOTO = REPO_ROOT / "Resources"', text)
        self.assertIn('if not REMOTE_PHOTO.is_file():', text)
        self.assertIn("raise SystemExit", text)
        self.assertIn(
            'datas.append((str(REMOTE_PHOTO), "Resources"))',
            text,
        )
        self.assertNotIn("if REMOTE_PHOTO.is_file():", text)

    def test_spec_bundles_the_verified_vb_cable_zip_as_data_not_a_binary_dependency(self):
        # XRBM-031: unlike Frida, the pinned VB-CABLE base package IS now
        # bundled - but only as opaque `datas` (an ordinary file PyInstaller
        # copies verbatim), never as a `binaries`/hiddenimports entry that
        # would imply this project links against or executes vendor code at
        # build time. build/fetch-vb-cable.ps1 (a required gate in both
        # build-candidate.ps1 and windows-rc003-ci.yml, run BEFORE this spec)
        # is what actually places the verified file on disk; this spec stays
        # defensive (only bundles it if present), matching the existing
        # photo/qml datas entries.
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        self.assertIn("VBCABLE_Driver_Pack45.zip", text)
        self.assertIn('"vb_cable_bundle"', text)
        self.assertIn("build", text)
        self.assertIn("third_party", text)
        self.assertIn('"motedeck.vb_cable_bundle"', text)
        self.assertIn('"motedeck.windows_diagnostics"', text)

    def test_spec_analyzes_the_standalone_launcher_not_the_package_main(self):
        # XRBM-021: the spec's Analysis() entry script must be
        # src/launcher.py - analyzing src/motedeck/__main__.py directly
        # reproduces the red baseline's relative-import failure the moment
        # the frozen executable runs (see LauncherEntryPointTests below).
        # Checked against effective (non-comment) content, since this
        # file's own comment legitimately explains the "not __main__.py"
        # rule in prose.
        text = _strip_hash_comments(_SPEC_PATH.read_text(encoding="utf-8"))
        self.assertIn('SRC_ROOT / "launcher.py"', text)
        self.assertNotIn('SRC_ROOT / "motedeck" / "__main__.py"', text)

    def test_spec_bundles_the_shared_device_profile_directory_as_data(self):
        text = _SPEC_PATH.read_text(encoding="utf-8")
        self.assertIn('DEVICE_PROFILES_DIR = REPO_ROOT / "device-profiles"', text)
        self.assertIn(
            'datas.append((str(DEVICE_PROFILES_DIR), "device-profiles"))', text
        )

    def test_spec_bundles_navigation_from_the_shared_inventory(self):
        text = _SPEC_PATH.read_text(encoding="utf-8")
        inventory_text = (_RC003_ROOT / "build/native_inventory.py").read_text(encoding="utf-8")
        self.assertIn('tuple(name + ".py" for name in NAVIGATION_MODULES)', text)
        for source_name in (
            "element_navigation_prototype.py",
            "element_navigation_command_windows.py",
            "element_navigation_support.py",
            "element_navigation_windows_host.py",
            "element_targeting_core.py",
            "spatial_navigation_core.py",
        ):
            self.assertIn('"' + source_name.removesuffix(".py") + '"', inventory_text)
        self.assertIn('datas.append((str(source_path), "element_navigation"))', text)
        self.assertIn('navigation_binaries.append((str(matches[0]), "element_navigation"))', text)
        hiddenimports = _spec_hidden_imports(text)
        for module in (
            "motedeck.element_navigation_control_windows",
            "motedeck.element_navigation_runtime",
            "PySide6.QtWidgets",
        ):
            self.assertIn(module, hiddenimports)


class LauncherEntryPointTests(unittest.TestCase):
    """XRBM-021 In-scope item 1/5: structural regression coverage for the
    red baseline recorded in the XRBM-021 task book - an isolated
    PyInstaller 6.21.0 build of the PRE-FIX spec completed, but running the
    produced executable's `--dry-run` exited 1 with "ImportError: attempted
    relative import with no known parent package" from `__main__.py`. These
    tests reproduce that exact failure mode (and its fix) deterministically
    on any platform, without needing an actual PyInstaller build for every
    test run - the real isolated-environment build/`--dry-run` smoke test
    (see XRBM-021's implementation report) is the platform-level
    confirmation on top of this structural one.
    """

    def test_analyzing_the_package_main_directly_reproduces_the_red_failure(self):
        with self.assertRaises(ImportError) as ctx:
            _exec_as_top_level_no_package(
                _PACKAGE_MAIN_PATH, module_name="frozen_entry_simulation"
            )
        self.assertIn("relative import", str(ctx.exception))

    def test_the_standalone_launcher_exists_outside_the_package(self):
        self.assertTrue(_LAUNCHER_PATH.is_file())
        # No parent package: launcher.py must NOT live inside src/motedeck/.
        self.assertNotEqual(_LAUNCHER_PATH.parent.name, "motedeck")

    def test_the_standalone_launcher_uses_only_an_absolute_import(self):
        text = _LAUNCHER_PATH.read_text(encoding="utf-8")
        self.assertIn("from motedeck.__main__ import main", text)
        # No package-relative import token anywhere in the launcher itself.
        for line in text.splitlines():
            stripped = line.strip()
            self.assertFalse(stripped.startswith("from ."))

    def test_the_standalone_launcher_avoids_the_red_failure(self):
        # Exercises the SAME no-parent-package execution context that broke
        # __main__.py above - the launcher's only import is absolute, so it
        # must succeed here too (motedeck is importable via this test
        # suite's own PYTHONPATH=src convention).
        _exec_as_top_level_no_package(
            _LAUNCHER_PATH, module_name="frozen_entry_simulation"
        )  # must not raise

    def test_the_standalone_launcher_still_guards_its_own_execution(self):
        # Structural check that launcher.py only calls main() when actually
        # run as a script (mirroring __main__.py's own guard) - it must not
        # call main() merely by being imported/analyzed.
        text = _LAUNCHER_PATH.read_text(encoding="utf-8")
        self.assertIn('if __name__ == "__main__":', text)


class HidHelperLauncherTests(unittest.TestCase):
    def _load_launcher(self):
        spec = importlib.util.spec_from_file_location(
            "test_hid_helper_launcher",
            _HID_HELPER_LAUNCHER_PATH,
        )
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_import_failure_returns_stable_exit_code(self):
        launcher = self._load_launcher()
        with mock.patch.object(
            launcher,
            "_load_helper_main",
            side_effect=ModuleNotFoundError("missing frozen dependency"),
        ):
            self.assertEqual(launcher.main(), 5)

    def test_unexpected_helper_failure_returns_stable_exit_code(self):
        launcher = self._load_launcher()
        with mock.patch.object(
            launcher,
            "_load_helper_main",
            return_value=mock.Mock(side_effect=RuntimeError("boom")),
        ):
            self.assertEqual(launcher.main(), 5)

    def test_helper_specific_nonzero_exit_code_is_preserved(self):
        launcher = self._load_launcher()
        with mock.patch.object(
            launcher,
            "_load_helper_main",
            return_value=mock.Mock(return_value=12),
        ):
            self.assertEqual(launcher.main(), 12)

    def test_elevated_launcher_never_writes_user_controlled_paths(self):
        text = _HID_HELPER_LAUNCHER_PATH.read_text(encoding="utf-8")
        self.assertNotIn("LOCALAPPDATA", text)
        self.assertNotIn("write_parent_hid_helper_event", text)

        helper_source = (
            _RC003_ROOT / "src" / "motedeck" / "hid_elevation_windows.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("write_parent_hid_helper_event", helper_source)


class InnoSetupScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = _ISS_PATH.read_text(encoding="utf-8")
        self.effective_text = _strip_semicolon_comments(self.text)

    def test_privileges_required_is_lowest(self):
        self.assertIn("PrivilegesRequired=lowest", self.text)

    def test_install_allows_elevation_only_for_the_signed_in_account(self):
        code_section = _iss_section(self.text, "Code")
        setup = code_section.split(
            "function InitializeSetup(): Boolean;", 1
        )[1].split("procedure DeinitializeSetup", 1)[0]
        uninstall = code_section.split(
            "function InitializeUninstall(): Boolean;", 1
        )[1].split("procedure DeinitializeUninstall", 1)[0]

        self.assertIn("if ShellIsUserAnAdmin() then", setup)
        self.assertIn("ReadConsoleSessionAccountName()", setup)
        self.assertIn("SameText(ElevatedAccount, DesktopAccount)", setup)
        self.assertIn("Result := False", setup)

        # 卸载一律放行：关闭 UAC 或内置 Administrator 登录时进程天然是提权
        # 上下文，再拦就会让用户装得上却卸不掉。
        self.assertNotIn("ShellIsUserAnAdmin()", uninstall)
        self.assertNotIn("不能以管理员身份运行卸载程序", uninstall)

    def test_installer_maintenance_mutex_is_visible_across_sessions(self):
        code_section = _iss_section(self.text, "Code")
        self.assertIn(
            "InstallerMaintenanceMutexName = "
            "'Global\\RemoteMicRC003_InstallerMaintenance'",
            code_section,
        )
        self.assertIn(
            "CreateMutex(\n    0,\n    False,\n    InstallerMaintenanceMutexName",
            code_section,
        )

    def test_installer_delegates_hid_maintenance_to_the_normal_application(self):
        code_section = _iss_section(self.text, "Code")
        self.assertIn("ShellExec(", code_section)
        self.assertIn("'runas'", code_section)
        self.assertIn("RunApplicationMaintenance", code_section)
        self.assertIn("'--install-hid-helper'", code_section)
        self.assertIn("'--uninstall-hid-helper'", code_section)
        self.assertNotIn("RunHidHelper", code_section)
        self.assertNotIn("'--install-task'", code_section)
        self.assertNotIn("'--uninstall-task'", code_section)
        self.assertIn("StopNeedsElevationExitCode = 10", code_section)
        self.assertIn("StopUnsafeToContinueExitCode = 20", code_section)
        self.assertIn("StopProbeFailedExitCode = 21", code_section)
        self.assertIn("StopUserActionRequiredExitCode = 22", code_section)
        self.assertIn("RunStopApplication(StopScript, True", code_section)
        self.assertIn("-ElevatedRetry", code_section)
        self.assertNotIn("--pid", code_section)
        self.assertNotIn("PrivilegesRequired=admin", self.effective_text)

    def test_installer_hides_the_internal_helper_and_removes_the_old_root_copy(self):
        code_section = _iss_section(self.text, "Code")
        self.assertIn("ExpandConstant('{app}\\{#AppExeName}')", code_section)
        self.assertIn(
            "UpgradeLegacyHelperPath := ExpandConstant('{app}\\{#HidHelperExeName}')",
            code_section,
        )
        self.assertIn("UpgradeHeldLegacyHelperPath", code_section)
        self.assertNotIn("[InstallDelete]", self.text)

    def test_install_failure_keeps_a_concise_in_app_retry_path(self):
        code_section = _iss_section(self.text, "Code")
        self.assertIn("CurStepChanged", code_section)
        self.assertIn("ssPostInstall", code_section)
        self.assertIn("管理员按键组件未启用", code_section)
        self.assertIn("修复权限", code_section)
        self.assertIn("WizardForm.FinishedLabel.Caption", code_section)

    def test_standard_account_gets_one_direct_message_without_a_useless_uac_prompt(self):
        code_section = _iss_section(self.text, "Code")
        self.assertIn("HidHelperAccountUnsupportedExitCode = 25", code_section)
        branch = code_section.split(
            "if ResultCode = HidHelperAccountUnsupportedExitCode then", 1
        )[1].split("else", 1)[0]
        self.assertIn("当前 Windows 账号不是管理员", branch)
        self.assertIn("临时输入另一个管理员账号无效", branch)
        self.assertNotIn("ShellExec", branch)

    def test_uninstall_blocks_before_file_removal_if_helper_cleanup_fails(self):
        code_section = _iss_section(self.text, "Code")
        initialize = code_section.split(
            "function InitializeUninstall(): Boolean", 1
        )[1].split("procedure CurUninstallStepChanged", 1)[0]
        self.assertIn("RunApplicationMaintenance('--uninstall-hid-helper'", initialize)
        self.assertIn("Result := False", initialize)
        self.assertIn("管理员按键组件未能移除", initialize)
        unsupported = initialize.split(
            "if ResultCode = HidHelperAccountUnsupportedExitCode then", 1
        )[1].split("else", 1)[0]
        self.assertIn("请登录原管理员账号后重试", unsupported)
        self.assertIn("临时输入另一个管理员账号无效", unsupported)

    def test_no_autostart_shortcut_or_task(self):
        self.assertNotIn("userstartup", self.effective_text.lower())
        self.assertNotIn("Tasks: \"startup\"", self.effective_text)

    def test_installer_uses_the_shared_application_icon(self):
        self.assertIn(
            r"SetupIconFile=..\src\motedeck\assets\icons\remote-mic.ico",
            self.text,
        )

    def test_installer_does_not_offer_or_install_readme(self):
        files_section = _iss_section(self.text, "Files")
        self.assertNotIn("readme-rc003.txt", files_section)
        self.assertNotIn("isreadme", files_section.lower())

    def test_no_vbcable_reference(self):
        # This installer SCRIPT's own directives never mention VB-CABLE at
        # all (checked against the effective, comment-stripped text) - it
        # never installs/configures/removes it, during install or
        # uninstall. The header COMMENT block (not checked by this
        # assertion) legitimately documents, in prose, that the bundled
        # APPLICATION carries it as optional data - see
        # test_header_comment_discloses_bundled_driver_helper_honestly
        # below for that.
        lower = self.effective_text.lower()
        self.assertNotIn("vbcable", lower)
        self.assertNotIn("vb-cable", lower)

    def test_header_comment_discloses_bundled_driver_helper_honestly(self):
        # XRBM-031 RETRY 1 item 5: the header comment previously claimed
        # "No VB-CABLE ... is installed, configured, or referenced" - false,
        # since the frozen application it packages DOES bundle the official
        # VB-CABLE package as data and can launch its setup UI from the
        # diagnostics page. The corrected comment must instead state
        # precisely what stays true (this installer script itself never
        # runs/removes the driver, never elevates) without denying the
        # bundled/launchable reality.
        self.assertIn("vb-cable", self.text.lower())
        self.assertIn("检查与修复", self.text)
        self.assertIn("UAC", self.text)
        self.assertNotIn(
            "no vb-cable or any other driver package is installed, configured, or",
            self.text.lower(),
        )

    def test_install_dir_uses_open_voice_bridge_namespace(self):
        self.assertIn(r"{localappdata}\RemoteMic\{#AppFolder}", self.text)

    def test_app_name_has_no_forbidden_branding(self):
        self.assertNotIn("2655", self.text)
        self.assertNotIn("T1RemoteBridge", self.text)
        self.assertNotIn("V60PenBridge", self.text)

    def test_uninstall_initialization_stops_the_app_before_removing_files(self):
        code_section = _iss_section(self.text, "Code")
        self.assertIn("function InitializeUninstall(): Boolean", code_section)
        self.assertIn("stop-app.ps1", code_section)
        self.assertIn("Result := False", code_section)
        self.assertNotIn("[UninstallRun]", self.text)

    def test_upgrade_aborts_when_the_old_process_cannot_be_confirmed_stopped(self):
        code_section = _iss_section(self.text, "Code")
        stop_helper = code_section.split(
            "function StopApplicationForInstall(const StopScript: String;", 1
        )[1].split("function RunApplicationMaintenance", 1)[0]
        prepare = code_section.split(
            "function PrepareToInstall(var NeedsRestart: Boolean): String;", 1
        )[1].split("procedure CurStepChanged", 1)[0]

        self.assertIn("Started := RunStopApplication(StopScript, False", stop_helper)
        self.assertIn("if not Started then", stop_helper)
        self.assertIn("if ResultCode = 0 then", stop_helper)
        self.assertIn("Result := False", stop_helper)
        self.assertEqual(prepare.count("if not StopApplicationForInstall"), 2)
        self.assertIn("安装没有覆盖任何程序文件", code_section)
        self.assertIn("旧版仍需您确认退出", code_section)
        self.assertIn("请处理旧版窗口并完全退出后重试", code_section)

    def test_upgrade_quarantines_and_recovers_the_complete_old_runtime(self):
        code_section = _iss_section(self.text, "Code")
        prepare = code_section.split(
            "function PrepareToInstall(var NeedsRestart: Boolean): String;", 1
        )[1].split("procedure CurStepChanged", 1)[0]
        post_install = code_section.split(
            "procedure CurStepChanged(CurStep: TSetupStep);", 1
        )[1].split("procedure CurPageChanged", 1)[0]

        self.assertIn("QuarantineExistingApplication", prepare)
        self.assertIn(
            "RenameFile(UpgradeApplicationPath, UpgradeHeldApplicationPath)",
            code_section,
        )
        self.assertIn(
            "RenameFile(UpgradeInternalPath, UpgradeHeldInternalPath)",
            code_section,
        )
        self.assertIn("RestoreHeldRuntime", code_section)
        self.assertIn("RecoverUpgradeRuntimeQuarantine", code_section)
        first_stop = prepare.index("if not StopApplicationForInstall")
        quarantine = prepare.index("if not QuarantineExistingApplication")
        second_stop = prepare.index("if not StopApplicationForInstall", first_stop + 1)
        self.assertLess(
            first_stop,
            second_stop,
        )
        self.assertLess(second_stop, quarantine)
        self.assertNotIn("RecoverUpgradeRuntimeQuarantine", prepare[:quarantine])
        self.assertIn("ValidateInstalledApplication", post_install)
        self.assertIn("CommitUpgradeRuntimeQuarantine", post_install)
        self.assertIn("InstallFilesCompleted := True", post_install)

    def test_committed_upgrade_is_only_cleaned_and_never_rolled_back(self):
        code_section = _iss_section(self.text, "Code")
        normalize = code_section.split(
            "function NormalizePreviousUpgradeRuntime", 1
        )[1].split("function QuarantineExistingApplication", 1)[0]
        committed = normalize.split(
            "if RuntimeState = UpgradeStateCommitted then", 1
        )[1].split(
            "if RuntimeState = UpgradeStateRestoring then",
            1,
        )[0]
        recover = code_section.split(
            "function RecoverUpgradeRuntimeQuarantine", 1
        )[1].split("procedure DeleteObsoleteShortcuts", 1)[0]
        recover_committed = recover.split(
            "if RuntimeState = UpgradeStateCommitted then", 1
        )[1].split("if not DirExists(UpgradeRuntimeHoldPath) then", 1)[0]

        self.assertIn("DeleteDirectoryWithRetries(UpgradeRuntimeHoldPath)", committed)
        self.assertIn("DeleteUpgradeRuntimeStateAfterCleanup", committed)
        self.assertNotIn("RestoreHeldRuntime", committed)
        self.assertIn("FinishUpgradeRuntimeQuarantine", recover_committed)
        self.assertNotIn("RestoreHeldRuntime", recover_committed)

    def test_unknown_upgrade_state_repairs_only_from_verified_runtime_evidence(self):
        code_section = _iss_section(self.text, "Code")
        normalize = code_section.split(
            "function NormalizePreviousUpgradeRuntime", 1
        )[1].split("function QuarantineExistingApplication", 1)[0]
        unknown_normalize = normalize.split(
            "if UpgradeRuntimeQuarantined then", 1
        )[1].split(
            "Result := DeleteDirectoryWithRetries(UpgradeRuntimeHoldPath)", 1
        )[0]
        recover = code_section.split(
            "function RecoverUpgradeRuntimeQuarantine", 1
        )[1].split("procedure DeleteObsoleteShortcuts", 1)[0]
        exact_recovery = recover.split(
            "if RuntimeState = UpgradeStatePreparing then", 1
        )[1]

        current_validation = unknown_normalize.index(
            "ValidateInstalledApplication(ValidationError)"
        )
        committed_state = unknown_normalize.index(
            "WriteUpgradeRuntimeState(UpgradeStateCommitted)"
        )
        held_complete = unknown_normalize.index("if HeldRuntimeIsComplete() then")
        restore = unknown_normalize.index("RestoreHeldRuntime(True)")
        preserve = unknown_normalize.index("Result := False", restore)
        self.assertLess(current_validation, committed_state)
        self.assertLess(committed_state, held_complete)
        self.assertLess(held_complete, restore)
        self.assertLess(restore, preserve)
        self.assertIn("本次未改动文件", unknown_normalize)
        self.assertIn("RuntimeState = UpgradeStateQuarantined", exact_recovery)
        self.assertIn("else\n    Result := False", exact_recovery)

    def test_full_restore_checks_the_backup_before_deleting_the_current_runtime(self):
        code_section = _iss_section(self.text, "Code")
        restore = code_section.split(
            "function RestoreHeldRuntime(RemoveAllCurrent: Boolean): Boolean;", 1
        )[1].split("function ValidateInstalledApplication", 1)[0]

        complete_check = restore.index(
            "if not HeldRuntimeIsComplete() then"
        )
        delete_current = restore.index(
            "if not RemoveCurrentRuntimePayload() then"
        )
        self.assertLess(complete_check, delete_current)
        self.assertIn("current runtime was preserved", restore)

    def test_full_restore_is_resumable_after_only_one_old_component_moves_back(self):
        code_section = _iss_section(self.text, "Code")
        restore = code_section.split(
            "function RestoreHeldRuntime(RemoveAllCurrent: Boolean): Boolean;", 1
        )[1].split("function ValidateInstalledApplication", 1)[0]
        normalize = code_section.split(
            "function NormalizePreviousUpgradeRuntime", 1
        )[1].split("function QuarantineExistingApplication", 1)[0]
        recover = code_section.split(
            "function RecoverUpgradeRuntimeQuarantine", 1
        )[1].split("procedure DeleteObsoleteShortcuts", 1)[0]

        self.assertIn("UpgradeStateRestorePending = 'restore-pending'", code_section)
        self.assertIn("UpgradeStateRestoring = 'restoring'", code_section)
        self.assertIn("RuntimeState <> UpgradeStateRestorePending", restore)
        self.assertIn("RestoringRuntimeIsComplete()", restore)
        self.assertLess(
            restore.index("WriteUpgradeRuntimeState(UpgradeStateRestorePending)"),
            restore.index("RemoveCurrentRuntimePayload()"),
        )
        self.assertLess(
            restore.index("RemoveCurrentRuntimePayload()"),
            restore.index("WriteUpgradeRuntimeState(UpgradeStateRestoring)"),
        )
        self.assertIn("if DirExists(UpgradeHeldInternalPath) then", restore)
        self.assertIn("if FileExists(UpgradeHeldApplicationPath) then", restore)
        self.assertIn("RuntimeState = UpgradeStateRestorePending", normalize)
        self.assertIn("RuntimeState = UpgradeStateRestoring", normalize)
        self.assertIn("RuntimeState = UpgradeStateRestorePending", recover)
        self.assertIn("RuntimeState = UpgradeStateRestoring", recover)

    def test_missing_old_backup_cannot_be_reported_as_a_successful_full_restore(self):
        code_section = _iss_section(self.text, "Code")
        restore = code_section.split(
            "function RestoreHeldRuntime(RemoveAllCurrent: Boolean): Boolean;", 1
        )[1].split("function ValidateInstalledApplication", 1)[0]
        missing_backup = restore.split(
            "if not DirExists(UpgradeRuntimeHoldPath) then", 1
        )[1].split("if RemoveAllCurrent and", 1)[0]

        self.assertIn("if RemoveAllCurrent then", missing_backup)
        self.assertIn("RuntimeState = UpgradeStateRestoring", missing_backup)
        self.assertIn("RuntimeState = UpgradeStatePreparing", missing_backup)
        self.assertIn("CurrentRuntimeIsComplete()", missing_backup)
        self.assertNotIn("Result := True", missing_backup)

    def test_missing_backup_state_is_not_unconditionally_normalized(self):
        code_section = _iss_section(self.text, "Code")
        normalize = code_section.split(
            "function NormalizePreviousUpgradeRuntime", 1
        )[1].split("function QuarantineExistingApplication", 1)[0]
        missing_backup = normalize.split(
            "if not DirExists(UpgradeRuntimeHoldPath) then", 1
        )[1].split("UpgradeRuntimeQuarantined := HeldRuntimeExists()", 1)[0]

        self.assertIn("RuntimeState := ReadUpgradeRuntimeState()", normalize)
        self.assertIn("RuntimeState = UpgradeStateCommitted", missing_backup)
        self.assertIn("RuntimeState = UpgradeStatePreparing", missing_backup)
        self.assertIn("RuntimeState = UpgradeStateRestoring", missing_backup)
        self.assertIn("CurrentRuntimeIsComplete()", missing_backup)
        self.assertIn("Result := False", missing_backup)
        self.assertNotIn("RuntimeState = UpgradeStateQuarantined", missing_backup)

    def test_empty_backup_directory_cannot_hide_an_incomplete_recovery(self):
        code_section = _iss_section(self.text, "Code")
        recover = code_section.split(
            "function RecoverUpgradeRuntimeQuarantine", 1
        )[1].split("procedure DeleteObsoleteShortcuts", 1)[0]
        empty_backup = recover.split(
            "if not UpgradeRuntimeQuarantined then", 1
        )[1].split("if (RuntimeState = UpgradeStateRestorePending)", 1)[0]

        self.assertIn("RuntimeState = UpgradeStatePreparing", empty_backup)
        self.assertIn("RuntimeState = UpgradeStateRestoring", empty_backup)
        self.assertIn("CurrentRuntimeIsComplete()", empty_backup)
        self.assertIn("DeleteDirectoryWithRetries(UpgradeRuntimeHoldPath)", empty_backup)
        self.assertNotIn("RuntimeState = UpgradeStateRestorePending", empty_backup)
        self.assertNotIn("RuntimeState = UpgradeStateQuarantined", empty_backup)

    def test_validation_failure_restores_known_backup_before_any_recovery_reread(self):
        code_section = _iss_section(self.text, "Code")
        failure = code_section.split(
            "procedure RecordInstallValidationFailure", 1
        )[1].split("procedure CurStepChanged", 1)[0]

        previous_branch = failure.split("if InstallHadPreviousRuntime then", 1)[1].split(
            "else", 1
        )[0]
        fresh_install_branch = failure.split("else", 1)[1]
        self.assertIn("RestoreHeldRuntime(True)", previous_branch)
        self.assertNotIn("RemoveCurrentRuntimePayload", previous_branch)
        self.assertNotIn("RecoverUpgradeRuntimeQuarantine", previous_branch)
        self.assertIn("RemoveCurrentRuntimePayload", fresh_install_branch)

    def test_failed_recovery_keeps_runtime_barriers_until_setup_deinitializes(self):
        code_section = _iss_section(self.text, "Code")
        post_install = code_section.split(
            "procedure CurStepChanged(CurStep: TSetupStep);", 1
        )[1].split("procedure CurPageChanged", 1)[0]
        deinitialize = code_section.split(
            "procedure DeinitializeSetup();", 1
        )[1].split("function RunStopApplication", 1)[0]

        self.assertIn(
            "if (not InstallValidationFailed) or InstallRecoverySucceeded then",
            post_install,
        )
        self.assertIn("ReleaseLegacyRuntimeBarriers", deinitialize)
        self.assertIn("ReleaseInstallerMaintenanceMutex", deinitialize)

    def test_setup_deinitialization_only_repairs_files_after_mutation_started(self):
        code_section = _iss_section(self.text, "Code")
        prepare = code_section.split(
            "function PrepareToInstall(var NeedsRestart: Boolean): String;", 1
        )[1].split("procedure RecordInstallValidationFailure", 1)[0]
        deinitialize = code_section.split(
            "procedure DeinitializeSetup();", 1
        )[1].split("function RunStopApplication", 1)[0]

        mutation = prepare.index("UpgradeRuntimeMutationStarted := True")
        quarantine = prepare.index("if not QuarantineExistingApplication")
        second_stop = prepare.index(
            "if not StopApplicationForInstall",
            prepare.index("if not StopApplicationForInstall") + 1,
        )
        self.assertLess(second_stop, mutation)
        self.assertLess(mutation, quarantine)
        self.assertIn("if UpgradeRuntimeMutationStarted then", deinitialize)
        self.assertNotIn("RecoverUpgradeRuntimeQuarantine", deinitialize.split(
            "if UpgradeRuntimeMutationStarted then", 1
        )[0])

    def test_upgrade_state_is_outside_the_backup_and_removed_only_after_cleanup(self):
        code_section = _iss_section(self.text, "Code")
        paths = code_section.split("procedure InitializeUpgradeRuntimePaths", 1)[1].split(
            "function CurrentRuntimeExists", 1
        )[0]
        cleanup = code_section.split(
            "function DeleteUpgradeRuntimeStateAfterCleanup", 1
        )[1].split("function RemoveCurrentRuntimePayload", 1)[0]
        commit = code_section.split(
            "function CommitUpgradeRuntimeQuarantine", 1
        )[1].split("procedure FinishUpgradeRuntimeQuarantine", 1)[0]

        self.assertIn(
            "UpgradeRuntimeHoldPath := ExpandConstant('{app}\\.installing-previous')",
            paths,
        )
        self.assertIn(
            "UpgradeStatePath := ExpandConstant('{app}\\.installing-previous.state')",
            paths,
        )
        self.assertIn("if DirExists(UpgradeRuntimeHoldPath) then", cleanup)
        self.assertLess(
            cleanup.index("if DirExists(UpgradeRuntimeHoldPath) then"),
            cleanup.index("DeleteFileWithRetries(UpgradeStatePath)"),
        )
        self.assertLess(
            commit.index("WriteUpgradeRuntimeState(UpgradeStateCommitted)"),
            commit.index("DeleteDirectoryWithRetries(UpgradeRuntimeHoldPath)"),
        )
        self.assertLess(
            commit.index("DeleteDirectoryWithRetries(UpgradeRuntimeHoldPath)"),
            commit.index("DeleteUpgradeRuntimeStateAfterCleanup"),
        )

    def test_main_executable_is_installed_last_and_verified_before_success(self):
        files_section = _iss_section(self.text, "Files")
        code_section = _iss_section(self.text, "Code")
        post_install = code_section.split(
            "procedure CurStepChanged(CurStep: TSetupStep);", 1
        )[1].split("procedure CurPageChanged", 1)[0]

        wildcard = next(
            line
            for line in files_section.splitlines()
            if 'Source: "{#DistDir}\\*"' in line
        )
        main_executable = next(
            line
            for line in files_section.splitlines()
            if 'Source: "{#DistDir}\\{#AppExeName}"' in line
        )
        self.assertIn('Excludes: "{#AppExeName}"', wildcard)
        self.assertEqual(files_section.strip().splitlines()[-1], main_executable)
        verification = code_section.split(
            "function ValidateInstalledApplication", 1
        )[1].split("function NormalizeLegacyExecutableHold", 1)[0]
        self.assertIn("if not FileExists(UpgradeApplicationPath) then", verification)
        self.assertIn("if not DirExists(UpgradeInternalPath) then", verification)
        self.assertIn("'{#HidHelperExeName}'", verification)
        self.assertIn("'--dry-run'", verification)
        self.assertIn("ResultCode <> 0", verification)
        self.assertLess(
            post_install.index("if not ValidateInstalledApplication"),
            post_install.index("InstallFilesCompleted := True"),
        )
        self.assertIn("Check: ShouldLaunchInstalledApplication", self.text)
        self.assertIn("function GetCustomSetupExitCode", code_section)
        self.assertIn("InstallValidationFailureExitCode", code_section)

    def test_upgrade_blocks_legacy_restarts_until_file_replacement_finishes(self):
        code_section = _iss_section(self.text, "Code")
        prepare = code_section.split(
            "function PrepareToInstall(var NeedsRestart: Boolean): String;", 1
        )[1].split("procedure CurStepChanged", 1)[0]
        post_install = code_section.split(
            "procedure CurStepChanged(CurStep: TSetupStep);", 1
        )[1].split("procedure CurPageChanged", 1)[0]
        deinitialize = code_section.split("procedure DeinitializeSetup();", 1)[1].split(
            "function RunStopApplication", 1
        )[0]

        for name in (
            "Local\\RemoteMicRC003_SettingsInstance",
            "Local\\RemoteMicRC003_BridgeInstance",
            "Local\\RemoteMicRC003_ApplicationHandoff",
        ):
            self.assertIn(name, code_section)
        barriers = code_section.split(
            "function AcquireLegacyRuntimeBarriers", 1
        )[1].split("procedure InitializeUpgradeRuntimePaths", 1)[0]
        self.assertEqual(barriers.count("CreateMutex(0, False"), 3)
        first_stop = prepare.index("if not StopApplicationForInstall")
        barrier = prepare.index("if not AcquireLegacyRuntimeBarriers")
        second_stop = prepare.index("if not StopApplicationForInstall", first_stop + 1)
        quarantine = prepare.index("if not QuarantineExistingApplication")
        self.assertLess(first_stop, barrier)
        self.assertLess(barrier, second_stop)
        self.assertLess(second_stop, quarantine)
        self.assertIn("ReleaseLegacyRuntimeBarriers", post_install)
        self.assertIn("ReleaseLegacyRuntimeBarriers", deinitialize)

    def test_uninstall_stops_then_blocks_legacy_restarts_and_checks_again(self):
        code_section = _iss_section(self.text, "Code")
        uninstall = code_section.split(
            "function InitializeUninstall(): Boolean;", 1
        )[1].split("procedure DeinitializeUninstall", 1)[0]
        deinitialize = code_section.split(
            "procedure DeinitializeUninstall();", 1
        )[1].split("procedure RemoveOwnedLoginStartupValue", 1)[0]

        first_stop = uninstall.index("if not StopApplicationForUninstall")
        barrier = uninstall.index("if not AcquireLegacyRuntimeBarriers")
        second_stop = uninstall.index(
            "if not StopApplicationForUninstall", first_stop + 1
        )
        helper_cleanup = uninstall.index(
            "RunApplicationMaintenance('--uninstall-hid-helper'"
        )
        self.assertLess(first_stop, barrier)
        self.assertLess(barrier, second_stop)
        self.assertLess(second_stop, helper_cleanup)
        self.assertIn("ReleaseLegacyRuntimeBarriers", deinitialize)
        self.assertIn("ReleaseInstallerMaintenanceMutex", deinitialize)

    def test_quarantined_runtime_cleanup_retries_and_uninstall_is_exact(self):
        code_section = _iss_section(self.text, "Code")
        deinitialize = code_section.split("procedure DeinitializeSetup();", 1)[1].split(
            "function RunStopApplication", 1
        )[0]
        uninstall_delete = _strip_semicolon_comments(
            _iss_section(self.text, "UninstallDelete")
        )

        self.assertIn("function DeleteFileWithRetries", code_section)
        self.assertIn("function DeleteDirectoryWithRetries", code_section)
        self.assertIn("FileCleanupAttempts = 5", code_section)
        self.assertIn("FinishUpgradeRuntimeQuarantine", deinitialize)
        self.assertIn(
            'Type: filesandordirs; Name: "{app}\\.installing-previous"',
            uninstall_delete,
        )
        self.assertIn(
            'Type: files; Name: "{app}\\{#AppExeName}.installing-previous"',
            uninstall_delete,
        )
        for user_data in ("config.json", "key_bindings.json", "logs", "captures"):
            self.assertNotIn(user_data, uninstall_delete)

    def test_upgrade_requests_uac_only_for_the_dedicated_elevation_exit_code(self):
        code_section = _iss_section(self.text, "Code")
        stop_helper = code_section.split(
            "function StopApplicationForInstall(const StopScript: String;", 1
        )[1].split("function RunApplicationMaintenance", 1)[0]
        normal_call = stop_helper.index(
            "Started := RunStopApplication(StopScript, False, True, ResultCode);"
        )
        elevation_gate = stop_helper.index(
            "if ResultCode = StopNeedsElevationExitCode then"
        )
        elevated_call = stop_helper.index(
            "Started := RunStopApplication(StopScript, True, True, ResultCode);"
        )
        self.assertLess(normal_call, elevation_gate)
        self.assertLess(elevation_gate, elevated_call)
        self.assertIn("未完成 UAC 确认", stop_helper)
        self.assertIn("需要管理员权限关闭正在以管理员身份运行的旧版", stop_helper)

    @unittest.skipUnless(os.name == "nt", "requires Windows PowerShell 5.1")
    def test_stop_script_parses_in_windows_powershell_5_1(self):
        script = _ISS_PATH.parent / "stop-app.ps1"
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             'if ($PSVersionTable.PSVersion -lt [version]"5.1" -or '
             '$PSVersionTable.PSVersion.Major -ne 5) { exit 2 }; '
             '$tokens=$null; $errors=$null; '
             '[void][System.Management.Automation.Language.Parser]::ParseFile('
             '$env:CLICKPILOT_STOP_SCRIPT, [ref]$tokens, [ref]$errors); '
             'if ($errors.Count) { $errors | Out-String | Write-Output; exit 1 }'],
            env=dict(os.environ, CLICKPILOT_STOP_SCRIPT=str(script)),
            capture_output=True, text=True, errors="replace", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_stop_script_uses_directory_boundary_and_bounded_exit_confirmation(self):
        script = (_ISS_PATH.parent / "stop-app.ps1").read_text(
            encoding="utf-8-sig"
        )
        self.assertIn("[System.IO.Path]::GetFullPath", script)
        self.assertIn("$maintenanceExitTimeoutSeconds = 50", script)
        self.assertIn("$legacyBridgeExitTimeoutSeconds = 10", script)
        self.assertIn("$currentSessionId", script)
        self.assertIn("$exitOtherSessionRunning = 24", script)
        self.assertIn("CreationDate", script)
        self.assertIn("Get-CurrentTargetProcess", script)
        self.assertIn('$targetExecutableName = "RemoteMicRC003.exe"', script)
        self.assertIn("$targetExecutablePath", script)
        self.assertIn("[switch]$BlockOtherLocations", script)
        self.assertIn("$exitOtherLocationRunning = 23", script)
        self.assertNotIn("Resolve-Path -LiteralPath $AppPath", script)
        self.assertIn("$exitUnsafeToContinue = 20", script)
        self.assertIn("[Console]::Error.WriteLine", script)
        self.assertIn("GetWindowThreadProcessId", script)
        self.assertIn("$postError -eq $errorAccessDenied", script)
        process_list_failure = script.split(
            'Write-StopError "$productName process list could not be read."', 1
        )[1].split("}", 1)[0]
        self.assertIn("exit $script:exitProbeFailed", process_list_failure)
        self.assertNotIn("exit $script:exitNeedsElevation", process_list_failure)
        self.assertNotIn("Write-Error", script)

    def test_stop_script_uses_full_exit_and_never_force_stops_a_legacy_shell(self):
        script = (_ISS_PATH.parent / "stop-app.ps1").read_text(
            encoding="utf-8-sig"
        )
        self.assertIn(
            '$v3ExitCapabilityProperty = "RemoteMicRC003.ApplicationExitRequestV3"',
            script,
        )
        self.assertIn(
            '$windowExitCapabilityProperty = '
            '"RemoteMicRC003.ApplicationExitWindowSignalV1"',
            script,
        )
        self.assertIn(
            '$windowExitRequestProperty = '
            '"RemoteMicRC003.ApplicationExitWindowRequestV1"',
            script,
        )
        self.assertIn("function Invoke-WindowFullExit", script)
        self.assertIn("TrySetProcessWindowProperty", script)
        self.assertIn("TryRemoveProcessWindowPropertyValue", script)
        window_exit = script.split("function Invoke-WindowFullExit", 1)[1].split(
            "function Invoke-LegacyV3FullExit", 1
        )[0]
        self.assertIn("finally", window_exit)
        self.assertIn("$script:windowExitRequestProperty", window_exit)
        self.assertIn("[IntPtr]$requestToken", window_exit)
        self.assertIn("function Invoke-LegacyV3FullExit", script)
        self.assertIn('-ArgumentList "--request-exit"', script)
        self.assertIn("-FilePath $Target.ExecutablePath", script)
        legacy_function = script.split("function Invoke-LegacyV3FullExit", 1)[1]
        elevation_guard = legacy_function.index("if ($script:isElevated)")
        external_launch = legacy_function.index("-FilePath $Target.ExecutablePath")
        self.assertLess(elevation_guard, external_launch)
        marker_gate = script.index("if ($windowSignalTargets.Count -eq 1)")
        legacy_bridge = script.index(
            "[RemoteMicInstaller.LegacyShellMethods]::PostMessage"
        )
        self.assertLess(marker_gate, legacy_bridge)
        self.assertIn("legacy bridge did not finish normal cleanup", script)
        self.assertIn("legacy bridge control window was not found", script)
        self.assertIn("legacy bridge restarted during shutdown confirmation", script)
        self.assertIn("Show-LegacyShellWindow", script)
        self.assertIn("FindWindowForProcessAndTitle", script)
        self.assertIn("exit $exitUserActionRequired", script)
        self.assertEqual(script.count("Stop-Process"), 1)
        self.assertIn("Stop-Process -Id $requestProcess.Id", script)
        self.assertNotIn("Stop-Process -Id $target.ProcessId", script)

    def test_stop_script_only_blocks_the_same_installed_path_in_other_sessions(self):
        script = (_ISS_PATH.parent / "stop-app.ps1").read_text(
            encoding="utf-8-sig"
        )
        other_session = script.split(
            "if ([uint32]$process.SessionId -ne $script:currentSessionId)", 1
        )[1].split("continue", 1)[0]

        self.assertIn("if ($matchesTargetPath)", other_session)
        self.assertNotIn("BlockOtherLocations", other_session)

    def test_install_blocks_a_running_portable_copy_but_uninstall_does_not_touch_it(self):
        code_section = _iss_section(self.text, "Code")
        prepare = code_section.split(
            "function PrepareToInstall(var NeedsRestart: Boolean): String;", 1
        )[1].split("procedure CurStepChanged", 1)[0]
        stop_helper = code_section.split(
            "function StopApplicationForInstall(const StopScript: String;", 1
        )[1].split("function StopApplicationForUninstall", 1)[0]
        uninstall_stop_helper = code_section.split(
            "function StopApplicationForUninstall(const StopScript: String): Boolean;",
            1,
        )[1].split("function RunApplicationMaintenance", 1)[0]
        uninstall = code_section.split("function InitializeUninstall(): Boolean;", 1)[1]

        self.assertIn(
            "RunStopApplication(StopScript, False, True, ResultCode)", stop_helper
        )
        self.assertIn(
            "RunStopApplication(StopScript, True, True, ResultCode)", stop_helper
        )
        self.assertEqual(prepare.count("StopApplicationForInstall"), 2)
        self.assertIn("StopOtherLocationRunningExitCode", stop_helper)
        self.assertIn("旧便携版", stop_helper)
        self.assertIn(
            "RunStopApplication(StopScript, False, False, ResultCode)",
            uninstall_stop_helper,
        )
        self.assertNotIn(
            "RunStopApplication(StopScript, True, False, ResultCode)",
            uninstall_stop_helper,
        )
        self.assertIn("正以管理员身份运行", uninstall_stop_helper)
        self.assertEqual(uninstall.count("StopApplicationForUninstall"), 2)

    def test_uninstall_never_elevates_the_user_writable_stop_script(self):
        code_section = _iss_section(self.text, "Code")
        uninstall_stop_helper = code_section.split(
            "function StopApplicationForUninstall(const StopScript: String): Boolean;",
            1,
        )[1].split("function RunApplicationMaintenance", 1)[0]

        self.assertIn(
            "RunStopApplication(StopScript, False, False, ResultCode)",
            uninstall_stop_helper,
        )
        self.assertNotIn("RunStopApplication(StopScript, True", uninstall_stop_helper)
        self.assertNotIn("ShellExec(", uninstall_stop_helper)

    def test_upgrade_marker_and_runtime_cleanup_do_not_delete_user_data(self):
        files_section = _iss_section(self.text, "Files")
        code_section = _iss_section(self.text, "Code")
        uninstall_delete = _strip_semicolon_comments(
            _iss_section(self.text, "UninstallDelete")
        )
        self.assertIn(
            'Source: "application-exit-contract-v1.json"; DestDir: "{app}"',
            files_section,
        )
        self.assertNotIn("[InstallDelete]", self.text)
        self.assertIn("UpgradeInternalPath", code_section)
        self.assertIn("UpgradeHeldInternalPath", code_section)
        for user_data in ("config.json", "key_bindings.json", "logs", "captures"):
            self.assertNotIn(user_data, uninstall_delete)

    def test_uninstall_aborts_when_the_installed_stop_script_is_missing(self):
        code_section = _iss_section(self.text, "Code")
        uninstall = code_section.split(
            "function InitializeUninstall(): Boolean;", 1
        )[1].split("procedure DeinitializeUninstall", 1)[0]
        self.assertIn("if not FileExists(StopScript) then", uninstall)
        missing_branch = uninstall.split(
            "if not FileExists(StopScript) then", 1
        )[1].split("if not StopApplicationForUninstall", 1)[0]
        self.assertIn("Result := False", missing_branch)
        self.assertIn("ReleaseInstallerMaintenanceMutex", missing_branch)

    def test_stop_app_script_is_both_temp_extractable_and_permanently_installed(self):
        # XRBM-022: the round-1 defect was that stop-app.ps1 only had a
        # "dontcopy" [Files] entry (extractable during PrepareToInstall) and
        # was never actually installed to {app} - so uninstall startup and any
        # Stop shortcut referencing "{app}\stop-app.ps1" pointed at a file
        # that never existed on disk after install. Both entries must exist.
        files_section = _iss_section(self.text, "Files")
        self.assertIn(
            'Source: "stop-app.ps1"; DestDir: "{app}"; Flags: ignoreversion',
            files_section,
        )
        self.assertIn(
            'Source: "stop-app.ps1"; DestDir: "{tmp}"; Flags: dontcopy',
            files_section,
        )

    def test_uninstall_and_a_stop_shortcut_both_target_the_installed_copy(self):
        # At least two independent references to the installed (not
        # temp-extracted) copy: InitializeUninstall and an explicit Stop shortcut.
        self.assertGreaterEqual(self.text.count(r"{app}\stop-app.ps1"), 2)

    def test_primary_start_menu_shortcut_opens_settings_not_bridge(self):
        self.assertIn(
            'Name: "{group}\\{#AppName}"; Filename: "{app}\\{#AppExeName}"',
            self.text,
        )
        primary_line = next(
            line
            for line in _iss_section(self.text, "Icons").splitlines()
            if 'Name: "{group}\\{#AppName}";' in line
        )
        self.assertNotIn("--bridge", primary_line)

    def test_desktop_shortcut_opens_settings_not_bridge(self):
        # The single desktop icon launches the shell (which opens the
        # settings window); it must never request bridge mode.
        desktop_line = next(
            line
            for line in _iss_section(self.text, "Icons").splitlines()
            if 'Name: "{userdesktop}\\{#AppName}";' in line
        )
        self.assertIn('Filename: "{app}\\{#AppExeName}"', desktop_line)
        self.assertIn("Tasks: desktopicon", desktop_line)
        self.assertNotIn("--bridge", desktop_line)

    def test_stop_and_uninstall_shortcuts_both_exist(self):
        icons_section = _iss_section(self.text, "Icons")
        self.assertIn("停止 {#AppName}", icons_section)
        self.assertIn("卸载 {#AppName}", icons_section)

    def test_installer_does_not_create_a_second_direct_bridge_shortcut(self):
        self.assertNotIn("启动 {#AppName}", _iss_section(self.text, "Icons"))

    def test_uninstall_removes_only_the_owned_login_startup_value(self):
        code_section = _iss_section(self.text, "Code")
        self.assertIn("CurUninstallStepChanged", code_section)
        self.assertIn("procedure RemoveOwnedLoginStartupValue", code_section)
        ownership_check = code_section.split(
            "procedure RemoveOwnedLoginStartupValue", 1
        )[1].split("procedure CurUninstallStepChanged", 1)[0]
        self.assertIn("RegQueryStringValue", ownership_check)
        self.assertIn(
            "ExpectedCommand := AppExecutable + ' --background'", ownership_check
        )
        self.assertIn(
            "ExpectedQuotedCommand := '\"' + AppExecutable + '\" --background'",
            ownership_check,
        )
        self.assertIn("CompareText(CurrentCommand, ExpectedCommand)", ownership_check)
        self.assertIn(
            "CompareText(CurrentCommand, ExpectedQuotedCommand)", ownership_check
        )
        self.assertIn("RegDeleteValue", ownership_check)
        self.assertIn("RemoteMicRC003", ownership_check)
        self.assertIn(
            r"Software\Microsoft\Windows\CurrentVersion\Run", ownership_check
        )
        uninstall_hook = code_section.split(
            "procedure CurUninstallStepChanged", 1
        )[1]
        self.assertIn("RemoveOwnedLoginStartupValue", uninstall_hook)
        self.assertNotIn("RegDeleteValue", uninstall_hook)

    def test_postinstall_run_opens_settings_and_never_the_bare_no_arg_bridge(self):
        run_section = _iss_section(self.text, "Run")
        self.assertIn("postinstall", run_section)
        self.assertIn("--settings", run_section)
        self.assertIn("立即运行 {#AppName}", run_section)
        self.assertNotIn("unchecked", run_section)
        # The bare (no-argument) form would start bridge mode - BLE/HID/audio
        # - before the user has configured anything. Only one [Run] entry
        # exists in this file, and it must carry --settings.
        self.assertEqual(run_section.count("Filename:"), 1)

    def test_copyright_is_packaged_alongside_license_and_notices(self):
        self.assertIn('DestName: "COPYRIGHT.txt"', self.text)
        self.assertIn('DestName: "THIRD_PARTY_NOTICES.md"', self.text)
        self.assertIn('DestName: "THIRD_PARTY_SOURCE.md"', self.text)
        self.assertIn('DestName: "ASSET_LICENSES.md"', self.text)
        self.assertIn('DestDir: "{app}\\THIRD_PARTY_LICENSES"', self.text)
        self.assertIn('DestName: "LICENSE.txt"', self.text)


class BuildProvenanceScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = _BUILD_PROVENANCE_PATH.read_text(encoding="utf-8")

    def test_fingerprint_covers_runtime_tests_and_build_contract(self):
        self.assertIn('$sourceRoot = Join-Path $RC003Root "src"', self.text)
        self.assertIn('$testsRoot = Join-Path $RC003Root "tests"', self.text)
        for required in (
            r"build\build-candidate.ps1",
            r"build\package-local-test.ps1",
            r"build\build-provenance.ps1",
            r"build\product-presentation.py",
            r"build\check-public-boundary.ps1",
            r"build\check-release-readiness.py",
            r"build\check-third-party-notices.py",
            r"build\prepare-cython-core.py",
            r"build\fetch-frida-gadget.ps1",
            r"build\fetch-vb-cable.ps1",
            r"build\stop-dev.ps1",
            r"build\RemoteMicRC003.spec",
            r"build\wetype_probe\build-probe.ps1",
            r"build\wetype_probe\AudioProbe.cs",
            r"build\wetype_probe\MicBridge.cs",
            r"build\wetype_probe\Profiles.cs",
            r"ATTRIBUTION.md",
            r'Join-Path $RC003Root "README.md"',
            r"ASSET_LICENSES.md",
            r"COPYRIGHT.md",
            r"LICENSE.md",
            r'Join-Path $RepoRoot "README.md"',
            r"Resources\RC003-remote-photo.png",
            r"THIRD_PARTY_NOTICES.md",
            r"THIRD_PARTY_SOURCE.md",
            r".github\workflows\windows-rc003-ci.yml",
        ):
            self.assertIn(required, self.text)
        self.assertIn('$installerRoot = Join-Path $RC003Root "installer"', self.text)
        self.assertIn(
            '$thirdPartyLicensesRoot = Join-Path $RepoRoot "THIRD_PARTY_LICENSES"',
            self.text,
        )

    def test_hidden_files_are_part_of_source_and_artifact_state(self):
        recursive_enumerations = re.findall(
            r"Get-ChildItem[^\r\n]+-File[^\r\n]+-Recurse[^\r\n]*",
            self.text,
        )
        self.assertGreaterEqual(len(recursive_enumerations), 3)
        for enumeration in recursive_enumerations:
            self.assertIn("-Force", enumeration)

    def test_each_file_hash_and_length_come_from_one_locked_stream(self):
        self.assertIn("[System.IO.File]::Open(", self.text)
        self.assertIn("[System.IO.FileShare]::Read", self.text)
        self.assertIn("$length = $stream.Length", self.text)
        self.assertIn("$sha256.ComputeHash($stream)", self.text)
        self.assertNotIn("$($file.Length)", self.text)

    def test_build_gate_is_path_scoped_nonblocking_and_abandonment_safe(self):
        self.assertIn("function Enter-RC003BuildGate", self.text)
        self.assertIn("Get-RC003BuildGateName -RC003Root $RC003Root", self.text)
        self.assertIn('return "Global\\RemoteMicRC003_BuildGate_', self.text)
        self.assertIn("$mutex.WaitOne(0)", self.text)
        self.assertIn("System.Threading.AbandonedMutexException", self.text)
        self.assertIn("another RC003 build or package operation is already running", self.text)
        self.assertIn("function Exit-RC003BuildGate", self.text)

    def test_manifest_recomputes_source_and_artifact_before_accepting(self):
        self.assertIn("Get-RC003BuildInputState", self.text)
        self.assertIn("Get-RC003ArtifactState", self.text)
        self.assertIn("build inputs changed before the source fingerprint was written", self.text)
        self.assertIn("packaged files changed after the last complete build", self.text)
        self.assertIn("main executable hash changed", self.text)
        self.assertIn("HID helper hash changed", self.text)

    @unittest.skipUnless(
        os.name == "nt" and shutil.which("powershell"),
        "requires Windows PowerShell",
    )
    def test_runtime_rejects_same_version_source_change_and_counts_hidden_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            repo_root = Path(temporary_directory) / "repo"
            rc003_root = repo_root / "apps" / "windows" / "rc003"
            source_file = rc003_root / "src" / "motedeck" / "app.py"
            remote_photo = repo_root / "Resources" / "RC003-remote-photo.png"
            fixture_files = {
                source_file: "alpha",
                rc003_root / "src" / "motedeck" / "VERSION": "0.0.1-test\n",
                rc003_root / "tests" / "test_sample.py": "VALUE = 1\n",
                rc003_root / "build" / "build-candidate.ps1": "fixture\n",
                rc003_root / "build" / "package-local-test.ps1": "fixture\n",
                rc003_root / "build" / "package-installer.ps1": "fixture\n",
                rc003_root / "build" / "portable-layout.ps1": "fixture\n",
                rc003_root / "build" / "build-provenance.ps1": "fixture\n",
                rc003_root / "build" / "product-presentation.py": "fixture\n",
                rc003_root / "build" / "check-public-boundary.ps1": "fixture\n",
                rc003_root / "build" / "check-release-readiness.py": "fixture\n",
                rc003_root / "build" / "check-third-party-notices.py": "fixture\n",
                rc003_root / "build" / "prepare-cython-core.py": "fixture\n",
                rc003_root / "build" / "native_inventory.py": "fixture\n",
                rc003_root / "build" / "check_native.py": "fixture\n",
                rc003_root / "build" / "fetch-frida-gadget.ps1": "fixture\n",
                rc003_root / "build" / "fetch-interception.ps1": "fixture\n",
                rc003_root / "build" / "fetch-winuhid.ps1": "fixture\n",
                rc003_root / "build" / "fetch-vb-cable.ps1": "fixture\n",
                rc003_root / "build" / "stop-dev.ps1": "fixture\n",
                rc003_root / "build" / "RemoteMicRC003.spec": "fixture\n",
                rc003_root / "build" / "generate-app-icon.py": "fixture\n",
                rc003_root / "build" / "third_party" / "VBCABLE_Driver_Pack45.zip": b"zip",
                rc003_root / "build" / "third_party" / "interception" / "interception.dll": b"dll",
                rc003_root
                / "build"
                / "third_party"
                / "interception"
                / "install-interception.exe": b"exe",
                rc003_root / "build" / "third_party" / "winuhid" / "WinUHid.dll": b"dll",
                rc003_root / "src" / "motedeck" / "scripts" / "install-winuhid.ps1": "fixture\n",
                rc003_root / "requirements.txt": "fixture\n",
                rc003_root / "requirements-dev.txt": "fixture\n",
                rc003_root / "pyproject.toml": "fixture\n",
                rc003_root / "ATTRIBUTION.md": "fixture\n",
                rc003_root / "README.md": "fixture\n",
                rc003_root / "installer" / "application-exit-contract-v1.json": "{}\n",
                rc003_root / "installer" / "readme-portable-rc003.txt": "fixture\n",
                rc003_root / "installer" / "readme-rc003.txt": "fixture\n",
                rc003_root / "installer" / "RemoteMicRC003Setup.iss": "fixture\n",
                rc003_root / "installer" / "stop-app.ps1": "fixture\n",
                repo_root / ".github" / "workflows" / "windows-rc003-ci.yml": "fixture\n",
                repo_root / "README.md": "fixture\n",
                repo_root / "Resources" / "RC003-remote-photo.png": b"png",
                repo_root / "Resources" / "Chromecast-remote-photo.png": b"png",
                repo_root / "ASSET_LICENSES.md": "fixture\n",
                repo_root / "COPYRIGHT.md": "fixture\n",
                repo_root / "LICENSE.md": "fixture\n",
                repo_root / "THIRD_PARTY_NOTICES.md": "fixture\n",
                repo_root / "THIRD_PARTY_SOURCE.md": "fixture\n",
                repo_root / "THIRD_PARTY_LICENSES" / "sample.txt": "fixture\n",
                repo_root / "device-profiles" / "rc003.json": "{}\n",
            }
            for name in ("build-probe.ps1", "AudioProbe.cs", "MicBridge.cs", "Profiles.cs"):
                fixture_files[rc003_root / "build" / "wetype_probe" / name] = "fixture\n"
            for script_name in (
                "element_navigation_prototype.py",
                "element_navigation_command_windows.py",
                "element_navigation_support.py",
                "element_navigation_windows_host.py",
                "element_targeting_core.py",
                "spatial_navigation_core.py",
            ):
                fixture_files[rc003_root / "scripts" / script_name] = "fixture\n"
            for path, content in fixture_files.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(content, bytes):
                    path.write_bytes(content)
                else:
                    path.write_text(content, encoding="utf-8")

            build_root = rc003_root / "dist" / "RemoteMicRC003"
            built_files = {
                build_root / "MoteDeck 0.0.1-test.exe": b"main",
                build_root / "app" / "RemoteMicRC003HidHelper.exe": b"helper",
                build_root / "app" / "motedeck" / "VERSION": b"0.0.1-test\n",
                build_root / "app" / "hidden.dat": b"hidden",
            }
            for path, content in built_files.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)

            environment = os.environ.copy()
            environment.update(
                {
                    "RC003_PROVENANCE_SCRIPT": str(_BUILD_PROVENANCE_PATH),
                    "RC003_FIXTURE_ROOT": str(rc003_root),
                    "RC003_FIXTURE_REPO": str(repo_root),
                    "RC003_FIXTURE_BUILD": str(build_root),
                    "RC003_FIXTURE_SOURCE": str(source_file),
                    "RC003_FIXTURE_REMOTE_PHOTO": str(remote_photo),
                    "RC003_FIXTURE_HIDDEN": str(build_root / "app" / "hidden.dat"),
                    "RC003_FIXTURE_PRESENTATION": json.dumps(
                        {
                            "schema_version": 1,
                            "version": "0.0.1-test",
                            "presentation_label": "MoteDeck 0.0.1-test",
                            "main_executable_name": "MoteDeck 0.0.1-test.exe",
                            "main_executable_stem": "MoteDeck 0.0.1-test",
                            "portable_folder_name": "MoteDeck 0.0.1-test",
                            "runtime_directory_name": "app",
                            "documentation_directory_name": "docs",
                            "portable_readme_name": "README.txt",
                            "hid_helper_executable_name": "RemoteMicRC003HidHelper.exe",
                            "hid_helper_file_description": "MoteDeck 权限助手",
                            "main_file_description": "MoteDeck 0.0.1-test",
                            "product_name": "MoteDeck",
                            "main_original_filename": "MoteDeck 0.0.1-test.exe",
                            "helper_original_filename": "RemoteMicRC003HidHelper.exe",
                        },
                        ensure_ascii=True,
                        separators=(",", ":"),
                    ),
                    "RC003_FIXTURE_RESULT": str(
                        Path(temporary_directory) / "powershell-result.txt"
                    ),
                }
            )
            command = r"""
trap {
    [System.IO.File]::WriteAllText(
        $env:RC003_FIXTURE_RESULT,
        $_.Exception.ToString()
    )
    exit 1
}
$ErrorActionPreference = 'Stop'
. $env:RC003_PROVENANCE_SCRIPT
function Get-RC003ProductPresentation {
    param(
        [string]$RC003Root,
        [string]$PythonExecutable = ""
    )
    return ($env:RC003_FIXTURE_PRESENTATION | ConvertFrom-Json)
}
[System.IO.File]::SetAttributes(
    $env:RC003_FIXTURE_HIDDEN,
    [System.IO.FileAttributes]::Hidden
)
$inputState = Get-RC003BuildInputState `
    -RC003Root $env:RC003_FIXTURE_ROOT `
    -RepoRoot $env:RC003_FIXTURE_REPO
$artifactState = Get-RC003ArtifactState -BuildRoot $env:RC003_FIXTURE_BUILD
if ($artifactState.FileCount -ne 4) {
    throw "hidden artifact was omitted: $($artifactState.FileCount)"
}
Write-RC003BuildProvenance `
    -RC003Root $env:RC003_FIXTURE_ROOT `
    -RepoRoot $env:RC003_FIXTURE_REPO `
    -BuildRoot $env:RC003_FIXTURE_BUILD `
    -InputState $inputState `
    -ExecutableMetadataVerified | Out-Null
Assert-RC003BuildProvenance `
    -RC003Root $env:RC003_FIXTURE_ROOT `
    -RepoRoot $env:RC003_FIXTURE_REPO `
    -BuildRoot $env:RC003_FIXTURE_BUILD | Out-Null
[System.IO.File]::WriteAllText($env:RC003_FIXTURE_REMOTE_PHOTO, 'changed-photo')
try {
    Assert-RC003BuildProvenance `
        -RC003Root $env:RC003_FIXTURE_ROOT `
        -RepoRoot $env:RC003_FIXTURE_REPO `
        -BuildRoot $env:RC003_FIXTURE_BUILD | Out-Null
    throw 'stale remote photo was accepted'
} catch {
    if ($_.Exception.Message -eq 'stale remote photo was accepted') {
        throw
    }
    if ($_.Exception.Message -notmatch 'build inputs changed') {
        throw
    }
}
$changedInputState = Get-RC003BuildInputState `
    -RC003Root $env:RC003_FIXTURE_ROOT `
    -RepoRoot $env:RC003_FIXTURE_REPO
Write-RC003BuildProvenance `
    -RC003Root $env:RC003_FIXTURE_ROOT `
    -RepoRoot $env:RC003_FIXTURE_REPO `
    -BuildRoot $env:RC003_FIXTURE_BUILD `
    -InputState $changedInputState `
    -ExecutableMetadataVerified | Out-Null
[System.IO.File]::WriteAllText($env:RC003_FIXTURE_SOURCE, 'bravo')
try {
    Assert-RC003BuildProvenance `
        -RC003Root $env:RC003_FIXTURE_ROOT `
        -RepoRoot $env:RC003_FIXTURE_REPO `
        -BuildRoot $env:RC003_FIXTURE_BUILD | Out-Null
    throw 'stale source was accepted'
} catch {
    if ($_.Exception.Message -eq 'stale source was accepted') {
        throw
    }
    if ($_.Exception.Message -notmatch 'build inputs changed') {
        throw
    }
}
[System.IO.File]::WriteAllText($env:RC003_FIXTURE_RESULT, 'ok')
"""
            result = subprocess.run(
                [
                    shutil.which("powershell"),
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    command,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
                timeout=30,
                check=False,
            )
            self.assertEqual(
                result.returncode,
                0,
                "PowerShell provenance fixture failed:\n"
                + result.stdout
                + "\n"
                + result.stderr
                + "\n"
                + (
                    Path(environment["RC003_FIXTURE_RESULT"]).read_text(
                        encoding="utf-8",
                        errors="replace",
                    )
                    if Path(environment["RC003_FIXTURE_RESULT"]).exists()
                    else "no PowerShell result file"
                ),
            )


@unittest.skipUnless(
    os.name == "nt" and shutil.which("powershell"),
    "requires Windows PowerShell",
)
class WindowsPowerShellBuildContractTests(unittest.TestCase):
    _presentation = {
        "schema_version": 1,
        "version": "0.0.1-test",
        "presentation_label": "MoteDeck 0.0.1-test",
        "main_executable_name": "MoteDeck 0.0.1-test.exe",
        "main_executable_stem": "MoteDeck 0.0.1-test",
        "portable_folder_name": "MoteDeck 0.0.1-test",
        "runtime_directory_name": "app",
        "documentation_directory_name": "docs",
        "portable_readme_name": "README.txt",
        "hid_helper_executable_name": "RemoteMicRC003HidHelper.exe",
        "hid_helper_file_description": "MoteDeck 权限助手",
        "main_file_description": "MoteDeck 0.0.1-test",
        "product_name": "MoteDeck",
        "main_original_filename": "MoteDeck 0.0.1-test.exe",
        "helper_original_filename": "RemoteMicRC003HidHelper.exe",
    }

    def _powershell(self, command, **environment):
        return subprocess.run(
            [
                shutil.which("powershell"),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **environment},
            timeout=30,
            check=False,
        )

    def test_product_paths_resolve_the_current_provenance_location(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rc003_root = root / "rc003"
            build_root = rc003_root / "dist" / "RemoteMicRC003"
            rc003_root.mkdir()
            result_path = root / "result.txt"
            command = r"""
$ErrorActionPreference = 'Stop'
. $env:RC003_PROVENANCE_SCRIPT
function Get-RC003ProductPresentation {
    param([string]$RC003Root, [string]$PythonExecutable = '')
    return ($env:RC003_PRESENTATION | ConvertFrom-Json)
}
$paths = Get-RC003BuildProductPaths `
    -RC003Root $env:RC003_ROOT `
    -BuildRoot $env:RC003_BUILD_ROOT
New-Item -ItemType Directory -Path (Split-Path $paths.ProvenanceFile -Parent) -Force | Out-Null
[System.IO.File]::WriteAllText($paths.ProvenanceFile, 'old receipt')
$clearedPath = Clear-RC003BuildProvenance `
    -RC003Root $env:RC003_ROOT `
    -BuildRoot $env:RC003_BUILD_ROOT
if (Test-Path -LiteralPath $paths.ProvenanceFile) {
    throw 'current provenance receipt was not cleared'
}
[System.IO.File]::WriteAllText($paths.ProvenanceFile, 'must survive failed initialization')
function Get-RC003ProductPresentation {
    param([string]$RC003Root, [string]$PythonExecutable = '')
    throw 'synthetic presentation failure'
}
try {
    Clear-RC003BuildProvenance `
        -RC003Root $env:RC003_ROOT `
        -BuildRoot $env:RC003_BUILD_ROOT | Out-Null
    throw 'failed naming initialization was accepted'
} catch {
    if ($_.Exception.Message -eq 'failed naming initialization was accepted') {
        throw
    }
}
if (-not (Test-Path -LiteralPath $paths.ProvenanceFile -PathType Leaf)) {
    throw 'failed naming initialization mutated the build output'
}
[System.IO.File]::WriteAllText($env:RC003_RESULT, $clearedPath)
"""
            result = self._powershell(
                command,
                RC003_PROVENANCE_SCRIPT=str(_BUILD_PROVENANCE_PATH),
                RC003_PRESENTATION=json.dumps(
                    self._presentation, ensure_ascii=True, separators=(",", ":")
                ),
                RC003_ROOT=str(rc003_root),
                RC003_BUILD_ROOT=str(build_root),
                RC003_RESULT=str(result_path),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                Path(result_path.read_text(encoding="utf-8")),
                build_root / "app" / "build-provenance.json",
            )

    def _create_staging_tree(self, root):
        top_name = self._presentation["portable_folder_name"]
        staging = root / top_name
        runtime = staging / self._presentation["runtime_directory_name"]
        documentation = staging / self._presentation["documentation_directory_name"]
        (runtime / "motedeck").mkdir(parents=True)
        (runtime / "允许为空").mkdir()
        documentation.mkdir()
        (staging / self._presentation["main_executable_name"]).write_bytes(b"main")
        (runtime / self._presentation["hid_helper_executable_name"]).write_bytes(
            b"helper"
        )
        (runtime / "motedeck" / "VERSION").write_text(
            self._presentation["version"] + "\n", encoding="ascii"
        )
        (runtime / "build-provenance.json").write_text("{}\n", encoding="ascii")
        (documentation / self._presentation["portable_readme_name"]).write_text(
            "fixture\n", encoding="utf-8"
        )
        return staging

    def _create_archive(
        self,
        archive_path,
        staging,
        *,
        extra_entries=(),
        omitted_directory_entries=(),
    ):
        top_name = staging.name
        directory_names = [
            f"{top_name}/",
            f"{top_name}/{self._presentation['runtime_directory_name']}/",
            f"{top_name}/{self._presentation['runtime_directory_name']}/允许为空/",
            f"{top_name}/{self._presentation['runtime_directory_name']}/motedeck/",
            f"{top_name}/{self._presentation['documentation_directory_name']}/",
        ]
        omitted = set(omitted_directory_entries)
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in extra_entries:
                archive.writestr(name, content)
            for name in directory_names:
                if name not in omitted:
                    archive.writestr(name, b"")
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    archive.write(path, f"{top_name}/{path.relative_to(staging).as_posix()}")

    def _validate_archive(self, archive_path, staging):
        command = r"""
$ErrorActionPreference = 'Stop'
. $env:RC003_LAYOUT_SCRIPT
$presentation = $env:RC003_PRESENTATION | ConvertFrom-Json
Assert-RC003PortableZip `
    -ZipPath $env:RC003_ARCHIVE `
    -TopLevelName $env:RC003_TOP `
    -ExpectedVersion $env:RC003_VERSION `
    -StagingDirectory $env:RC003_STAGING `
    -ProductPresentation $presentation
"""
        return self._powershell(
            command,
            RC003_LAYOUT_SCRIPT=str(_PORTABLE_LAYOUT_PATH),
            RC003_PRESENTATION=json.dumps(
                self._presentation, ensure_ascii=True, separators=(",", ":")
            ),
            RC003_ARCHIVE=str(archive_path),
            RC003_TOP=staging.name,
            RC003_VERSION=self._presentation["version"],
            RC003_STAGING=str(staging),
        )

    def test_portable_validator_accepts_the_exact_tree_and_nested_empty_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            staging = self._create_staging_tree(root)
            archive_path = root / "valid.zip"
            self._create_archive(archive_path, staging)
            result = self._validate_archive(archive_path, staging)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_portable_validator_rejects_extra_roots_wrong_types_and_unsafe_paths(self):
        top = self._presentation["portable_folder_name"]
        runtime = self._presentation["runtime_directory_name"]
        documentation = self._presentation["documentation_directory_name"]
        cases = (
            ("extra_root_directory", ((f"{top}/额外目录/", b""),), ()),
            ("extra_top_level_directory", (("另一个顶层目录/", b""),), ()),
            (
                "runtime_file_collision",
                ((f"{top}/{runtime}", b"not-a-directory"),),
                (f"{top}/{runtime}/",),
            ),
            (
                "documentation_file_collision",
                ((f"{top}/{documentation}", b"not-a-directory"),),
                (f"{top}/{documentation}/",),
            ),
            (
                "unsafe_parent_segment",
                ((f"{top}/{runtime}/../escape.txt", b"unsafe"),),
                (),
            ),
        )
        for name, extra_entries, omitted_directories in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                staging = self._create_staging_tree(root)
                archive_path = root / f"{name}.zip"
                self._create_archive(
                    archive_path,
                    staging,
                    extra_entries=extra_entries,
                    omitted_directory_entries=omitted_directories,
                )
                result = self._validate_archive(archive_path, staging)
                self.assertNotEqual(
                    result.returncode,
                    0,
                    f"{name} was accepted:\n{result.stdout}\n{result.stderr}",
                )

    def test_staging_validator_rejects_a_hidden_or_empty_fourth_root_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            staging = self._create_staging_tree(root)
            archive_path = root / "valid.zip"
            self._create_archive(archive_path, staging)
            (staging / "额外目录").mkdir()
            result = self._validate_archive(archive_path, staging)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("staging root", result.stderr + result.stdout)


class PortableLayoutScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = _PORTABLE_LAYOUT_PATH.read_text(encoding="utf-8")

    def test_validates_files_and_directories_before_hashing_files(self):
        self.assertIn("function Assert-RC003PortableStagingRoot", self.text)
        self.assertIn("function Assert-RC003PortableZip", self.text)
        self.assertIn("$archiveKinds = @{}", self.text)
        self.assertIn("directory/path collision", self.text)
        self.assertIn("GetInvalidFileNameChars", self.text)
        self.assertIn("portable ZIP file hash mismatch", self.text)
        self.assertIn("-Force -File -Recurse", self.text)


class BuildCandidateScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = _BUILD_CANDIDATE_PATH.read_text(encoding="utf-8")

    def test_test_suite_invocation_is_gated_by_resource_warning(self):
        # XRBM-022 controller pre-review correction: build-candidate.ps1
        # must enforce the same -W error::ResourceWarning policy as the CI
        # workflow's test-suite step, not just document it in prose.
        self.assertIn('-W error::ResourceWarning (Join-Path "build" "check_native.py")', self.text)

    def test_test_suite_full_log_is_scanned_for_late_resource_leaks(self):
        self.assertIn("Tee-Object -FilePath", self.text)
        self.assertIn("Get-Content -LiteralPath $testLogPath -Raw", self.text)
        for pattern in (
            "ResourceWarning:",
            "unclosed event loop",
            "unclosed <socket.socket",
        ):
            self.assertIn(f'"{pattern}"', self.text)
        self.assertIn("Remove-Item -LiteralPath $testLogPath", self.text)

    def test_unittest_stderr_progress_does_not_bypass_the_exit_code_gate(self):
        self.assertIn(
            "$previousErrorActionPreference = $ErrorActionPreference",
            self.text,
        )
        self.assertIn('$ErrorActionPreference = "Continue"', self.text)
        self.assertIn(
            "$ErrorActionPreference = $previousErrorActionPreference",
            self.text,
        )
        self.assertIn("$testExitCode = $LASTEXITCODE", self.text)
        self.assertIn("if ($testExitCode -ne 0)", self.text)

    def test_local_build_disables_all_live_keyboard_input(self):
        self.assertIn('$env:RC003_DISABLE_LIVE_INPUT = "1"', self.text)
        self.assertIn('$env:RC003_ALLOW_LIVE_INPUT_TESTS = "0"', self.text)

    def test_local_build_requires_python_312_for_creation_and_existing_venv(self):
        self.assertIn('Get-Command "py.exe"', self.text)
        self.assertIn('PrefixArguments = @("-3.12")', self.text)
        self.assertIn("candidate builds require Python 3.12", self.text)
        self.assertIn("Get-PythonMinorVersion -Command $venvPython", self.text)
        self.assertIn(
            "candidate build virtual environment must use Python 3.12",
            self.text,
        )
        self.assertNotIn('[string]$PythonExecutable = "python"', self.text)

    def test_stops_the_marked_development_session_before_touching_the_venv(self):
        stop_index = self.text.index("stop-dev.ps1")
        pip_index = self.text.index("pip install --upgrade pip")
        self.assertLess(stop_index, pip_index)
        self.assertIn('Assert-LastExitCode "stop-dev.ps1"', self.text)

    def test_fetches_and_verifies_vb_cable_before_pyinstaller_build(self):
        # XRBM-031 In-scope item 8: same ordering requirement as the CI
        # historical packaging workflow for the local build.
        self.assertIn("fetch-vb-cable.ps1", self.text)
        fetch_index = self.text.index("fetch-vb-cable.ps1")
        pyinstaller_index = self.text.index("PyInstaller build (unsigned candidate)")
        self.assertLess(fetch_index, pyinstaller_index)
        assert_index = self.text.index('Assert-LastExitCode "fetch-vb-cable.ps1"')
        self.assertGreater(assert_index, fetch_index)

    def test_fetches_and_verifies_frida_before_pyinstaller_build(self):
        self.assertIn("fetch-frida-gadget.ps1", self.text)
        fetch_index = self.text.index("fetch-frida-gadget.ps1")
        pyinstaller_index = self.text.index("PyInstaller build (unsigned candidate)")
        self.assertLess(fetch_index, pyinstaller_index)
        assert_index = self.text.index(
            'Assert-LastExitCode "fetch-frida-gadget.ps1"'
        )
        self.assertGreater(assert_index, fetch_index)

    def test_compiles_and_tests_native_modules_once_before_pyinstaller(self):
        compile_index = self.text.index("prepare-cython-core.py")
        compiled_test_index = self.text.index("complete native-stage test suite")
        pyinstaller_index = self.text.index("PyInstaller build (unsigned candidate)")
        self.assertLess(compile_index, compiled_test_index)
        self.assertLess(compiled_test_index, pyinstaller_index)
        self.assertIn('"check_native.py") --stage', self.text)
        self.assertNotIn('-m unittest discover', self.text)
        self.assertIn("compiled HID helper --self-check", self.text)
        self.assertIn("$env:RC003_BUILD_SOURCE_ROOT = $cythonSourceRoot", self.text)

    def test_frozen_output_requires_both_compiled_extensions(self):
        self.assertIn('--artifact $BuildRoot', self.text)
        self.assertIn('Assert-LastExitCode "full native artifact verification"', self.text)

    def test_checks_the_real_frozen_qt_runtime_after_building(self):
        pyinstaller_index = self.text.index("PyInstaller build (unsigned candidate)")
        qt_check_index = self.text.index('@("--qt-runtime-check")')
        self.assertGreater(qt_check_index, pyinstaller_index)
        self.assertIn("Invoke-FrozenExecutableCheck", self.text)
        self.assertIn("$process.ExitCode", self.text)

    def test_requires_the_narrow_hid_helper_before_smoke_checks(self):
        helper_index = self.text.index("$builtHidHelper = $builtPaths.HidHelper")
        dry_run_index = self.text.index('@("--dry-run")')
        self.assertLess(helper_index, dry_run_index)
        self.assertIn("expected narrow HID helper not found", self.text)
        self.assertIn("build root must expose only $($productPresentation.main_executable_name)", self.text)
        self.assertIn('@("--self-check")', self.text)
        self.assertIn("Invoke-FrozenExecutableCheck", self.text)
        self.assertIn("-Wait", self.text)
        self.assertIn("-PassThru", self.text)

    def test_rejects_a_stale_or_missing_frozen_version(self):
        self.assertIn("$sourceVersionFile", self.text)
        self.assertIn("$builtVersionFile", self.text)
        self.assertIn("expected built VERSION file not found", self.text)
        self.assertIn("if ($builtVersion -ne $sourceVersion)", self.text)
        self.assertIn("built VERSION mismatch", self.text)

    def test_invalidates_old_provenance_before_any_new_build_attempt(self):
        remove_index = self.text.index(
            "$BuildProvenancePath = Clear-RC003BuildProvenance"
        )
        test_index = self.text.index('Write-Host "-- complete native-stage test suite (single pass) --"')
        self.assertLess(remove_index, test_index)
        self.assertIn('. (Join-Path $PSScriptRoot "build-provenance.ps1")', self.text)
        self.assertIn("Clear-RC003BuildProvenance", self.text)
        self.assertNotIn("Get-RC003BuildProvenancePath", self.text)

    def test_holds_the_shared_build_gate_before_touching_dist(self):
        gate_index = self.text.index("Enter-RC003BuildGate")
        provenance_remove_index = self.text.index(
            "$BuildProvenancePath = Clear-RC003BuildProvenance"
        )
        release_index = self.text.rindex("Exit-RC003BuildGate")
        self.assertLess(gate_index, provenance_remove_index)
        self.assertGreater(release_index, provenance_remove_index)

    def test_captures_one_input_state_before_all_validation_and_build_steps(self):
        capture_index = self.text.index("$inputStateBeforeBuild =")
        notice_index = self.text.index(
            'Write-Host "-- third-party notice and license inventory --"'
        )
        boundary_index = self.text.index('Write-Host "-- public boundary scan --"')
        test_index = self.text.index('Write-Host "-- complete native-stage test suite (single pass) --"')
        pyinstaller_index = self.text.index(
            'Write-Host "-- PyInstaller build (unsigned candidate) --"'
        )
        self.assertLess(capture_index, notice_index)
        self.assertLess(capture_index, boundary_index)
        self.assertLess(capture_index, test_index)
        self.assertLess(capture_index, pyinstaller_index)

    def test_writes_provenance_only_after_all_frozen_checks_pass(self):
        qt_index = self.text.index('@("--qt-runtime-check")')
        write_index = self.text.index("Write-RC003BuildProvenance")
        assert_index = self.text.index("Assert-RC003BuildProvenance")
        self.assertLess(qt_index, write_index)
        self.assertLess(write_index, assert_index)
        self.assertIn(
            "build inputs changed while PyInstaller or frozen checks were running",
            self.text,
        )
        catch_index = self.text.index("} catch {")
        cleanup_index = self.text.index(
            "Remove-Item -LiteralPath $BuildProvenancePath",
            catch_index,
        )
        self.assertGreater(cleanup_index, catch_index)


class LocalTestPackageScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = _PACKAGE_LOCAL_TEST_PATH.read_text(encoding="utf-8")

    def test_refuses_stale_builds_and_existing_output(self):
        self.assertIn("built output is stale", self.text)
        self.assertIn("refusing to overwrite existing test package", self.text)

    def test_holds_the_shared_build_gate_for_the_whole_package_operation(self):
        gate_index = self.text.index("Enter-RC003BuildGate")
        version_index = self.text.index("$sourceVersion = Get-RC003SourceVersion")
        publish_index = self.text.index("Move-Item", version_index)
        release_index = self.text.rindex("Exit-RC003BuildGate")
        self.assertLess(gate_index, version_index)
        self.assertGreater(release_index, publish_index)

    def test_runs_all_frozen_smoke_checks_before_compressing(self):
        helper_index = self.text.index('-ArgumentList @("--self-check")')
        dry_run_index = self.text.index('-ArgumentList @("--dry-run")')
        qt_index = self.text.index('-ArgumentList @("--qt-runtime-check")')
        compress_index = self.text.index("Compress-Archive")
        self.assertLess(helper_index, dry_run_index)
        self.assertLess(dry_run_index, qt_index)
        self.assertLess(qt_index, compress_index)

    def test_frozen_smoke_checks_read_the_process_exit_code(self):
        self.assertIn("Start-Process", self.text)
        self.assertIn("-Wait", self.text)
        self.assertIn("-PassThru", self.text)
        self.assertIn("-WindowStyle Hidden", self.text)
        self.assertIn("$process.ExitCode", self.text)
        self.assertNotIn("$LASTEXITCODE", self.text)

    def test_zip_has_one_user_entry_and_the_runtime_helper_version(self):
        self.assertIn('portable-layout.ps1")', self.text)
        self.assertIn("Assert-RC003PortableStagingRoot", self.text)
        self.assertIn("Assert-RC003PortableZip", self.text)

    def test_zip_is_compared_file_by_file_with_the_staging_directory(self):
        self.assertIn("-StagingDirectory $stagingDir", self.text)
        self.assertIn("-ProductPresentation $productPresentation", self.text)

    def test_outputs_zip_and_main_executable_hashes(self):
        self.assertIn("ZIP SHA-256", self.text)
        self.assertIn("EXE SHA-256", self.text)

    def test_refuses_to_write_the_zip_inside_the_build_output(self):
        refusal_index = self.text.index(
            "OutputPath must be outside the build output directory"
        )
        smoke_index = self.text.index('Write-Host "-- verify frozen HID helper --"')
        self.assertLess(refusal_index, smoke_index)
        self.assertIn("[System.StringComparison]::OrdinalIgnoreCase", self.text)

    def test_checks_provenance_before_smoke_copy_and_after_zip_verification(self):
        initial_index = self.text.index("$initialBuildProvenance =")
        smoke_index = self.text.index('Write-Host "-- verify frozen HID helper --"')
        checked_index = self.text.index("$checkedBuildProvenance =")
        copy_index = self.text.index("Copy-Item -Path (Join-Path $BuildRoot")
        staged_index = self.text.index("$stagedBuildProvenance =")
        compress_index = self.text.index("Compress-Archive")
        final_index = self.text.index("$finalBuildProvenance =")
        move_index = self.text.index("Move-Item", final_index)
        self.assertLess(initial_index, smoke_index)
        self.assertLess(smoke_index, checked_index)
        self.assertLess(checked_index, copy_index)
        self.assertLess(copy_index, staged_index)
        self.assertLess(staged_index, compress_index)
        self.assertLess(compress_index, final_index)
        self.assertLess(final_index, move_index)
        self.assertGreaterEqual(self.text.count("Assert-RC003BuildProvenanceMatches"), 3)
        self.assertIn(
            "build-provenance.json",
            _PORTABLE_LAYOUT_PATH.read_text(encoding="utf-8"),
        )
        self.assertIn("Assert-RC003PortableZip", self.text)
        self.assertIn("$documentationDir", self.text)
        self.assertIn("portable_readme_name", self.text)

    def test_zip_is_published_atomically_without_deleting_a_competing_result(self):
        self.assertIn("$temporaryOutputPath =", self.text)
        self.assertIn(".tmp.zip", self.text)
        compress_index = self.text.index("Compress-Archive")
        move_index = self.text.index("Move-Item", compress_index)
        self.assertLess(compress_index, move_index)
        catch_index = self.text.index("} catch {", move_index)
        catch_end = self.text.index("} finally {", catch_index)
        catch_block = self.text[catch_index:catch_end]
        self.assertIn("$temporaryOutputPath", catch_block)
        self.assertNotIn("$outputFullPath", catch_block)

    def test_hidden_staging_files_cannot_escape_zip_comparison(self):
        self.assertIn("Assert-RC003PortableZip", self.text)


class DeveloperEntryScriptTests(unittest.TestCase):
    def setUp(self):
        self.run_text = _RUN_DEV_PATH.read_text(encoding="utf-8")
        self.stop_text = _STOP_DEV_PATH.read_text(encoding="utf-8")
        self.install_text = _INSTALL_DEV_SHORTCUT_PATH.read_text(encoding="utf-8")

    def test_launcher_uses_the_current_checkout_source_and_private_marker(self):
        self.assertIn(r".venv\Scripts\pythonw.exe", self.run_text)
        self.assertIn("PYTHONPATH", self.run_text)
        self.assertIn("-m", self.run_text)
        self.assertIn("motedeck", self.run_text)
        self.assertIn("--settings", self.run_text)
        self.assertIn("--remote-mic-dev-session", self.run_text)

    def test_stopper_requires_exact_local_interpreter_and_private_marker(self):
        self.assertIn("ExecutablePath", self.stop_text)
        self.assertIn(r".venv\Scripts\python.exe", self.stop_text)
        self.assertIn(r".venv\Scripts\pythonw.exe", self.stop_text)
        self.assertIn("OrdinalIgnoreCase", self.stop_text)
        self.assertIn("--remote-mic-dev-session", self.stop_text)
        self.assertIn("--request-exit", self.stop_text)
        self.assertIn("RemoteMicRC003.ApplicationExitRequestV3", self.stop_text)
        self.assertIn("GetCurrentProcess().SessionId", self.stop_text)
        self.assertIn("Get-ProcessTreeIds", self.stop_text)
        self.assertIn("ParentProcessId", self.stop_text)
        self.assertNotIn("Stop-Process", self.stop_text)

    def test_shortcut_uses_the_checkout_and_current_user_folders(self):
        self.assertIn('GetFolderPath("DesktopDirectory")', self.install_text)
        self.assertIn('GetFolderPath("Programs")', self.install_text)
        self.assertIn(r".venv\Scripts\pythonw.exe", self.install_text)
        self.assertIn(r"src\launcher.py", self.install_text)
        self.assertIn("--settings --remote-mic-dev-session", self.install_text)
        self.assertNotIn("CommonPrograms", self.install_text)
        self.assertIn("$Shortcut.TargetPath = $Pythonw", self.install_text)
        self.assertIn('$ProductName = "ButtonPoint"', self.run_text)

    @unittest.skipUnless(sys.platform == "win32", "Windows Shell shortcuts")
    def test_shortcut_roundtrip_and_collision_in_temporary_checkout(self):
        with tempfile.TemporaryDirectory(prefix="ButtonPoint source ") as name:
            root = Path(name)
            script = root / "build" / _INSTALL_DEV_SHORTCUT_PATH.name
            script.parent.mkdir()
            shutil.copyfile(_INSTALL_DEV_SHORTCUT_PATH, script)
            pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
            pythonw.parent.mkdir(parents=True)
            shutil.copyfile(sys.executable, pythonw)
            launcher = root / "src" / "launcher.py"
            launcher.parent.mkdir()
            launcher.touch()
            icon = root / "src" / "motedeck" / "assets" / "icons" / "remote-mic.ico"
            icon.parent.mkdir(parents=True)
            shutil.copyfile(_RC003_ROOT / icon.relative_to(root), icon)
            target = root / "ButtonPoint.lnk"
            test = root / "verify.ps1"
            test.write_text(
                r"""
$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'build\install-dev-shortcut.ps1'
$target = Join-Path $PSScriptRoot 'ButtonPoint.lnk'
$shell = New-Object -ComObject WScript.Shell
& $script -ShortcutPath $target
& $script -ShortcutPath $target
$link = $shell.CreateShortcut($target)
if ($link.TargetPath -ne (Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe')) { throw 'target' }
if ($link.WorkingDirectory -ne $PSScriptRoot) { throw 'working directory' }
if ($link.Arguments -cne ('"' + $PSScriptRoot + '\src\launcher.py" --settings --remote-mic-dev-session')) { throw 'arguments' }
if ($link.IconLocation -notmatch 'remote-mic[.]ico,\s*0$') { throw 'icon' }
$link.Arguments = '--unrelated'
$link.Save()
$before = [Convert]::ToBase64String([IO.File]::ReadAllBytes($target))
$refused = $false
try { & $script -ShortcutPath $target } catch { $refused = $true }
if (!$refused -or [Convert]::ToBase64String([IO.File]::ReadAllBytes($target)) -cne $before) { throw 'overwritten' }
""", encoding="utf-8",
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                 "RemoteSigned", "-File", str(test)], check=True, timeout=45,
            )
            self.assertTrue(target.is_file())


class PublicBoundaryScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = _PUBLIC_BOUNDARY_PATH.read_text(encoding="utf-8")

    def test_local_test_packages_are_excluded_without_utf8_script_literals(self):
        self.assertIn("$localTestPackagePrefix", self.text)
        for codepoint in ("65E0", "7EBF", "9EA6", "4FBF", "643A", "6D4B", "8BD5", "5305"):
            self.assertIn(f"[char]0x{codepoint}", self.text)

    def test_timestamped_generated_directories_match_python_replay(self):
        self.assertIn('$component -like "dist-*"', self.text)
        self.assertIn('$component -like "build-*"', self.text)
        self.assertIn('$component -like "pyinstaller-work-*"', self.text)
        self.assertIn("$ExcludedDirNames -contains $component", self.text)


class VbCablePinConsistencyTests(unittest.TestCase):
    """XRBM-031: the URL/SHA-256 pin must agree, character for character,
    across every place it is duplicated - the build-time fetch script
    (PowerShell) and the runtime verification module (Python) - so a future
    edit to one can never silently drift from the other the way the Frida
    Gadget pin's own two copies (fetch-frida-gadget.ps1 / frida_compat.py)
    already established as this project's precedent for this exact
    duplication pattern.
    """

    def setUp(self):
        self.fetch_script_text = (
            _RC003_ROOT / "build" / "fetch-vb-cable.ps1"
        ).read_text(encoding="utf-8")
        self.module_text = (
            _RC003_ROOT / "src" / "motedeck" / "vb_cable_bundle.py"
        ).read_text(encoding="utf-8")

    def test_pinned_sha256_matches_between_ps1_and_py(self):
        from motedeck import vb_cable_bundle

        self.assertIn(
            vb_cable_bundle.VB_CABLE_PACK45.sha256.upper(), self.fetch_script_text
        )

    def test_pinned_url_matches_between_ps1_and_py(self):
        from motedeck import vb_cable_bundle

        self.assertIn(vb_cable_bundle.VB_CABLE_PACK45.url, self.fetch_script_text)
        self.assertIn(vb_cable_bundle.VB_CABLE_PACK45.url, self.module_text)

    def test_fetch_script_writes_to_gitignored_third_party_directory(self):
        self.assertIn("third_party", self.fetch_script_text)

    def test_fetch_script_fails_closed_on_hash_mismatch(self):
        self.assertIn("SHA-256 mismatch", self.fetch_script_text)
        self.assertIn("throw", self.fetch_script_text)


class UserFacingDocumentationContractTests(unittest.TestCase):
    """Keep the current concise Windows guide aligned with the actual release."""

    def setUp(self):
        self.guide = _README_PATH.read_text(encoding="utf-8")
        self.first_use = _FIRST_USE_PATH.read_text(encoding="utf-8")
        self.portable = _PORTABLE_README_PATH.read_text(encoding="utf-8")

    def test_download_and_checksum_are_explicit(self):
        self.assertIn("SHA256SUMS.txt", self.guide)
        self.assertIn("MoteDeckSetup-<version>-unsigned.exe", self.guide)
        self.assertIn("Get-FileHash -Algorithm SHA256", self.guide)
        self.assertIn("unsigned", self.guide.lower())

    def test_voice_routing_and_real_input_check_are_clear(self):
        for text in (self.guide, self.first_use):
            self.assertIn("CABLE Input", text)
            self.assertIn("CABLE Output", text)
        self.assertIn("Notepad", self.guide)
        self.assertIn("side ButtonPoint writes audio to", self.guide)
        self.assertIn("side the input method reads as a microphone", self.guide)
        for provider in ("Sogou", "WeType", "Doubao"):
            self.assertIn(provider, self.guide)
        self.assertNotIn("Win+H", self.guide)

    def test_mapping_permission_and_exit_are_explained(self):
        self.assertIn("Buttons", self.guide)
        self.assertIn("Exit completely", self.guide)
        for text in (self.guide, self.portable):
            self.assertIn("UAC", text)
        self.assertIn("If it is cancelled, custom mappings will not take effect", self.guide)
        self.assertIn("Closing the Settings window hides it to the notification area by default", self.guide)

class RootDocumentConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.root_readme_text = _ROOT_README_PATH.read_text(encoding="utf-8")
        self.notices_text = _THIRD_PARTY_NOTICES_PATH.read_text(encoding="utf-8")

    def test_root_navigation_reaches_current_windows_guides(self):
        index = _DOCS_INDEX_PATH.read_text(encoding="utf-8")
        first_use = _FIRST_USE_PATH.read_text(encoding="utf-8")
        guide = _README_PATH.read_text(encoding="utf-8")
        self.assertIn("](docs/README.md)", self.root_readme_text)
        self.assertIn("](apps/windows/rc003/src/motedeck/VERSION)", self.root_readme_text)
        self.assertIn("](docs/guides/first-use.md)", self.root_readme_text)
        self.assertIn("](guides/run-from-source.md)", index)
        self.assertIn("](guides/first-use.md)", index)
        self.assertIn("../../apps/windows/rc003/README.md#3-configure-buttons", first_use)
        self.assertIn("../../apps/windows/rc003/README.md#4-configure-voice", first_use)
        self.assertIn("Xiaomi Bluetooth Remote 2 Pro", guide)
        self.assertIn("administrator button component", guide)
        self.assertIn("UAC", guide)

    def test_third_party_notices_does_not_falsely_deny_all_vbcable_reference(self):
        # THIRD_PARTY_NOTICES.md previously claimed the Windows candidate
        # does not "reference VB-CABLE ... in any form" - false:
        # apps/windows/rc003/README.md and installer/readme-rc003.txt both
        # document the official VB-Audio VB-CABLE download as an optional
        # endpoint, and (XRBM-031) the frozen build now bundles the
        # official, verified, unmodified Basic package offline for a
        # user-initiated, UAC-gated install. The accurate claim: not
        # modified/re-licensed/silently installed by this project, and the
        # runtime only ever writes to an explicitly user-selected endpoint.
        self.assertNotIn(
            "does not download, install, configure, or reference VB-CABLE",
            self.notices_text,
        )
        self.assertNotIn(
            "does not bundle, download, install, configure, license, or redistribute VB-CABLE",
            self.notices_text,
        )
        self.assertIn("Donationware", self.notices_text)
        self.assertIn("explicitly selected", self.notices_text)

    def test_third_party_notices_discloses_the_bundled_vb_cable_flow_honestly(self):
        # XRBM-031: the notice must disclose that the official Basic package
        # is now bundled/fetched (not merely mentioned as a link), that only
        # the free Basic package (never paid A+B/C+D) is involved, that
        # installation only happens via an explicit user click plus a real
        # UAC prompt, and that this project's own process never runs
        # elevated and never reports install success from launch alone.
        notices_text = _normalize_whitespace(self.notices_text)
        self.assertIn("fetch-vb-cable.ps1", notices_text)
        self.assertIn("VBCABLE_Driver_Pack45.zip", notices_text)
        self.assertIn("A+B/C+D", notices_text)
        self.assertIn("UAC", notices_text)
        self.assertIn("does not elevate the main process itself", notices_text)
        self.assertIn(
            "never reports a driver install as successful merely because a process was launched",
            notices_text,
        )
        self.assertIn("never changes the Windows system default input/output device", notices_text)

_CJK_CHAR_RE = r"[　-〿぀-ヿ㐀-鿿＀-￯]"


def _normalize_whitespace(text: str) -> str:
    """Strips markdown blockquote '>' line markers, then collapses all
    remaining whitespace (including the line wraps themselves, which are
    visually joined into flowing prose but stored as physical newlines)
    into single spaces - so a contract test can assert a multi-word phrase
    without depending on exactly where a human editor happened to wrap a
    line, or on the literal '>' markers those wrapped lines carry.

    Unlike English, a CJK line wrap carries no real space in the source
    author's intended reading (Chinese text has no inter-word spaces at
    all), so a whitespace run sitting between two CJK characters is
    dropped entirely rather than collapsed to a single space - otherwise a
    phrase like "出来的文件夹" that happens to wrap between "出来" and "的"
    would normalize to "出来 的文件夹" and silently fail an exact-phrase
    assertion that has nothing to do with the wrap point chosen.
    """

    text = re.sub(r"(?m)^>\s?", "", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(rf"(?<={_CJK_CHAR_RE}) (?={_CJK_CHAR_RE})", "", text)
    return text.strip()


class PrereleaseDownloadInstructionsContractTests(unittest.TestCase):
    """Keep the upstream download separate from ButtonPoint setup."""

    def test_upstream_release_is_linked_without_pinning_a_private_installer(self):
        upstream_releases = "https://github.com/HZDavy/MoteDeck/releases"
        landing = _ROOT_README_PATH.read_text(encoding="utf-8")
        guide = _README_PATH.read_text(encoding="utf-8")
        self.assertIn(upstream_releases, landing)
        self.assertIn(upstream_releases, guide)
        self.assertIn("This section applies to upstream official MoteDeck releases", guide)
        self.assertNotIn("MoteDeckSetup-", landing)
        self.assertNotIn("miaomiaozii/windows-remote-mic-app", guide)


class RealWindowsCiEvidenceContractTests(unittest.TestCase):
    """The guide must not present a build as real device acceptance."""

    def test_windows_requirement_and_unsigned_limit(self):
        guide = _README_PATH.read_text(encoding="utf-8")
        self.assertIn("64-bit Windows 10 1809", guide)
        self.assertIn("unsigned", guide.lower())
        self.assertIn("Managed company computers", guide)
        self.assertNotIn("已通过真实硬件验收", guide)


class ApplicationUpdateRemovalDocumentationTests(unittest.TestCase):
    def test_private_guides_explain_no_application_updater(self):
        guide = _README_PATH.read_text(encoding="utf-8")
        landing = _ROOT_README_PATH.read_text(encoding="utf-8")
        self.assertIn("pinned upstream baseline", guide)
        self.assertIn("have been removed", guide)
        self.assertNotIn("## 检查更新", landing)
        self.assertIn("Vokie", _DOCS_INDEX_PATH.read_text(encoding="utf-8"))


class PortableAndInstallerFlowContractTests(unittest.TestCase):
    """Current distribution is the per-user Inno Setup installer."""

    def test_portable_start_and_exit_are_usable(self):
        guide = _README_PATH.read_text(encoding="utf-8")
        self.assertIn("MoteDeckSetup-<version>-unsigned.exe", guide)
        self.assertIn("Start Menu and desktop shortcuts", guide)
        self.assertIn("Uninstall", guide)
        self.assertIn("notification area", guide)
        self.assertIn("Exit completely", guide)

    def test_user_data_survives_portable_folder_deletion(self):
        guide = _README_PATH.read_text(encoding="utf-8")
        _, _, cleanup = guide.partition("## Configuration, logs, and uninstall")
        cleanup, _, _ = cleanup.partition("## Current limitations")
        self.assertIn(r"%LOCALAPPDATA%\ClickPilot", cleanup)
        self.assertIn(r"%LOCALAPPDATA%\ClickPilot\logs", cleanup)
        self.assertNotIn(r"%LOCALAPPDATA%\RemoteMic\RC003", cleanup)
        self.assertIn(r"%LOCALAPPDATA%\ClickPilot\app_profiles.json", guide)
        self.assertIn("does not automatically delete this data", cleanup)
        self.assertIn("moving or deleting", guide)
        self.assertIn("Start with Windows", guide)


class ConfigLogResidueDisclosureContractTests(unittest.TestCase):
    """The current portable guide must identify retained user data."""

    def test_config_root_matches_runtime_and_is_not_removed_with_zip(self):
        guide = _README_PATH.read_text(encoding="utf-8")
        from motedeck import private_profile

        _, _, cleanup = guide.partition("## Configuration, logs, and uninstall")
        cleanup, _, _ = cleanup.partition("## Current limitations")
        expected = PureWindowsPath(*private_profile.config_root_for_base("%LOCALAPPDATA%").parts)
        self.assertIn(str(expected), cleanup)
        self.assertIn(str(expected / "logs"), cleanup)
        self.assertIn(str(expected / "app_profiles.json"), guide)
        self.assertIn("does not automatically delete this data", cleanup)

    def test_historical_installer_does_not_delete_user_data(self):
        iss = _ISS_PATH.read_text(encoding="utf-8")
        uninstall_delete = _strip_semicolon_comments(_iss_section(iss, "UninstallDelete"))
        for user_data in ("config.json", "key_bindings.json", "logs", "captures"):
            self.assertNotIn(user_data, uninstall_delete)


def _spec_hidden_imports(text: str) -> list:
    tree = ast.parse(text, filename=str(_SPEC_PATH))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "hiddenimports"
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("hiddenimports assignment not found in spec")


class QtSettingsUiSpecTests(unittest.TestCase):
    """XRBM-030: static contract that the PyInstaller spec actually bundles
    the Qt Quick/QML settings window's own qml/ sources (never covered by
    any PySide6 hook, which only auto-collects Qt's OWN Quick Controls/QML
    plugin assets - see the spec's own comment) and hidden-imports every
    PySide6 submodule qt_settings_app.py needs - a real Windows CI
    PyInstaller build remains the platform-level confirmation on top of
    this structural one.
    """

    def setUp(self):
        self.spec_text = _SPEC_PATH.read_text(encoding="utf-8")
        self.requirements_text = _REQUIREMENTS_PATH.read_text(encoding="utf-8")

    def test_requirements_pins_pyside6_essentials(self):
        self.assertIn("PySide6-Essentials==", self.requirements_text)
        # Never an actual PySide6-Addons *pin* - checked against effective
        # (non-comment) content, since requirements.txt's own comment
        # legitimately explains in prose why Addons is excluded.
        self.assertNotIn(
            "PySide6-Addons", _strip_hash_comments(self.requirements_text)
        )

    def test_spec_collects_the_qml_source_tree_as_data_under_the_expected_name(self):
        # Must match qt_settings_app.py's _qml_directory() frozen-build
        # lookup path exactly: sys._MEIPASS / "motedeck_qml".
        self.assertIn('QML_SOURCE_DIR = SRC_ROOT / "motedeck" / "qml"', self.spec_text)
        self.assertIn('datas.append((str(QML_SOURCE_DIR), "motedeck_qml"))', self.spec_text)

    def test_spec_hidden_imports_every_pyside6_submodule_qt_settings_app_uses(self):
        hiddenimports = _spec_hidden_imports(self.spec_text)
        for module in (
            "PySide6.QtCore",
            "PySide6.QtGui",
            "PySide6.QtQml",
            "PySide6.QtQuick",
            "PySide6.QtQuickControls2",
            "motedeck.qt_settings_app",
        ):
            self.assertIn(module, hiddenimports)

    def test_qml_directory_name_matches_qt_settings_app_frozen_lookup(self):
        # Cross-file consistency: the exact "motedeck_qml" folder name must
        # agree between the spec (producer) and qt_settings_app.py's
        # _qml_directory() (consumer) - a silent rename on either side would
        # otherwise pass every other test here and only fail at runtime on a
        # real frozen build, the same class of bug XRBM-024's WinRT
        # dependency-closure tests above guard against.
        qt_settings_app_path = (
            _RC003_ROOT / "src" / "motedeck" / "qt_settings_app.py"
        )
        qt_settings_app_text = qt_settings_app_path.read_text(encoding="utf-8")
        self.assertIn('"motedeck_qml"', self.spec_text)
        self.assertIn('"motedeck_qml"', qt_settings_app_text)

    def test_spec_filters_only_explicit_unused_qml_modules(self):
        tree = ast.parse(self.spec_text, filename=str(_SPEC_PATH))
        nodes = [
            node for node in tree.body
            if (isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name)
                and target.id == "_UNUSED_QML_MODULES"
                for target in node.targets
            )) or (isinstance(node, ast.FunctionDef)
                   and node.name == "_is_unused_qml_module")
        ]
        namespace = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]),
                     str(_SPEC_PATH), "exec"), namespace)
        predicate = namespace["_is_unused_qml_module"]
        removed = (
            "Qt3D/Core", "Qt5Compat/GraphicalEffects", "QtCharts",
            "QtDataVisualization", "QtGraphs", "QtLocation",
            "QtPositioning", "QtRemoteObjects", "QtScxml",
            "QtSensors", "QtTextToSpeech", "QtTest",
            "QtWebChannel", "QtWebEngine", "QtWebSockets",
            "QtWebView", "QtQuick3D/Helpers",
            "QtQuick/VirtualKeyboard/Styles", "QtQuick/Pdf",
            "QtQuick/Particles", "QtQuick/Timeline",
            "QtQuick/VectorImage", "QtQuick/Scene2D",
            "QtQuick/Scene3D", "QtQuick/LocalStorage",
        )
        for module in removed:
            for filename, kind in (("qmldir", "DATA"),
                                   ("plugin.dll", "BINARY")):
                destination = f"PySide6/qml/{module}/{filename}"
                for path in (destination, destination.upper().replace("/", "\\")):
                    with self.subTest(path=path):
                        self.assertTrue(predicate((path, "source", kind)))
        kept = (
            "PySide6/qml/QtQuick/qmldir",
            "PySide6/qml/QtQuick/Controls/FluentWinUI3/impl/plugin.dll",
            "PySide6/qml/QtQuick/Controls/Fusion/qmldir",
            "PySide6/qml/QtQuick/Controls/Basic/qmldir",
            "PySide6/qml/QtQuick/Controls/impl/plugin.dll",
            "PySide6/qml/QtQuick/Templates/plugin.dll",
            "PySide6/qml/QtQuick/Layouts/plugin.dll",
            "PySide6/qml/QtQuick/Dialogs/quickimpl/plugin.dll",
            "PySide6/qml/QtQuick/Effects/plugin.dll",
            "PySide6/qml/QtQuick/Shapes/plugin.dll",
            "PySide6/qml/QtQuick/Window/qmldir",
            "PySide6/qml/Qt/labs/platform/plugin.dll",
            "PySide6/qml/QtCore/qmldir",
            "PySide6/qml/QtQml/Models/plugin.dll",
            "PySide6/qml/QtQml/WorkerScript/plugin.dll",
            "PySide6/opengl32sw.dll", "PySide6/Qt6Widgets.dll",
            "PySide6/Qt6Network.dll", "PySide6/Qt6Svg.dll",
            "PySide6/Qt6Quick3D.dll",
            "PySide6/qml/QtQuick3DExtra/qmldir",
            "PySide6/qml/QtQuick/PdfExtra/qmldir",
            "motedeck_qml/Pdf/Example.qml",
            "frida/_frida.pyd",
        )
        for path in kept:
            with self.subTest(path=path):
                self.assertFalse(predicate((path, "source", "BINARY")))
        for collection in ("binaries", "datas"):
            self.assertIn(
                f"a.{collection} = [entry for entry in a.{collection} "
                "if not _is_unused_qml_module(entry)]", self.spec_text,
            )

    def test_spec_filters_unused_qt_runtimes_and_preserves_fluent_chain(self):
        tree = ast.parse(self.spec_text, filename=str(_SPEC_PATH))
        names = {
            "_UNUSED_QT_RUNTIME_STEMS", "_UNUSED_QT_STYLES",
            "_UNUSED_QT_ENTRY_PLUGINS",
        }
        nodes = [node for node in tree.body if (
            isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in names
                for target in node.targets
            )
        ) or (isinstance(node, ast.FunctionDef)
              and node.name == "_is_unused_qt_runtime")]
        namespace = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]),
                     str(_SPEC_PATH), "exec"), namespace)
        predicate = namespace["_is_unused_qt_runtime"]
        removed = [
            f"PySide6/{stem}.dll"
            for stem in namespace["_UNUSED_QT_RUNTIME_STEMS"]
        ] + [
            f"PySide6/{path}"
            for path in namespace["_UNUSED_QT_ENTRY_PLUGINS"]
        ] + [
            f"PySide6/qml/QtQuick/Controls/{style}/impl/qmldir"
            for style in ("Imagine", "Material", "Universal", "Windows")
        ] + ["PySide6/qml/Qt/labs/wavefrontmesh/plugin.dll"]
        kept = [
            "PySide6/QtOpenGL.pyd", "PySide6/opengl32sw.dll",
            "PySide6/Qt6OpenGL.dll", "PySide6/Qt6Widgets.dll",
            "PySide6/Qt6Quick.dll", "PySide6/Qt6Gui.dll",
            "PySide6/Qt6QuickControls2.dll", "PySide6/Qt6QuickTemplates2.dll",
            "PySide6/Qt6QuickControls2FluentWinUI3.dll",
            "PySide6/Qt6QuickControls2Fusion.dll",
            "PySide6/Qt6QuickControls2Basic.dll",
            "PySide6/qml/QtQuick/Controls/FluentWinUI3/impl/plugin.dll",
            "PySide6/qml/QtQuick/Controls/Fusion/qmldir",
            "PySide6/qml/QtQuick/Controls/Basic/qmldir",
            "PySide6/qml/QtQuick/Controls/impl/plugin.dll",
            "PySide6/qml/QtQuick/Controls/WindowsExtra/qmldir",
            "PySide6/Qt6PdfExtra.dll", "other/Qt6Pdf.dll",
            "PySide6/plugins/imageformats/qsvg.dll",
            "PySide6/plugins/platforms/qwindows.dll",
        ]
        for expected, paths in ((True, removed), (False, kept)):
            for path in paths:
                for normalized in (path, path.upper().replace("/", "\\")):
                    with self.subTest(path=normalized):
                        self.assertEqual(
                            predicate((normalized, "source", "BINARY")), expected
                        )
        for collection in ("binaries", "datas"):
            self.assertIn(
                f"a.{collection} = [entry for entry in a.{collection} "
                "if not _is_unused_qt_runtime(entry)]", self.spec_text,
            )

    def test_spec_rejects_only_ambient_icu_dlls(self):
        tree = ast.parse(self.spec_text, filename=str(_SPEC_PATH))
        predicate_node = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_is_ambient_icu"
        )
        namespace = {"Path": Path}
        exec(
            compile(
                ast.Module(body=[predicate_node], type_ignores=[]),
                str(_SPEC_PATH),
                "exec",
            ),
            namespace,
        )
        predicate = namespace["_is_ambient_icu"]

        for name in ("icuuc.dll", "icuuc78.dll", "icuin78.dll", "icudt78.dll"):
            with self.subTest(name=name):
                self.assertTrue(
                    predicate(
                        (
                            name,
                            rf"C:\external-tools\poppler\bin\{name}",
                            "BINARY",
                        )
                    )
                )
        self.assertFalse(
            predicate(
                (
                    "icudt78.dll",
                    r"C:\app\.venv\Lib\site-packages\PySide6\icudt78.dll",
                    "BINARY",
                )
            )
        )
        self.assertFalse(
            predicate(
                (
                    "PySide6\\QtCore.pyd",
                    r"C:\app\.venv\Lib\site-packages\PySide6\QtCore.pyd",
                    "BINARY",
                )
            )
        )
        self.assertGreater(
            self.spec_text.index("a.binaries = ["),
            self.spec_text.index("a = Analysis("),
        )


if __name__ == "__main__":
    unittest.main()

"""Qt settings controller for the private skin store."""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from operator import methodcaller
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QTimer
from PySide6.QtGui import QImage

from ..atomic_files import write_bytes_atomic
from .archive import validate_archive
from .contract import REGISTRY_PATH, SkinError, THEMES
from .store import ASUKA_ARCHIVE, ASUKA_ID, BUILTIN_SKINS, EVA08_ARCHIVE, EVA08_ID, EVA08_NAME, SkinSnapshot, SkinStore, SkinSwitchDeferred, revision_metadata


_TEMPLATE = "ButtonPoint-Skin-Template-Windows.zip"
# The v1 fingerprint covers the title and all original PNGs. Limit the
# override to the legacy installed and example packs, leaving custom art alone.
_LEGACY_ASUKA_REVISIONS = {
    "d96e04bc73191f57f4962ce338866707972dd85b270d1743ad552b2dac62b2d4",
    "c0fcfa5b6f41bda9f87cf751bddc027cf8cc26dffe750e8950b3e5e2db96ab9b",
}
_WIDGET_SLOTS = (
    "surfaces/phone-panel", "surfaces/phone-list", "surfaces/dialog", "controls/field",
    *(f"controls/{group}-{state}" for group in ("button", "primary", "list")
      for state in ("normal", "hover", "selected", "pressed", "disabled")),
    *(f"controls/{group}-{state}" for group in ("checkbox", "radio")
      for state in ("off", "on", "disabled")),
)
_MESSAGES = {
    "loading": ("Reading appearance settings…", "正在读取外观设置…"),
    "importing": ("Checking the skin archive…", "正在校验皮肤包…"),
    "waiting": ("Release the current control to apply the skin.", "请释放正在操作的控件，以应用皮肤。"),
    "applying": ("Preparing the appearance and waiting for the voice popup…", "正在准备外观并等待语音浮层确认…"),
    "applied": ("Appearance applied.", "外观已应用。"),
    "cancelled": ("Change cancelled.", "已取消更改。"),
    "choose": ("A skin with this name is installed.", "已安装同名皮肤。"),
    "saved": ("Template saved.", "模板已保存。"),
    "duplicate": ("These images match an installed revision.", "这些素材与已安装版本相同。"),
    "fallback": ("The default appearance was restored.", "已恢复默认外观。"),
    "removed": ("Skin removed.", "已删除皮肤。"),
}


def _glyph_plate(image: QImage) -> str:
    # Measure after resampling to a typical small glyph host. Fully covered images
    # and tiny marks cannot reliably represent an icon at this size.
    pixels = image.scaled(24, 24)
    strong = []
    opaque = 0
    for y in range(24):
        for x in range(24):
            pixel = pixels.pixelColor(x, y)
            if pixel.alpha() >= 230:
                strong.append(pixel)
            if pixel.alpha() >= 128:
                opaque += 1
    if len(strong) < 18 or opaque > 24 * 24 * .80:
        return ""

    def luminance(channels):
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))

    def score(base):
        hits = 0
        for pixel in strong:
            rgba = pixel.getRgbF()
            level = luminance([v * rgba[3] + base * (1 - rgba[3]) for v in rgba[:3]])
            contrast = (level + .05) / .05 if base == 0 else 1.05 / (level + .05)
            hits += contrast >= 3
        return hits

    black, white = score(0), score(1)
    if max(black, white) < len(strong) * .8:
        return ""
    return "#000000" if black > white else "#ffffff"


def builtin_resource(archive: str) -> Path | None:
    packaged = REGISTRY_PATH.with_name(archive)
    if packaged.is_file():
        return packaged
    if not getattr(sys, "frozen", False):
        for ancestor in REGISTRY_PATH.parents:
            spec = ancestor / "skin-spec"
            if (spec / "make-eva08.py").is_file():
                source = spec / "examples" / archive
                return source if source.is_file() else None
    return None


def eva08_resource() -> Path | None:
    return builtin_resource(EVA08_ARCHIVE)


def asuka_resource() -> Path | None:
    return builtin_resource(ASUKA_ARCHIVE)


class _SkinArtwork(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._asset_directory: Path | None = None
        self._asset_sources: dict[str, str] = {}

    def _get_window_title(self):
        title = self._snapshot.window_title
        if self._snapshot.revision in _LEGACY_ASUKA_REVISIONS:
            return title.replace("ClickPilot", "ButtonPoint", 1)
        return title

    @Slot(str, bool, str, result="QVariantMap")
    def asset(self, slot_id, dark, _generation):
        directory = self._snapshot.directory
        if directory != self._asset_directory:
            self._asset_sources.clear()
            self._asset_directory = directory
        if directory is None:
            return {}
        slot = self._contract.by_id.get(slot_id)
        if slot is None or slot.mode == "palette":
            return {}
        relative = f"{'dark' if dark else 'light'}/{slot.path}"
        base = False
        if relative not in (self._snapshot.hashes or {}) or relative in self._snapshot.invisible:
            if not slot.fallback:
                return {}
            relative = f"{'dark' if dark else 'light'}/{slot.fallback}"
            if relative not in (self._snapshot.hashes or {}) or relative in self._snapshot.invisible:
                return {}
            slot = self._contract.slots[slot.fallback]
            base = True
        plate = self._widgets.get((slot.id, bool(dark))) if slot.id.startswith("icons/") else None
        if slot.id.startswith("icons/") and not plate:
            return {"glyphRejected": True}
        source = self._asset_sources.get(relative)
        if source is None:
            source = QUrl.fromLocalFile(str(directory / relative)).toString()
            self._asset_sources[relative] = source
        asset = {
            "source": source,
            "glyphPlate": plate or "",
            "slice": list(slot.source_slice), "insets": list(slot.insets),
            "minimum": list(slot.minimum_size), "size": list(slot.size), "mode": slot.mode,
            "baseFallback": base,
        }
        if slot_id == "app/title" and self._snapshot.revision in _LEGACY_ASUKA_REVISIONS:
            asset["legacyAsuka"] = True
        return asset

    @Slot(bool, str, result=bool)
    def hasArtwork(self, dark, _generation):
        prefix = "dark/" if dark else "light/"
        invisible = set(self._snapshot.invisible)
        return any(path.startswith(prefix) and path not in invisible
                   for path in (self._snapshot.hashes or {}))

    @Slot(str, bool, str, result=str)
    def color(self, role, dark, _generation):
        values = (self._snapshot.palettes or {}).get("dark" if dark else "light")
        if not values:
            return ""
        roles = self._contract.palette["roles"]
        return values[roles.index(role)] if role in roles else ""

    def _load_widgets(self, snapshot):
        if snapshot.directory is None:
            return {}
        images = {}
        for dark in (False, True):
            theme = "dark" if dark else "light"
            icon_slots = (slot_id for slot_id in self._contract.by_id if slot_id.startswith("icons/"))
            for slot_id in (*_WIDGET_SLOTS, *icon_slots):
                slot = self._contract.by_id.get(slot_id)
                if slot is None:
                    continue
                relative = f"{theme}/{slot.path}"
                if relative not in snapshot.hashes or relative in snapshot.invisible:
                    continue
                image = QImage(str(snapshot.directory / relative))
                if image.isNull():
                    raise SkinError("installed", relative)
                images[slot_id, dark] = _glyph_plate(image) if slot_id.startswith("icons/") else image
        return images


# Keep Qt Property getters indirect to avoid a cycle from the descriptor
# through a Python function back to this module at interpreter shutdown.
class _SkinPreview(_SkinArtwork):
    def __init__(self, contract, snapshot, widgets, name, details, storage, action, parent):
        super().__init__(parent)
        self._contract = contract
        self._snapshot = snapshot
        self._widgets = widgets
        self._name = name
        self._details = details
        self.storage = storage
        self.action = action

    def _get_current_id(self):
        return self._snapshot.skin_id

    currentId = Property(str, methodcaller("_get_current_id"), constant=True)

    def _get_generation(self):
        return self._snapshot.revision

    generation = Property(str, methodcaller("_get_generation"), constant=True)

    def _get_name(self):
        return self._name

    name = Property(str, methodcaller("_get_name"), constant=True)

    windowTitle = Property(str, methodcaller("_get_window_title"), constant=True)

    def _get_editorial(self):
        return self._snapshot.editorial

    editorial = Property(bool, methodcaller("_get_editorial"), constant=True)

    def _get_details(self):
        return self._details

    details = Property(str, methodcaller("_get_details"), constant=True)

    def _get_action_kind(self):
        return self.action[0] if self.action else ""

    actionKind = Property(str, methodcaller("_get_action_kind"), constant=True)


class SkinController(_SkinArtwork):
    changed = Signal()
    _finished = Signal(object, object)

    def __init__(self, root: Path, parent: QObject | None = None, *, eva08_archive: Path | None = None,
                 asuka_archive: Path | None = None):
        super().__init__(parent)
        self._store = SkinStore(root)
        self._contract = self._store.contract
        self._eva08_archive = eva08_archive
        self._builtin_archives = {
            identity: archive
            for identity, archive in ((EVA08_ID, eva08_archive), (ASUKA_ID, asuka_archive))
            if archive is not None
        }
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ButtonPointSkin")
        self._snapshot = SkinSnapshot()
        self._state = {"theme": "", "skins": {}}
        self._widgets = {}
        self._busy = False
        self._language = "zh-CN"
        self._message = ""
        self._error = None
        self._input_active = False
        self._system_dark = False
        self._requested_system_dark = False
        self._rejected_system_dark = None
        self._queued = None
        self._prepared = None
        self._match = ""
        self._theme = ""
        self._visual_consumer = False
        self._visual_previous = None
        self._visual_confirming = False
        self._visual_theme_previous = None
        self._visual_system_previous = None
        self._visual_system_only = False
        self._presentation_epoch = 0
        self._deferred_skin = None
        self._visual_error = None
        self._author_result = ""
        self._author_details = ""
        self._preview = None
        self._visual_timeout = QTimer(self)
        self._visual_timeout.setSingleShot(True)
        self._visual_timeout.timeout.connect(self._visual_timed_out)
        self._finished.connect(self._finish)
        pool = self._pool
        self.destroyed.connect(lambda: pool.shutdown(wait=False, cancel_futures=True))
        if self._store.root.is_dir():
            self._submit(self._start, self._started, "loading")

    def _start(self):
        snapshot, state, error = self._store.start()
        try:
            widgets = self._load_widgets(snapshot)
        except SkinError as exc:
            snapshot, state = self._store.apply("")
            widgets, error = {}, exc
        return snapshot, state, error, widgets

    def _started(self, result):
        self._snapshot, self._state, self._error, self._widgets = result
        self._theme = self._state.get("theme", "")
        self._message = "fallback" if self._error else ""

    def _submit(self, work, on_done, message=""):
        self._busy = True
        self._error = None
        self._message = message
        self.changed.emit()
        future = self._pool.submit(work)
        future.add_done_callback(lambda finished: self._notify(finished, on_done))

    def _notify(self, future, callback):
        try:
            self._finished.emit(future, callback)
        except RuntimeError:
            # Settings window exited while its task-local worker was running.
            pass

    @Slot(object, object)
    def _finish(self, future, callback):
        self._busy = False
        try:
            callback(future.result())
        except SkinError as exc:
            self._message, self._error = "", exc
        except OSError:
            self._message, self._error = "", SkinError("storage")
        finally:
            self.changed.emit()
            self._drain()

    def _get_generation(self):
        return self._snapshot.generation

    generation = Property(str, methodcaller("_get_generation"), notify=changed)

    def _get_theme(self):
        return self._theme

    theme = Property(str, methodcaller("_get_theme"), notify=changed)

    def _get_system_dark(self):
        return self._system_dark

    systemDark = Property(bool, methodcaller("_get_system_dark"), notify=changed)

    @Slot(bool)
    def setSystemDark(self, dark):
        if dark != self._requested_system_dark:
            self._rejected_system_dark = None
        self._requested_system_dark = dark
        self._drain()

    def _get_presentation_epoch(self):
        return self._presentation_epoch

    presentationEpoch = Property(int, methodcaller("_get_presentation_epoch"), notify=changed)

    def _get_busy(self):
        return self._busy or self.renderingPending or self._deferred_skin is not None

    busy = Property(bool, methodcaller("_get_busy"), notify=changed)

    def _get_rendering_pending(self):
        return self._visual_previous is not None and not self._visual_confirming

    renderingPending = Property(bool, methodcaller("_get_rendering_pending"), notify=changed)

    @Slot()
    def registerVisualConsumer(self):
        self._visual_consumer = True

    @Slot(int)
    def visualReady(self, epoch):
        if (not self.renderingPending or self._visual_error is not None
                or self._input_active or epoch != self.presentationEpoch):
            return
        self._visual_timeout.stop()
        if self._visual_system_only:
            self._visual_system_only = False
            self._visual_system_previous = None
            self._visual_previous = None
            self._message = "applied"
            self.changed.emit()
            QTimer.singleShot(0, self, self._drain)
            return
        self._visual_confirming = True
        generation = self.generation
        theme = self._theme if self._visual_theme_previous is not None else None

        def confirm():
            try:
                if theme is not None:
                    return self._store.set_theme(theme), None
                self._store.confirm_generation(generation)
                return None, None
            except (SkinError, OSError) as error:
                return None, error

        def confirmed(result):
            state, error = result
            self._visual_confirming = False
            if error is not None:
                self._recover_visual(epoch, "")
                return
            if state is not None:
                self._state = state
            self._visual_theme_previous = None
            self._visual_system_previous = None
            self._visual_previous = None
            self._message = "applied"

        self._submit(confirm, confirmed, "applying")

    @Slot(int, str)
    def visualError(self, epoch, slot):
        QTimer.singleShot(0, self, lambda: self._recover_visual(epoch, slot))

    def _visual_timed_out(self):
        self._recover_visual(self.presentationEpoch, "")

    def _recover_visual(self, epoch, slot):
        if epoch != self.presentationEpoch:
            return
        if self._busy or self._input_active:
            self._visual_error = (epoch, slot)
            return
        if not self.currentId and self._visual_previous is None:
            return
        previous = self._visual_previous
        self._visual_previous = None
        self._presentation_epoch += 1
        self._visual_timeout.stop()
        previous_dark = self._visual_system_previous
        self._visual_system_previous = None
        if previous_dark is not None:
            self._rejected_system_dark = self._system_dark
        if self._visual_system_only or self._visual_theme_previous is not None:
            if previous_dark is not None:
                self._system_dark = previous_dark
            if self._visual_theme_previous is not None:
                self._theme = self._visual_theme_previous
                self._visual_theme_previous = None
            self._visual_system_only = False
            self._message = ""
            self._error = SkinError("visual", slot)
            self.changed.emit()
            QTimer.singleShot(0, self, self._drain)
            return
        target, widgets = previous if previous is not None else (SkinSnapshot(), {})

        def restored(result):
            self._snapshot, self._state = result
            self._widgets = widgets
            if previous_dark is not None:
                self._system_dark = previous_dark
            self._message = ""
            self._error = SkinError("visual", slot)

        self._submit(lambda: self._store.apply_snapshot(target), restored, "applying")

    def _confirm_visible(self, previous):
        self._presentation_epoch += 1
        if self._visual_consumer:
            self._visual_previous = previous
            self._visual_timeout.start(4000)
            self._message = "applying"
        else:
            self._message = "applied"

    def _apply_observed_system_dark(self):
        if (self._system_dark == self._requested_system_dark
                or self._rejected_system_dark == self._requested_system_dark):
            return None
        previous = self._system_dark
        self._system_dark = self._requested_system_dark
        return previous

    def _get_waiting(self):
        return self._queued is not None or self._deferred_skin is not None

    waiting = Property(bool, methodcaller("_get_waiting"), notify=changed)

    def _get_current_id(self):
        return self._snapshot.skin_id

    currentId = Property(str, methodcaller("_get_current_id"), notify=changed)

    def _get_current_name(self):
        if self.currentId in BUILTIN_SKINS:
            return BUILTIN_SKINS[self.currentId][0]
        skin = self._state["skins"].get(self.currentId)
        return skin["name"] if skin else self._localized("Default appearance", "默认外观")

    currentName = Property(str, methodcaller("_get_current_name"), notify=changed)

    windowTitle = Property(str, methodcaller("_get_window_title"), notify=changed)

    def _get_editorial(self):
        return self._snapshot.editorial

    editorial = Property(bool, methodcaller("_get_editorial"), notify=changed)

    def _get_has_example_template(self):
        from .authoring import has_example_template

        return has_example_template()

    hasExampleTemplate = Property(bool, methodcaller("_get_has_example_template"), constant=True)

    def _get_installations(self):
        skins = self._state["skins"]
        entries = []
        for identity, (name, _archive) in BUILTIN_SKINS.items():
            if identity in self._builtin_archives or identity in skins:
                entries.append({"id": identity, "name": name, "builtin": True, "canRollback": False})
        entries.extend(
            {"id": identity, "name": skin["name"], "builtin": False, "canRollback": bool(skin["previous"])}
            for identity, skin in skins.items() if identity not in BUILTIN_SKINS
        )
        return entries

    installations = Property("QVariantList", methodcaller("_get_installations"), notify=changed)

    def _get_can_rollback(self):
        previous = self._state["skins"].get(self.currentId, {}).get("previous")
        return bool(previous and previous != self._snapshot.revision)

    canRollback = Property(bool, methodcaller("_get_can_rollback"), notify=changed)

    def _get_conflict_name(self):
        return self._state["skins"].get(self._match, {}).get("name", "")

    conflictName = Property(str, methodcaller("_get_conflict_name"), notify=changed)

    def _get_status(self):
        if self._error:
            return self._error.display(self._language)
        if self.waiting and not self._busy:
            return self._localized(*_MESSAGES["waiting"])
        return self._localized(*_MESSAGES[self._message]) if self._message else ""

    status = Property(str, methodcaller("_get_status"), notify=changed)

    def _get_details(self):
        snapshot = self._snapshot
        sections = []
        package = revision_metadata(self._state["skins"].get(self.currentId, {}), snapshot.revision)
        if package:
            labels = {
                "name": ("Package", "皮肤包"), "author": ("Author", "作者"), "version": ("Version", "版本"),
                "description": ("Description", "简介"), "source": ("Source", "来源"),
            }
            sections.append("\n".join(
                f"{self._localized(*labels[key])}  {package[key]}" for key in labels if key in package
            ))
        if snapshot.missing:
            sections.append(
                self._localized(
                    f"Built-in or base artwork used for {len(snapshot.missing)} slots",
                    f"{len(snapshot.missing)} 个槽位使用内置或基础素材",
                ) + "\n" + "\n".join(snapshot.missing)
            )
        if snapshot.orphaned:
            sections.append(
                self._localized("State images skipped because their base is missing", "下列状态图缺少基础图，已跳过")
                + "\n" + "\n".join(snapshot.orphaned)
            )
        return "\n\n".join(sections)

    details = Property(str, methodcaller("_get_details"), notify=changed)

    def _get_has_error(self):
        return self._error is not None

    hasError = Property(bool, methodcaller("_get_has_error"), notify=changed)

    def _localized(self, english, chinese):
        return chinese if self._language.startswith("zh") else english

    @Slot(str)
    def setLanguage(self, language):
        if self._language != language:
            self._language = language
            self.changed.emit()

    @Slot(str)
    def setTheme(self, theme):
        if theme in ("system", *THEMES) and (self._theme != theme or self._queued is not None):
            self._queue(("theme", theme, False))

    def _switch_theme(self, theme):
        previous = self._theme
        self._theme = theme  # Publish on the same input-safe boundary as a skin.
        if theme == "system":
            self._rejected_system_dark = None
        previous_dark = self._apply_observed_system_dark()
        if self._visual_consumer:
            self._visual_theme_previous = previous
            self._visual_system_previous = previous_dark
            self._confirm_visible((self._snapshot, self._widgets))
            self.changed.emit()
            return

        def store():
            try:
                return self._store.set_theme(theme), None
            except (SkinError, OSError) as error:
                return None, error

        def stored(result):
            state, error = result
            if error is not None:
                self._theme = previous
                self._error = error if isinstance(error, SkinError) else SkinError("storage")
                self._message = ""
            else:
                self._state = state
                self._message = "applied"

        self._submit(store, stored, "applying")

    def appearance_image_path(self, slot_id, dark):
        source = self.asset(slot_id, dark, self.generation).get("source")
        return Path(QUrl(source).toLocalFile()) if source else None

    def qt_image(self, slot_id, dark):
        key = (slot_id, bool(dark))
        image = self._widgets.get(key)
        if image is not None:
            return image
        slot = self._store.contract.by_id.get(slot_id)
        if slot is not None and slot.fallback:
            return self._widgets.get((self._store.contract.slots[slot.fallback].id, key[1]))
        return None

    @Slot(QUrl, str)
    def importFile(self, url, update=""):
        if self.busy or update in BUILTIN_SKINS or self._prepared is not None or not url.isLocalFile():
            return
        self._import_archive(Path(url.toLocalFile()), update)

    def _import_archive(self, archive, update, *, storage=None):
        def work():
            try:
                prepared = self._store.prepare(archive)
            finally:
                if storage is not None:
                    storage.cleanup()
            try:
                return prepared, *self._store.choices(prepared)
            except BaseException:
                prepared.close()
                raise

        def imported(result):
            self._prepared, duplicate, match = result
            if update:
                self._install(update)
            elif duplicate:
                self._prepared.close()
                self._prepared = None
                self._request_apply(duplicate)
            elif match:
                self._match = match
                self._message = "choose"
            else:
                self._install("")

        self._submit(work, imported, "importing")

    def _get_preview(self):
        return self._preview

    preview = Property(QObject, methodcaller("_get_preview"), notify=changed)

    def _preview_details(self, snapshot, metadata, android_discovered):
        lines = []
        labels = {
            "name": ("Package", "皮肤包"), "author": ("Author", "作者"), "version": ("Version", "版本"),
            "description": ("Description", "简介"), "source": ("Source", "来源"),
        }
        lines.extend(f"{self._localized(*labels[key])}  {metadata[key]}" for key in labels if key in metadata)
        if android_discovered:
            lines.append(self._localized("Android artwork detected. This preview validates Windows.",
                                         "检测到 Android 素材。此预览校验 Windows。"))
        if snapshot.directory is not None:
            for theme in THEMES:
                prefix = f"{theme}/"
                count = sum(path.startswith(prefix) and path not in snapshot.invisible for path in snapshot.hashes)
                transparent = sum(path.startswith(prefix) for path in snapshot.invisible)
                missing = sum(path.startswith(prefix) for path in snapshot.missing)
                skipped = sum(path.startswith(prefix) for path in snapshot.orphaned)
                title = self._localized("Light", "浅色") if theme == "light" else self._localized("Dark", "深色")
                lines.append(self._localized(
                    f"Windows {title} · {count} assets, {transparent} transparent, {missing} missing, {skipped} skipped",
                    f"Windows {title} · {count} 个素材，{transparent} 个透明占位，{missing} 个缺图，{skipped} 个跳过",
                ))
        return "\n".join(lines)

    def _request_preview(self, prepare):
        if self.busy or self._preview is not None or self._prepared is not None:
            return

        def work():
            result = prepare()
            snapshot, _, _, _, storage, _ = result
            try:
                return result, self._load_widgets(snapshot)
            except BaseException:
                if storage is not None:
                    storage.cleanup()
                raise

        def ready(prepared):
            result, widgets = prepared
            snapshot, name, metadata, android_discovered, storage, action = result
            self._preview = _SkinPreview(self._contract, snapshot, widgets, name,
                                         self._preview_details(snapshot, metadata, android_discovered),
                                         storage, action, self)
            self._message = ""

        self._submit(work, ready, "importing")

    def _preview_source(self, source: Path, *, update=None, installed=None, name=None):
        from .authoring import _directory_zip

        storage = TemporaryDirectory(prefix="buttonpoint-skin-preview-", ignore_cleanup_errors=True)
        root = Path(storage.name)
        try:
            if source.is_dir():
                try:
                    archive = _directory_zip(source, root)
                except ValueError as error:
                    raise SkinError("archive", source.name, str(error)) from error
            else:
                archive = root / source.name
                limit = self._contract.budget["archiveBytes"]
                with source.open("rb") as stream:
                    data = stream.read(limit + 1)
                if len(data) > limit:
                    raise SkinError("budget", source.name)
                archive.write_bytes(data)
            assets = root / "artwork"
            result = validate_archive(archive, assets, self._contract)
            snapshot = SkinSnapshot(
                skin_id="preview", revision=result.fingerprint, directory=assets, hashes=result.hashes,
                palettes=result.palettes, missing=result.missing, orphaned=result.orphaned,
                invisible=result.invisible, window_title=result.window_title, editorial=result.editorial,
            )
            with ZipFile(archive) as package:
                android_discovered = any(
                    path.lower().startswith("android/") or "/android/" in path.lower()
                    for path in package.namelist() if path.lower().endswith(".png")
                )
            action = ("apply", installed) if installed is not None else (
                ("import", archive, update) if update is not None else None
            )
            return snapshot, name or result.metadata.get("name", source.stem), result.metadata, android_discovered, storage, action
        except BaseException:
            storage.cleanup()
            raise

    @Slot(QUrl, str)
    def previewArchive(self, url, update=""):
        if url.isLocalFile() and update not in BUILTIN_SKINS:
            self._request_preview(lambda: self._preview_source(Path(url.toLocalFile()), update=update))

    @Slot(QUrl)
    def previewAuthorSource(self, url):
        if url.isLocalFile():
            self._request_preview(lambda: self._preview_source(Path(url.toLocalFile())))

    @Slot(str)
    def previewInstalled(self, identity):
        action = ("apply", identity) if identity != self.currentId else None
        if not identity:
            name = self._localized("Default appearance", "默认外观")
            self._request_preview(lambda: (SkinSnapshot(), name, {}, False, None, action))
            return
        if identity in self._builtin_archives:
            archive, name = self._builtin_archives[identity], BUILTIN_SKINS[identity][0]
            self._request_preview(lambda: self._preview_source(archive, installed=identity, name=name))
            return
        current_revision = self._snapshot.revision if identity == self.currentId else None

        def prepare():
            entry = self._store._read_state()["skins"].get(identity)
            if entry is None:
                raise SkinError("installed")
            revision = current_revision or entry["current"]
            snapshot = self._store._snapshot(identity, revision, revision)
            return snapshot, entry["name"], revision_metadata(entry, revision), False, None, action

        self._request_preview(prepare)

    @Slot()
    def closePreview(self):
        if self._preview is None:
            return
        preview, self._preview = self._preview, None
        self.changed.emit()
        if preview.storage is not None:
            QTimer.singleShot(0, self, preview.storage.cleanup)
        preview.deleteLater()

    @Slot()
    def confirmPreview(self):
        if self.busy or self._preview is None or not self._preview.action:
            return
        preview = self._preview
        if preview.action[0] == "import":
            _, archive, update = preview.action
            storage, preview.storage = preview.storage, None
            self.closePreview()
            self._import_archive(archive, update, storage=storage)
        else:
            _, identity = preview.action
            self.closePreview()
            self.applySkin(identity)

    @Slot(bool)
    def acceptImport(self, replace):
        if self.busy or self._prepared is None:
            return
        self._install(self._match if replace else "")

    @Slot()
    def cancelImport(self):
        if self._prepared is not None and not self._busy:
            prepared, self._prepared = self._prepared, None
            self._match = ""
            self._submit(prepared.close, self._cancelled)

    def _cancelled(self, _result):
        self._message = "cancelled"

    def _install(self, identity):
        prepared, self._prepared = self._prepared, None
        self._match = ""

        def installed(result):
            chosen, self._state = result
            self._request_apply(chosen)

        self._submit(lambda: self._store.install(prepared, identity), installed, "importing")

    @Slot(str)
    def applySkin(self, identity):
        self._request_apply(identity)

    @Slot()
    def restoreDefault(self):
        self._request_apply("")

    @Slot()
    def rollback(self):
        if self.canRollback:
            self._request_apply(self.currentId, rollback=True)

    @Slot()
    def cancelApply(self):
        if not self.waiting:
            return
        self._queued = None
        if self._deferred_skin is not None:
            self._discard_deferred_skin()
        else:
            self._message = "cancelled"
            self.changed.emit()

    def set_input_active(self, active):
        if self._input_active == active:
            return
        self._input_active = active
        if self.renderingPending:
            if active:
                self._visual_timeout.stop()
            else:
                self._visual_timeout.start(4000)
        if not active:
            # Let the release event finish dispatch before changing graphics.
            QTimer.singleShot(0, self, self._drain)

    def _request_apply(self, identity, rollback=False):
        self._queue(("skin", identity, rollback))

    def _queue(self, operation):
        self._queued = operation
        self._error = None
        if not self._busy:
            self.changed.emit()
        self._drain()

    def _discard_deferred_skin(self):
        self._deferred_skin = None
        previous = self._snapshot

        def restored(result):
            self._snapshot, self._state = result
            self._message = "cancelled"

        self._submit(lambda: self._store.apply_snapshot(previous), restored, "applying")

    def _publish_skin(self, result):
        previous = (self._snapshot, self._widgets)
        self._snapshot, self._state, self._widgets = result
        previous_dark = self._apply_observed_system_dark()
        if self._visual_consumer and self._theme not in THEMES:
            self._visual_system_previous = previous_dark
        self._confirm_visible(previous)

    def _drain(self):
        if self._busy or self._input_active:
            return
        if self._visual_error is not None:
            error, self._visual_error = self._visual_error, None
            self._recover_visual(*error)
            if self._busy:
                return
        if self.renderingPending:
            return
        if self._deferred_skin is not None:
            if self._queued is not None:
                self._discard_deferred_skin()
            else:
                result, self._deferred_skin = self._deferred_skin, None
                self._publish_skin(result)
                self.changed.emit()
            return
        if self._queued is None:
            previous = self._apply_observed_system_dark()
            if previous is not None:
                if self._visual_consumer and self._theme not in THEMES:
                    self._visual_system_previous = previous
                    self._visual_system_only = True
                    self._confirm_visible((self._snapshot, self._widgets))
                self.changed.emit()
            return
        (kind, value, rollback), self._queued = self._queued, None
        if kind == "theme":
            if self._theme != value:
                self._switch_theme(value)
            else:
                self.changed.emit()
                QTimer.singleShot(0, self, self._drain)
            return
        defer_commit = self._visual_consumer

        def work():
            widgets = {}

            def prepare(snapshot):
                widgets.update(self._load_widgets(snapshot))

            try:
                if value in self._builtin_archives:
                    self._store.install_builtin(value, self._builtin_archives[value])
                snapshot, state = self._store.apply(
                    value, rollback=rollback, prepare=prepare, defer_commit=defer_commit,
                    may_publish=lambda: not self._input_active,
                )
            except SkinSwitchDeferred:
                return None
            return snapshot, state, widgets

        def applied(result):
            if result is None:
                if self._queued is None:
                    self._queued = (kind, value, rollback)
                return
            if self._input_active or self._queued is not None:
                self._deferred_skin = result
            else:
                self._publish_skin(result)

        self._submit(work, applied, "applying")

    @Slot(str)
    def deleteSkin(self, identity):
        if self.busy or identity in ("", self.currentId) or identity in BUILTIN_SKINS:
            return

        def deleted(state):
            self._state = state
            self._message = "removed"

        self._submit(lambda: self._store.delete(identity), deleted)

    @Slot(str, str)
    def renameSkin(self, identity, name):
        if self.busy or identity == "" or identity in BUILTIN_SKINS or not name.strip():
            return

        def renamed(state):
            self._state = state
            self._message = ""

        self._submit(lambda: self._store.rename(identity, name), renamed)

    @Slot(QUrl)
    def saveTemplate(self, url):
        from .authoring import author_asset

        if self.busy or not url.isLocalFile():
            return

        def save():
            target = Path(url.toLocalFile())
            source = author_asset(_TEMPLATE, "bundled")
            if target.exists() and target.samefile(source):
                raise SkinError("storage", _TEMPLATE)
            write_bytes_atomic(target, source.read_bytes())

        def saved(_result):
            self._message = "saved"

        self._submit(save, saved)

    def _get_author_result(self):
        return self._author_result

    authorResult = Property(str, methodcaller("_get_author_result"), notify=changed)

    def _get_author_details(self):
        return self._author_details

    authorDetails = Property(str, methodcaller("_get_author_details"), notify=changed)

    def _author_task(self, operation):
        from tempfile import TemporaryDirectory
        from zipfile import BadZipFile

        if self.busy:
            return
        self._author_result = ""
        self._author_details = ""

        def work():
            try:
                with TemporaryDirectory(prefix="buttonpoint-author-") as scratch:
                    return operation(Path(scratch)), ""
            except SkinError as error:
                return {}, error.display(self._language)
            except (BadZipFile, KeyError, ValueError, OSError) as error:
                return {}, str(error)

        def done(result):
            report, error = result
            if error:
                self._author_result = error
                return
            lines = [f"SHA-256  {report['sha256']}"]
            files = []
            for platform, coverage in report["platforms"].items():
                if coverage["status"] != "validated-v1":
                    lines.append(platform + " · " + self._localized("Not validated", "未验证"))
                    continue
                for theme, data in coverage["themes"].items():
                    lines.append(self._localized(
                        f"{platform} {theme} · {len(data['effective'])} graphics, "
                        f"{len(data['transparent'])} placeholders, {len(data['missing'])} missing, "
                        f"{len(data['orphaned'])} skipped states",
                        f"{platform} {theme} · {len(data['effective'])} 个素材，"
                        f"{len(data['transparent'])} 个占位，{len(data['missing'])} 个缺图，"
                        f"{len(data['orphaned'])} 个跳过的状态",
                    ))
                    groups = (
                        ("effective", self._localized("Used", "有效")),
                        ("transparent", self._localized("Transparent", "透明占位")),
                        ("missing", self._localized("Missing, fallback applies", "缺图，使用回退")),
                        ("orphaned", self._localized("State skipped", "状态跳过")),
                    )
                    for key, label in groups:
                        files.extend(f"{platform}/{path}  ·  {label}" for path in data[key])
            self._author_result = "\n".join(lines)
            self._author_details = "\n".join(files)

        self._submit(work, done)

    @Slot(QUrl, "QVariantMap")
    def exportAuthorTemplate(self, url, options):
        from .authoring import export_template

        if url.isLocalFile():
            output = Path(url.toLocalFile())
            self._author_task(lambda scratch: export_template(output, options, scratch))

    @Slot(QUrl)
    def inspectAuthorSource(self, url):
        from .authoring import inspect

        if url.isLocalFile():
            source = Path(url.toLocalFile())
            self._author_task(lambda scratch: inspect(source, scratch, "auto"))

    @Slot(QUrl, QUrl)
    def buildAuthorSource(self, source, output):
        from .authoring import build

        if source.isLocalFile() and output.isLocalFile():
            directory, target = Path(source.toLocalFile()), Path(output.toLocalFile())
            self._author_task(lambda scratch: build(directory, target, scratch, "auto"))

    @Slot(QUrl, QUrl, "QVariantMap")
    def editAuthorArchive(self, source, output, options):
        from .authoring import edit_archive

        if source.isLocalFile() and output.isLocalFile():
            archive, target = Path(source.toLocalFile()), Path(output.toLocalFile())
            self._author_task(lambda scratch: edit_archive(archive, target, options, scratch))

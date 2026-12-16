"""Bounded, Qt-free snapshots for the bridge's layered Win32 windows."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Callable, Literal, Mapping

from .. import atomic_files, config
from .contract import Contract, strict_json

_GENERATION = re.compile(r"^[a-f0-9]{32}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_DESCRIPTOR_LIMIT = 32 * 1024
_NATIVE_SLOTS = {"mode": "voice/mode-bg", "level": "voice/level-bg"}
_THEMES = ("light", "dark")
ApplyResult = Literal["applied", "pending", "failed"]


def native_skin_root(private_root: Path) -> Path:
    return atomic_files.resolve_real_path(config.config_path(private_root)).parent / "skins-v1"


@dataclass(frozen=True, eq=False)
class NativeTexture:
    rgba: object  # Pillow Image, fully decoded on the snapshot worker.
    source_slice: tuple[int, int, int, int]
    insets: tuple[int, int, int, int]


@dataclass(frozen=True)
class NativeSnapshot:
    generation: str | None
    textures: Mapping[tuple[str, str], NativeTexture]

    def texture(self, kind: str, theme: str) -> NativeTexture | None:
        return self.textures.get((theme, kind))


DEFAULT_SNAPSHOT = NativeSnapshot(None, MappingProxyType({}))


def _bounded_read(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("oversized native skin data")
    return data


def _descriptor(root: Path, name: str) -> dict | None:
    try:
        data = _bounded_read(root / name, _DESCRIPTOR_LIMIT)
    except FileNotFoundError:
        return None
    value = strict_json(data, name)
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("generation"), str)
        or not _GENERATION.fullmatch(value["generation"])
        or not isinstance(value.get("assets"), dict)
    ):
        raise ValueError("invalid native skin descriptor")
    return value


def producer_stamp() -> dict:
    """An expiring, process-identified native preview of a desktop selection."""
    pid = os.getpid()
    born = None
    if os.name == "nt":
        from ..gadget_windows import GadgetAttachError, _process_birth_if_alive

        try:
            born = _process_birth_if_alive(pid)
        except GadgetAttachError:
            pass
    return {"pid": pid, "born": born, "deadline": time.time() + 18}


def _current_descriptor(root: Path) -> dict | None:
    active = _descriptor(root, "native-active.json")
    if not active or "producer" not in active:
        return active
    committed = _descriptor(root, "selection.json")
    if committed is not None and committed["generation"] == active["generation"]:
        return committed
    stamp = active["producer"]
    if not isinstance(stamp, dict) or type(stamp.get("pid")) is not int or not 0 < stamp["pid"] <= 0xFFFFFFFF:
        return committed
    deadline = stamp.get("deadline")
    if not isinstance(deadline, (int, float)) or not 0 < deadline - time.time() <= 18:
        return committed
    if os.name == "nt" and stamp["pid"] != os.getpid() and type(stamp.get("born")) is int:
        from ..gadget_windows import GadgetAttachError, _process_birth_if_alive

        try:
            if _process_birth_if_alive(stamp["pid"]) != stamp["born"]:
                return committed
        except GadgetAttachError:
            # A broker without process-query rights still expires the preview.
            pass
    return active


def _load_snapshot(root: Path, descriptor: dict, contract: Contract) -> NativeSnapshot:
    from PIL import Image

    assets = descriptor["assets"]
    if set(assets) - set(_THEMES):
        raise ValueError("unknown native skin theme")
    resolved_root = root.resolve(strict=True)
    textures = {}
    png_limit = contract.budget["pngBytes"]
    for theme, theme_assets in assets.items():
        if not isinstance(theme_assets, dict) or set(theme_assets) - set(_NATIVE_SLOTS):
            raise ValueError("unknown native skin slot")
        for kind, entry in theme_assets.items():
            if not isinstance(entry, dict):
                raise ValueError("invalid native image descriptor")
            path_value = entry.get("path")
            digest = entry.get("sha256")
            if not isinstance(path_value, str) or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise ValueError("invalid native image descriptor")
            relative = PurePosixPath(path_value)
            if (
                relative.as_posix() != path_value or relative.is_absolute()
                or ".." in relative.parts or ":" in path_value or "\\" in path_value
            ):
                raise ValueError("invalid native image path")
            slot = contract.by_id[_NATIVE_SLOTS[kind]]
            if tuple(relative.parts[-3:]) != (theme, "voice", f"{kind}-bg.png"):
                raise ValueError("native image path does not match its slot")
            if entry.get("slice") != list(slot.source_slice) or entry.get("insets") != list(slot.insets):
                raise ValueError("native image slicing disagrees with the contract")
            path = resolved_root.joinpath(*relative.parts)
            if path.resolve(strict=True) != path:
                raise ValueError("native image path was redirected")
            data = _bounded_read(path, png_limit)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("native image digest mismatch")
            normalized, _ = contract.validate_png(data, slot, slot.path)
            with Image.open(io.BytesIO(normalized), formats=("PNG",)) as image:
                pixels = image.convert("RGBa")
            textures[theme, kind] = NativeTexture(pixels, slot.source_slice, slot.insets)
    return NativeSnapshot(descriptor["generation"], MappingProxyType(textures))


class NativeSkinWatcher:
    """A lease for one running bridge, with preparation and application receipts."""

    def __init__(self, root: Path, apply: Callable[[NativeSnapshot], ApplyResult], logger=None):
        self._root = root
        self._apply = apply
        self._logger = logger
        self._end = threading.Event()
        self._lease = root / "native-consumers" / f"{os.getpid()}-{uuid.uuid4().hex}.json"
        self._thread = threading.Thread(target=self._run, name="buttonpoint-native-skin", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 1.5) -> bool:
        self._end.set()
        if self._thread.ident is None:
            return True
        if threading.current_thread() is self._thread:
            return False
        self._thread.join(max(0.0, timeout))
        return not self._thread.is_alive()

    def _run(self) -> None:
        prepared = DEFAULT_SNAPSHOT
        applied = None
        failed_prepare = None
        failed_apply = None
        pending = DEFAULT_SNAPSHOT
        last_written = None
        next_heartbeat = 0.0
        logged_error = None
        contract = None
        try:
            while not self._end.is_set():
                try:
                    if contract is None:
                        contract = Contract("windows")
                    request = _descriptor(self._root, "native-request.json")
                    if request is None:
                        prepared = DEFAULT_SNAPSHOT
                        failed_prepare = None
                    elif request["generation"] not in (prepared.generation, failed_prepare):
                        try:
                            prepared = _load_snapshot(self._root, request, contract)
                            failed_prepare = None
                        except (OSError, ValueError):
                            failed_prepare = request["generation"]
                    current = _current_descriptor(self._root)
                    generation = current["generation"] if current else None
                    if generation != applied and (failed_apply is None or generation != failed_apply):
                        try:
                            if generation is None:
                                pending = DEFAULT_SNAPSHOT
                            elif generation == prepared.generation:
                                pending = prepared
                            elif generation != pending.generation:
                                pending = _load_snapshot(self._root, current, contract)
                            outcome = self._apply(pending)
                        except (OSError, ValueError):
                            outcome = "failed"
                        if outcome == "applied":
                            applied = generation
                            failed_apply = None
                            pending = DEFAULT_SNAPSHOT
                        elif outcome == "failed":
                            failed_apply = generation
                    state = (prepared.generation, applied, failed_prepare or failed_apply)
                    now = time.monotonic()
                    if last_written != state or now >= next_heartbeat:
                        ready, applied_generation, failed = state
                        content = json.dumps({"updated": time.time(), "ready": ready,
                                              "applied": applied_generation, "failed": failed})
                        atomic_files.write_text_atomic(self._lease, content)
                        last_written = state
                        next_heartbeat = now + 0.75
                    logged_error = None
                except (OSError, ValueError, ImportError) as exc:
                    error_type = type(exc).__name__
                    if self._logger is not None and error_type != logged_error:
                        self._logger.warning("native skin sync unavailable: %s", error_type)
                    logged_error = error_type
                self._end.wait(0.10)
        finally:
            atomic_files.unlink_quietly(self._lease)


@lru_cache(maxsize=12)
def native_surface(
    texture: NativeTexture,
    size: tuple[int, int],
    scale: float,
    ink_rgb: tuple[int, int, int],
    plate: tuple[int, int, int, int],
) -> bytes | None:
    """Return a finished bottom-up, premultiplied BGRA surface for one geometry."""
    from PIL import Image, ImageDraw

    width, height = size
    source_width, source_height = texture.rgba.size
    sl, st, sr, sb = texture.source_slice
    left, top, right, bottom = (round(n * scale) for n in texture.insets)
    if width < left + right or height < top + bottom:
        return None
    source_x = (0, sl, source_width - sr, source_width)
    source_y = (0, st, source_height - sb, source_height)
    target_x = (0, left, width - right, width)
    target_y = (0, top, height - bottom, height)
    surface = Image.new("RGBa", size)
    for row in range(3):
        for col in range(3):
            dw = target_x[col + 1] - target_x[col]
            dh = target_y[row + 1] - target_y[row]
            if dw <= 0 or dh <= 0:
                continue
            box = (source_x[col], source_y[row], source_x[col + 1], source_y[row + 1])
            tile = texture.rgba.resize((dw, dh), Image.Resampling.BILINEAR, box=box)
            surface.paste(tile, (target_x[col], target_y[row]))
    # Choose the more readable opaque plate for the user's unchanged ink color.
    linear = [c / 255 for c in ink_rgb]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in linear]
    luminance = sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    plate_value = 0 if (luminance + .05) / .05 >= 1.05 / (luminance + .05) else 255
    ImageDraw.Draw(surface).rounded_rectangle(
        plate, radius=max(1, round(3 * scale)), fill=(plate_value,) * 3 + (255,),
    )
    red, green, blue, alpha = surface.transpose(Image.Transpose.FLIP_TOP_BOTTOM).split()
    return Image.merge("RGBA", (blue, green, red, alpha)).tobytes()

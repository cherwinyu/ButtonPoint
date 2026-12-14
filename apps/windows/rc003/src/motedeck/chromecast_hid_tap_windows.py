"""Read selected Chromecast HID notifications when BTHPORT omits report bytes.

The callback is private Windows code. A matching module hash or matching public
PDB is required before attaching. An adapter address match is required before
any report is delivered; this module never modifies the Windows report.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import struct
import subprocess
import threading
import time
from urllib.parse import urlsplit
import uuid

from . import remote_layout, remote_selection


MODULE = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "umdf" / "microsoft.bluetooth.profiles.hidovergatt.dll"
_TESTED_SHA256 = "8a18571ddfa447bd590354ccdf7800b815a098806359ab195d395158f9d07cc5"
_TESTED_RVA = 0x12FCC
# Additional Windows image validated against its matching Microsoft public PDB.
_KNOWN_BUILD_RVAS = {
    _TESTED_SHA256: _TESTED_RVA,
    "63633289822aa0157adb32e0ec062bf0f3cb31db25bdfc92eb8e39cea0a5475a": 0x18DAC,
}
_SYMBOL_HOST = "msdl.microsoft.com"
_PDB_NOT_FOUND = set()
_PDB_SIGNATURE = b"Microsoft C/C++ MSF 7.00"
_PDB_MAX_BYTES = 2_097_152
_HID_SERVICE = "{00001812-0000-1000-8000-00805f9b34fb}"
# A: eight-byte reports; B: two-byte Consumer usages from the same model family.
_GOOGLE_HARDWARE = (
    "dev_vid&0118d1_pid&9450_rev&0110",
    "dev_vid&0218d1_pid&9450_rev&011b",
)
_ADDRESS_SUFFIX = re.compile(r"_([0-9a-f]{12})$", re.I)
_SYMBOL = "Microsoft::Bluetooth::Profiles::HidOverGatt::HogpGattAdapter::OnReportValueChanged"


class TapError(RuntimeError):
    pass


def selected_host_and_address(entity: str) -> tuple[int, str]:
    """Resolve exactly one selected Google HID service from Windows PnP."""
    import winreg

    if not remote_selection.valid_key(entity):
        raise TapError("hid_source_unconfirmed")
    found = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\BTHLEDevice") as root:
            count = winreg.QueryInfoKey(root)[0]
            for index in range(count):
                name = winreg.EnumKey(root, index)
                folded = name.casefold()
                if not folded.startswith(_HID_SERVICE) or not any(hardware in folded for hardware in _GOOGLE_HARDWARE):
                    continue
                address = _ADDRESS_SUFFIX.search(name)
                if address is None:
                    continue
                with winreg.OpenKey(root, name) as service:
                    for member in range(winreg.QueryInfoKey(service)[0]):
                        instance = winreg.EnumKey(service, member)
                        with winreg.OpenKey(service, instance) as key:
                            try:
                                container, _ = winreg.QueryValueEx(key, "ContainerID")
                            except OSError:
                                continue
                            if remote_selection.container_key(container) != entity:
                                continue
                            with winreg.OpenKey(key, r"Device Parameters\WUDFDiagnosticInfo") as info:
                                pid, _ = winreg.QueryValueEx(info, "HostPid")
                            if type(pid) is int and pid > 0:
                                found.add((pid, address.group(1).lower()))
    except (OSError, ValueError) as exc:
        raise TapError("hid_source_unconfirmed") from exc
    if len(found) != 1:
        raise TapError("hid_source_unconfirmed")
    return found.pop()


def _pdb_identity(path: Path) -> tuple[str, str]:
    import pefile

    image = pefile.PE(str(path), fast_load=False)
    try:
        entries = [entry for entry in image.DIRECTORY_ENTRY_DEBUG if entry.struct.Type == 2]
        if len(entries) != 1:
            raise TapError("hid_symbol_unavailable")
        entry = entries[0]
        with path.open("rb") as stream:
            stream.seek(entry.struct.PointerToRawData)
            record = stream.read(entry.struct.SizeOfData)
        if record[:4] != b"RSDS" or len(record) < 28:
            raise TapError("hid_symbol_unavailable")
        name = record[24:].split(b"\0", 1)[0].decode("ascii")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.pdb", name, re.I):
            raise TapError("hid_symbol_unavailable")
        index = uuid.UUID(bytes_le=record[4:20]).hex.upper() + f"{struct.unpack_from('<I', record, 20)[0]:X}"
        return name, index
    finally:
        image.close()


def _symbol_cache() -> Path:
    root = os.environ.get("LOCALAPPDATA")
    if not root:
        raise TapError("hid_symbol_unavailable")
    from . import private_profile
    # Private tree: never create or download into official RemoteMic paths.
    return private_profile.config_root_for_base(root) / "HidSymbols"


def _system_proxy() -> str:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except (ImportError, OSError):
        return ""
    if type(enabled) is not int or not enabled or not isinstance(server, str):
        return ""
    server = server.strip()
    if "=" in server:
        entries = {}
        for field in server.split(";"):
            kind, separator, value = field.partition("=")
            if separator:
                entries[kind.strip().lower()] = value.strip()
        server = entries.get("https") or entries.get("http") or ""
    if not server:
        return ""
    proxy = server if "://" in server else "http://" + server
    try:
        parsed = urlsplit(proxy)
        port = parsed.port
        if (parsed.scheme in {"http", "https"} and parsed.hostname and " " not in parsed.hostname
            and (port is None or port > 0) and parsed.username is None
            and not (parsed.query or parsed.fragment) and parsed.path in {"", "/"}):
            return proxy
    except ValueError:
        pass
    return ""


def _check_lookup_cancelled(cancelled) -> None:
    if cancelled is not None and cancelled.is_set():
        raise TapError("hid_symbol_unavailable")


def _valid_pdb(path: Path) -> bool:
    try:
        if not 100_000 <= path.stat().st_size <= _PDB_MAX_BYTES:
            return False
        with path.open("rb") as stream:
            return stream.read(len(_PDB_SIGNATURE)) == _PDB_SIGNATURE
    except OSError:
        return False


def _fetch_pdb(url: str, temporary: Path, proxy: str, cancelled) -> tuple[int, bool]:
    _check_lookup_cancelled(cancelled)
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    command = [
        str(curl), "--disable", "--location", "--silent", "--proto", "=https", "--proto-redir", "=https",
        "--connect-timeout", "4", "--max-time", "10", "--max-filesize", str(_PDB_MAX_BYTES),
        "--write-out", "%{http_code}\n%{url_effective}", "--output", str(temporary),
        "--proxy", proxy, "--noproxy", "" if proxy else "*", url,
    ]
    try:
        with subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            deadline = time.monotonic() + 12
            try:
                while True:
                    _check_lookup_cancelled(cancelled)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return -1, False
                    try:
                        stdout, _ = process.communicate(timeout=min(.1, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.returncode is None:
                    process.kill()
                    process.communicate()
            _check_lookup_cancelled(cancelled)
            if process.returncode != 0:
                return -1, False
            status_text, _, effective_url = stdout.decode("ascii", "replace").partition("\n")
            status = int(status_text) if re.fullmatch("[0-9]{3}", status_text) else -1
            if status == 404 and urlsplit(effective_url.strip()).hostname != _SYMBOL_HOST:
                return -1, False
            return status, status == 200 and _valid_pdb(temporary)
    except (OSError, ValueError):
        return -1, False


def _ensure_pdb(module: Path, *, cancelled=None) -> Path:
    _check_lookup_cancelled(cancelled)
    try:
        name, index = _pdb_identity(module)
        target = _symbol_cache() / name / index / name
        if _valid_pdb(target):
            return target
        key = (name, index)
        if key in _PDB_NOT_FOUND:
            raise TapError("hid_symbol_unavailable")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f"{name}.{os.getpid()}.{threading.get_ident()}.tmp")
        url = f"https://{_SYMBOL_HOST}/download/symbols/{name}/{index}/{name}"
        proxy = _system_proxy()
        for route in (proxy, "") if proxy else ("",):
            try:
                status, complete = _fetch_pdb(url, temporary, route, cancelled)
                _check_lookup_cancelled(cancelled)
                if complete:
                    os.replace(temporary, target)
                    return target
                # A proxy-generated 404 is not proof of Microsoft symbol absence.
                if not route and status == 404:
                    _PDB_NOT_FOUND.add(key)
            finally:
                temporary.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        raise TapError("hid_symbol_unavailable") from exc
    raise TapError("hid_symbol_unavailable")


class _SymbolInfo(ctypes.Structure):
    _fields_ = [("SizeOfStruct", wintypes.ULONG), ("TypeIndex", wintypes.ULONG),
                ("Reserved", ctypes.c_ulonglong * 2), ("Index", wintypes.ULONG),
                ("Size", wintypes.ULONG), ("ModBase", ctypes.c_ulonglong),
                ("Flags", wintypes.ULONG), ("Value", ctypes.c_ulonglong),
                ("Address", ctypes.c_ulonglong), ("Register", wintypes.ULONG),
                ("Scope", wintypes.ULONG), ("Tag", wintypes.ULONG),
                ("NameLen", wintypes.ULONG), ("MaxNameLen", wintypes.ULONG),
                ("Name", wintypes.WCHAR * 1)]


def _resolve_pdb_symbol(module: Path, *, cancelled=None) -> int:
    _ensure_pdb(module, cancelled=cancelled)
    _check_lookup_cancelled(cancelled)
    dbghelp = ctypes.WinDLL("dbghelp", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    process = kernel32.GetCurrentProcess()
    dbghelp.SymInitializeW.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR, wintypes.BOOL)
    dbghelp.SymInitializeW.restype = wintypes.BOOL
    dbghelp.SymLoadModuleExW.argtypes = (wintypes.HANDLE, wintypes.HANDLE, wintypes.LPCWSTR,
        wintypes.LPCWSTR, ctypes.c_ulonglong, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD)
    dbghelp.SymLoadModuleExW.restype = ctypes.c_ulonglong
    dbghelp.SymEnumSymbolsW.argtypes = (wintypes.HANDLE, ctypes.c_ulonglong, wintypes.LPCWSTR,
                                       ctypes.c_void_p, wintypes.LPVOID)
    dbghelp.SymEnumSymbolsW.restype = wintypes.BOOL
    dbghelp.SymCleanup.argtypes = (wintypes.HANDLE,)
    dbghelp.SymCleanup.restype = wintypes.BOOL
    if not dbghelp.SymInitializeW(process, str(_symbol_cache()), False):
        raise TapError("hid_symbol_unavailable")
    try:
        base = dbghelp.SymLoadModuleExW(process, None, str(module), None, 0, 0, None, 0)
        if not base:
            raise TapError("hid_symbol_unavailable")
        matches = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.POINTER(_SymbolInfo), wintypes.ULONG, wintypes.LPVOID)

        def collect(pointer, _size, _context):
            item = pointer.contents
            name = ctypes.wstring_at(ctypes.addressof(item) + _SymbolInfo.Name.offset, item.NameLen).rstrip("\0")
            if name == _SYMBOL:
                matches.append(item.Address - base)
            return True

        callback = callback_type(collect)
        if not dbghelp.SymEnumSymbolsW(process, base, "*", callback, None) or len(matches) != 1:
            raise TapError("hid_symbol_unavailable")
        return matches[0]
    finally:
        dbghelp.SymCleanup(process)


def callback_rva(module: Path = MODULE, *, cancelled=None) -> int:
    _check_lookup_cancelled(cancelled)
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    rva = _KNOWN_BUILD_RVAS.get(digest)
    if rva is None:
        rva = _resolve_pdb_symbol(module, cancelled=cancelled)
    _check_lookup_cancelled(cancelled)
    import pefile

    image = pefile.PE(str(module), fast_load=True)
    try:
        executable = [section for section in image.sections if section.Characteristics & 0x20000000
                      and section.VirtualAddress <= rva < section.VirtualAddress + max(section.Misc_VirtualSize, section.SizeOfRawData)]
        if len(executable) != 1:
            raise TapError("hid_symbol_unavailable")
    finally:
        image.close()
    return rva


_SCRIPT = r"""
const expectedPath = __PATH__;
const expectedAddress = __ADDRESS__;
const consumerCodes = __CONSUMER_CODES__;
const directCodes = __DIRECT_CODES__;
const module = Process.findModuleByName("microsoft.bluetooth.profiles.hidovergatt.dll");
if (module === null || module.path.toLowerCase().replace(/\\/g, "/") !== expectedPath)
  throw new Error("module_mismatch");
const callback = module.base.add(__RVA__);
const iid = Memory.alloc(16);
iid.writeByteArray([0xef,0x0f,0x5a,0x90,0x53,0xbc,0xdf,0x11,0x8c,0x49,0x00,0x1e,0x4f,0xc6,0x86,0xda]);
let addressSeen = false;
function method(object, slot, result, args) {
  return new NativeFunction(object.readPointer().add(slot * Process.pointerSize).readPointer(), result, args);
}
function addressMatches(adapter) {
  // The adapter address sits at a driver-specific offset: some builds keep it
  // at +24, others at +8 (where +24 is a per-report interface pointer). Scan
  // the leading bytes for the MAC in either byte order instead of trusting one
  // fixed offset.
  const bytes = new Uint8Array(adapter.readByteArray(64));
  const reversed = expectedAddress.slice().reverse();
  for (let offset = 0; offset + 6 <= bytes.length; offset++) {
    let forward = true, backward = true;
    for (let i = 0; i < 6; i++) {
      if (bytes[offset + i] !== expectedAddress[i]) forward = false;
      if (bytes[offset + i] !== reversed[i]) backward = false;
    }
    if (forward || backward) return true;
  }
  return false;
}
function report(buffer) {
  let access = ptr(0);
  try {
    if (buffer.isNull()) return null;
    const sizeOut = Memory.alloc(4);
    if (method(buffer, 7, "int", ["pointer", "pointer"])(buffer, sizeOut) !== 0) return null;
    const size = sizeOut.readU32();
    if (size !== 8 && size !== 2) return null;
    const accessOut = Memory.alloc(Process.pointerSize);
    if (method(buffer, 0, "int", ["pointer", "pointer", "pointer"])(buffer, iid, accessOut) !== 0) return null;
    access = accessOut.readPointer();
    const bytesOut = Memory.alloc(Process.pointerSize);
    if (method(access, 3, "int", ["pointer", "pointer"])(access, bytesOut) !== 0) return null;
    const bytes = new Uint8Array(bytesOut.readPointer().readByteArray(size));
    if (size === 2) {
      // GATT omits the 0x02 report ID added by the downstream Windows copy.
      // Normalize only known Consumer usages from the selected adapter.
      const usage = bytes[0] | (bytes[1] << 8);
      let code = usage === 0 ? 0 : consumerCodes[usage];
      if (code === undefined && bytes[1] === 0 && directCodes.indexOf(bytes[0]) >= 0)
        code = bytes[0];
      if (code === undefined) return null;
      return new Uint8Array([code, 0, 0, 0, 0, 0, 0, 0]);
    }
    return bytes;
  } finally {
    if (!access.isNull()) method(access, 2, "uint32", ["pointer"])(access);
  }
}
Interceptor.attach(callback, {onEnter(args) {
  try {
    if (!addressMatches(args[0])) return;
    addressSeen = true;
    const bytes = report(args[2]);
    if (bytes === null) return;
    const valid = bytes.slice(1).every(value => value === 0) &&
                  (bytes[0] === 0 || [1,3,4,5,6,7,8,10,11,12,13,14,15,17].includes(bytes[0]));
    if (!valid) return;
    // The sender interface pointer changes between reports on this driver.
    // Bind by the selected adapter address, never by that transient pointer.
    send({kind:"report", value:Array.from(bytes).map(x => x.toString(16).padStart(2,"0")).join("")});
  } catch (_) {
    if (addressSeen) send({kind:"error", reason:"hid_callback_failed"});
  }
}});
send({kind:"hook_ready"});
"""


class HidTap:
    def __init__(self, entity: str):
        self.entity = entity
        self.events = queue.Queue(maxsize=256)
        self.overflow = threading.Event()
        self._start_cancelled = threading.Event()
        self._detached = threading.Event()
        self.session = self.script = None
        self.pid = self.address = None

    def _put(self, event):
        try:
            self.events.put_nowait(event)
        except queue.Full:
            # A dropped release is unsafe. Discard the backlog and stop.
            self.overflow.set()

    def cancel_start(self):
        self._start_cancelled.set()

    def start(self):
        import frida
        pid, address = selected_host_and_address(self.entity)
        rva = callback_rva(cancelled=self._start_cancelled)
        source = (_SCRIPT.replace("__PATH__", json.dumps(str(MODULE).lower().replace("\\", "/")))
                 .replace("__ADDRESS__", json.dumps(list(bytes.fromhex(address)[::-1])))
                 .replace("__RVA__", str(rva))
                 .replace("__CONSUMER_CODES__", json.dumps({
                     usage: remote_layout.CHROMECAST_REPORT_CODES[key]
                     for key, usage in remote_layout.CHROMECAST_CONSUMER_USAGES.items()
                 }))
                 .replace("__DIRECT_CODES__", json.dumps(sorted(set(remote_layout.CHROMECAST_REPORT_CODES.values())))))
        self.pid, self.address = pid, address
        try:
            _check_lookup_cancelled(self._start_cancelled)
            if selected_host_and_address(self.entity) != (pid, address):
                raise TapError("hid_source_unconfirmed")
            self.session = frida.attach(pid)
            _check_lookup_cancelled(self._start_cancelled)
            def on_detached(*_):
                self._detached.set()
                self._put(("error", "hid_host_detached", 0.0))

            self.session.on("detached", on_detached)
            self.script = self.session.create_script(source)

            def on_message(message, _data):
                import time
                if message.get("type") != "send":
                    self._put(("error", "hid_callback_failed", 0.0))
                    return
                item = message.get("payload", {})
                if item.get("kind") == "report":
                    self._put(("report", item.get("value"), time.monotonic()))
                elif item.get("kind") == "hook_ready":
                    self._put(("hook_ready", "", time.monotonic()))
                elif item.get("kind") == "error":
                    self._put(("error", item.get("reason", "hid_callback_failed"), 0.0))

            self.script.on("message", on_message)
            self.script.load()
            if selected_host_and_address(self.entity) != (pid, address):
                raise TapError("hid_source_unconfirmed")
        except Exception:
            self.close()
            raise

    def poll(self):
        if self.overflow.is_set():
            return [("error", "hid_queue_overflow", 0.0)]
        result = []
        for _ in range(128):
            try:
                result.append(self.events.get_nowait())
            except queue.Empty:
                break
        return result

    def source_alive(self):
        return selected_host_and_address(self.entity) == (self.pid, self.address)

    def close(self):
        if self.script is not None:
            try:
                self.script.unload()
            except Exception:
                pass
            self.script = None
        if self.session is not None:
            try:
                self.session.detach()
            except Exception as exc:
                if not self._detached.is_set():
                    raise TapError("cleanup_failed") from exc
            self.session = None

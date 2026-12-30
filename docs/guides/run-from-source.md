# Run Windows from source

Open Windows PowerShell in the repository root. Windows x64 and Python 3.12 are required.

```powershell
Set-Location apps/windows/rc003
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
.\.venv\Scripts\python.exe -m motedeck --settings
```

Once Settings opens, follow the [first-use guide](first-use.md) to select a device and configure buttons and voice input.

- For data-directory isolation from the official application, see [private runtime instructions](private-mouse-control.md#configuration-isolation).
- To use WeType continuation from source on Windows, ButtonPoint automatically compiles and refreshes `WeTypeMicProbe.exe` under `apps/windows/rc003/.build/wetype_probe/` whenever it is missing or when its C# sources change (such as after `git pull`). You can also pre-build it manually with `powershell -ExecutionPolicy Bypass -File ./apps/windows/rc003/build/wetype_probe/build-probe.ps1`. Windows packages include the probe automatically. [Long-utterance continuation buffering](../../plugins/WeTypeAutoContinuation/README.md)
- If the Devices page reports a missing button component, obtain and verify the dependency using the [button component instructions](private-mouse-control.md#button-component-frida-gadget).
- For tests, see the [development and maintenance index](../development/testing.md). For private-package delivery constraints, see [RC003 builds and releases](../development/packaging-and-release.md).

## Desktop and Start menu shortcuts

From the same `apps/windows/rc003` directory, run either command or both.

```powershell
.\build\install-dev-shortcut.ps1
.\build\install-dev-shortcut.ps1 -StartMenu
```

Each command creates a **ButtonPoint** shortcut for the current user. Both open Settings with this checkout's Python environment and icon. They leave the sign-in preference alone. Use `-ShortcutPath` with a new absolute `.lnk` path if the default name belongs to another installation. Back up any older custom launcher separately.

On another PC, prepare a fresh virtual environment and the verified button component there, then rerun these commands. Shortcuts contain local paths. Pair and select the remote on that PC and record its first key and wake behavior using the [field checklist](../development/field-acceptance.md).

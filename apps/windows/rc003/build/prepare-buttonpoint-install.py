"""Make the exact program payload and native uninstall list for ButtonPoint Setup."""

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def runtime_paths(runtime, inventory, content):
    paths = inventory.read_text(encoding="utf-8").splitlines()
    hashes = content.read_text(encoding="utf-8").splitlines()
    if not paths or len(paths) != len(hashes):
        raise ValueError("The candidate inventory and digest list differ")
    files = {name.replace("\\", "/"): runtime / name for name in paths}
    if len(files) != len(paths) or any(digest(path) != expected.lower() for path, expected in zip(files.values(), hashes)):
        raise ValueError("The candidate files changed before installer packaging")
    return files


def runtime_executable(files, receipt, signed_main_sha256=None):
    version = receipt["version"]
    if signed_main_sha256 is not None:
        name = f"ButtonPoint {version}.exe"
        if not re.fullmatch("[0-9a-fA-F]{64}", signed_main_sha256) or files.get(name) != signed_main_sha256.lower():
            raise ValueError("The signed main executable differs from the verified copy")
        return name
    executables = [name for name, sha in files.items()
                   if "/" not in name and name.endswith(f" {version}.exe") and sha == receipt["main_exe_sha256"].lower()]
    if len(executables) != 1:
        raise ValueError("The installer inventory does not identify the frozen executable")
    return executables[0]


def previous_installations(catalogue, target_version=None):
    if catalogue is None:
        return {}
    versions = {}
    sources = {
        "0.8.97": ("8c82acdbd1bfc6dcec2a7c4fa6b5d802cec1a2ff", "80e94effd6720e96e6f561cfde1e7641b0b56042"),
        "0.8.98": ("fb20a31ddfd74d192eb4dc57e2eb3193239a2c54", "178094a2af9f81dcb5c72f2641008d66453d7d21"),
        "0.8.99-rc1": ("f6cde00e1da498a7f7a080b2bf7f9c755d4cce24", "9bde18716308268b088def9b9a192f5e9ee3c984"),
    }
    for entry in json.loads(catalogue.read_text(encoding="utf-8-sig")):
        if entry.get("product") == "ButtonPoint":
            version = entry["version"]
            if (not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
                    or version in versions or version in sources or not target_version
                    or tuple(map(int, version.split("."))) >= tuple(map(int, target_version.split(".")))):
                raise ValueError("Expected a unique, older ButtonPoint source version")
            # Only portable digests from a reviewed build belong in Setup.
            # In particular, do not derive this allowlist from an installed PC.
            fields = {"source_commit": 40, "source_tree": 40, "installer_sha256": 64,
                      "manifest_sha256": 64, "uninstaller_sha256": 64}
            if any(not re.fullmatch(f"[a-fA-F0-9]{{{size}}}", entry.get(key, "")) for key, size in fields.items()):
                raise ValueError("Incomplete ButtonPoint predecessor provenance")
            versions[version] = {
                "product": "ButtonPoint", "executable": f"ButtonPoint {version}.exe",
                "manifest_sha256": entry["manifest_sha256"].lower(),
                "installer": entry["installer_sha256"].lower(), "uninstaller": entry["uninstaller_sha256"].lower(),
                "source_commit": entry["source_commit"], "source_tree": entry["source_tree"],
            }
            continue
        directory = Path(entry["installer_directory"]).resolve(strict=True)
        installer = json.loads((directory / "clickpilot-installer.json").read_bytes())
        candidate = directory.parent
        receipt_path = candidate / "clickpilot-candidate.json"
        receipt = json.loads(receipt_path.read_bytes())
        version = installer["version"]
        if version not in sources or version in versions:
            raise ValueError(f"Unrecognized or duplicate legacy source version: {version}")
        commit, tree = sources[version]
        binary = directory / f"ClickPilotSetup-{version}-unsigned.exe"
        inventory = directory / "clickpilot-runtime-files.txt"
        uninstaller = entry["uninstaller_sha256"].lower()
        if (installer["source_commit"], installer["source_tree"]) != (commit, tree) or (
            receipt["source_commit"], receipt["source_tree"], receipt["version"]
        ) != (commit, tree, version) or not re.fullmatch("[a-f0-9]{64}", uninstaller):
            raise ValueError("The legacy installer does not match an admitted source generation")
        if (digest(binary) != installer["sha256"].lower()
                or installer["sha256"].lower() != entry["installer_sha256"].lower()
                or digest(receipt_path) != installer["runtime_receipt_sha256"].lower()
                or digest(inventory) != installer["runtime_inventory_sha256"].lower()):
            raise ValueError("The legacy installer or candidate receipt differs from the verified input")
        runtime = candidate / "dist/RemoteMicRC003"
        files = {name.replace("\\", "/"): digest(runtime / name)
                 for name in inventory.read_text(encoding="utf-8").splitlines()}
        files[receipt_path.name] = digest(receipt_path)
        files[inventory.name] = digest(inventory)
        content = directory / "clickpilot-runtime-sha256.txt"
        if version != "0.8.97":
            if digest(content) != installer["runtime_content_sha256"].lower():
                raise ValueError(f"The {version} runtime digest list changed")
            runtime_paths(runtime, inventory, content)
            files[content.name] = digest(content)
        if files != {name: sha.lower() for name, sha in entry["program_sha256"].items()}:
            raise ValueError("The installed legacy program differs from its source candidate and installer")
        executable = runtime_executable(files, receipt)
        versions[version] = {"files": files, "executable": executable, "uninstaller": uninstaller, "installer": digest(binary)}
    return versions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--legacy-catalogue", type=Path)
    parser.add_argument("--signed-main-sha256", help="verified digest of the signed main executable")
    args = parser.parse_args()
    inventory = args.output / "buttonpoint-runtime-files.txt"
    content = args.output / "buttonpoint-runtime-sha256.txt"
    helper = args.output / "ButtonPointMaintenance.exe"
    files = runtime_paths(args.runtime, inventory, content)
    generated = {path.name: path for path in (args.receipt, inventory, content, helper)}
    reserved = {*generated, "buttonpoint-install.json", "unins000.exe", "unins000.dat", "unins000.msg"}
    if {name.casefold() for name in files} & {name.casefold() for name in reserved}:
        raise ValueError("The candidate already contains reserved installer files")
    files.update(generated)
    directories = {str(parent) for name in files for parent in Path(name).parents if str(parent) != "."}
    for name in (*files, *directories):
        if any(character in name for character in '{}";*?\r\n'):
            raise ValueError(f"Unsupported installer path: {name}")
    uninstall = [f'Type: files; Name: "{{app}}\\{name.replace("/", chr(92))}"' for name in sorted(files)]
    uninstall.append('Type: files; Name: "{app}\\buttonpoint-install.json"')
    for name in sorted(directories, key=lambda directory: (-len(Path(directory).parts), directory)):
        uninstall.append(f'Type: dirifempty; Name: "{{app}}\\{name}"')
    uninstall.append('Type: dirifempty; Name: "{app}"')
    (args.output / "buttonpoint-uninstall.iss").write_text("\n".join(uninstall) + "\n", encoding="utf-8-sig")
    with zipfile.ZipFile(args.output / "buttonpoint-program.zip", "x") as archive:
        for name, path in files.items():
            archive.write(path, name)
    manifest = {name: digest(path) for name, path in files.items()}
    receipt = json.loads(args.receipt.read_bytes())
    payload = {
        "manifest": manifest,
        "executable": runtime_executable(manifest, receipt, args.signed_main_sha256),
        "previous": previous_installations(args.legacy_catalogue, receipt["version"]),
    }
    (args.output / "buttonpoint-manifest.sha256").write_text(
        hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest() + "\n", encoding="ascii")
    (args.output / "buttonpoint-install-inputs.json").write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()

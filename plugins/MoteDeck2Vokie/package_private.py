"""Build an offline private plugin ZIP; never download, install, or update apps."""
from __future__ import annotations
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
FILES = ('vokie.plugin.json', 'worker/index.mjs', 'ui/index.html',
         'assets/icon.svg', 'assets/vokie-plugin-sdk.js', 'PRIVATE-INTEGRATION.md')

def write_new_or_identical(path: Path, content: bytes) -> None:
    try:
        with path.open('xb') as output:
            output.write(content)
    except FileExistsError:
        if path.is_symlink() or path.read_bytes() != content:
            raise ValueError(f'Refusing to replace existing artifact: {path.name}')

def package(output_dir: Path) -> tuple[Path, str]:
    repository = ROOT.parents[1]
    if (repository / ".buttonpoint-public-source").is_file():
        subprocess.run([sys.executable, str(repository / "tools/check_public_source.py")],
                       env=os.environ.copy(), check=True)
    manifest = json.loads((ROOT/'vokie.plugin.json').read_text(encoding='utf-8'))
    if manifest['name'] != 'ButtonPoint2Vokie':
        raise ValueError('Only the isolated private plugin may be packaged')
    version = manifest['version']
    if not version or any(ch not in '0123456789.' for ch in version):
        raise ValueError('Invalid plugin version')
    archive = io.BytesIO()
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as zf:
        for name in FILES:
            source = ROOT/name
            if source.is_symlink():
                raise ValueError(f'Symlink forbidden: {name}')
            item=zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
            item.compress_type=zipfile.ZIP_DEFLATED
            item.external_attr=0o100644 << 16
            zf.writestr(item,source.read_bytes())
    content=archive.getvalue()
    digest=hashlib.sha256(content).hexdigest()
    output_dir.mkdir(parents=True,exist_ok=True)
    target=output_dir/f'ButtonPoint2Vokie-{version}-private.zip'
    write_new_or_identical(target,content)
    write_new_or_identical(target.with_suffix('.zip.sha256'),f'{digest}  {target.name}\n'.encode())
    return target,digest

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    path,digest=package(args.output_dir)
    print(f'{digest}  {path}')

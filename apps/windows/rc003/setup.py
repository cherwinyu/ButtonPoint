"""Include the existing shared device catalog in standalone Python wheels."""

from pathlib import Path
import shutil
import subprocess
import sys
from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithSharedResources(build_py):
    def run(self):
        repository = Path(__file__).resolve().parents[3]
        if (repository / ".buttonpoint-public-source").is_file() and not self.editable_mode:
            subprocess.run([sys.executable, str(repository / "tools/check_public_source.py")], check=True)
        super().run()
        destination = Path(self.build_lib) / "motedeck" / "assets"
        for name in ("Resources", "device-profiles"):
            source = repository / name
            if source.is_dir():
                shutil.copytree(
                    source,
                    destination / name,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"),
                )


setup(
    cmdclass={"build_py": BuildWithSharedResources},
    options={"build": {"build_base": ".build/python-wheel"}},
)

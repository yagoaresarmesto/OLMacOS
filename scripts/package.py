"""Build the shareable ZIP exclusively from versioned runtime files."""

import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
FILES = ("README.md", "CHANGELOG.md", "Orbital.command", "main.py", "config.py",
         "config.example.toml", "requirements.txt", "patrones.npz")


def package():
    version = subprocess.check_output(
        [sys.executable, "main.py", "--version"], cwd=ROOT, text=True
    ).strip().split()[-1]
    name = f"OLMacOS-{version}"
    output = ROOT / "dist" / f"{name}.zip"
    output.parent.mkdir(exist_ok=True)
    modules = subprocess.check_output(
        ["git", "ls-files", "--", "orbital/*.py"], cwd=ROOT, text=True
    ).splitlines()
    if "orbital/vision/patterns.py" not in modules:
        raise RuntimeError("Run the packager from a complete Git checkout")
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for relative in (*FILES, *modules):
            archive.write(ROOT / relative, f"{name}/{relative}")
    print(output)


if __name__ == "__main__":
    package()

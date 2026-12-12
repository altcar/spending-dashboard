"""Copy the generated payload into the Worker source as a text module."""

from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent.parent
source = ROOT / "worker" / "payload.json"
target = ROOT / "worker" / "src" / "payload.txt"
shutil.copyfile(source, target)
print(f"Copied {source.name} -> {target} ({target.stat().st_size:,} bytes)")

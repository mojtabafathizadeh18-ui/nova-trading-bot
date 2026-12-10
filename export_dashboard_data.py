"""Create consistent read-only copies of both paper-trading SQLite databases."""
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOWNLOADS = Path.home() / "storage" / "shared" / "Download"
OUT = DOWNLOADS if DOWNLOADS.is_dir() else ROOT

DATABASES = {
    "nova_dashboard.sqlite3": Path(os.getenv("NOVA_DB_PATH", str(ROOT / "data" / "nova.sqlite3"))),
    "gold_dashboard.sqlite3": Path(os.getenv("GOLD_DB_PATH", str(ROOT / "data" / "gold_paper.sqlite3"))),
}

for filename, source in DATABASES.items():
    if not source.is_file():
        print(f"MISSING: {source}")
        continue
    destination = OUT / filename
    with sqlite3.connect(str(source), timeout=30) as src:
        with sqlite3.connect(str(destination)) as dst:
            src.backup(dst)
    print(f"EXPORTED: {destination}")

print("Upload the exported files to the shared Streamlit dashboard.")

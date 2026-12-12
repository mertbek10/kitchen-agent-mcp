"""Resets the kitchen data (pantry + shopping list) to the initial demo state.
Run before a demo:  python scripts/reset_data.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

import data_store  # noqa: E402

if __name__ == "__main__":
    data_store.reset_data()
    print(f"Kitchen data reset in {data_store.data_dir()}")

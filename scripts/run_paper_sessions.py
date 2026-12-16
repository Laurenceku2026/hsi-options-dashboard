"""CLI / systemd entry point: advance all live simulator sessions one bar."""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import paper_engine, store  # noqa: E402


def main() -> int:
    runs = paper_engine.tick_all(allowed=set(store.pro_owners()))
    print(json.dumps(runs, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

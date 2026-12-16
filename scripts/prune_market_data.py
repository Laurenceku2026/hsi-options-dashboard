"""Weekly retention job for the shared market dataset."""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import data_retention  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, default=data_retention.DEFAULT_YEARS)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--vacuum", action="store_true", help="rewrite the DB to shrink the file")
    ap.add_argument("--no-archive", action="store_true")
    args = ap.parse_args()
    if args.years < 1:
        print("years must be >= 1", file=sys.stderr)
        return 2
    if args.dry_run:
        out = data_retention.preview(args.years)
        print(json.dumps({"dry_run": True, **out}, ensure_ascii=False), flush=True)
        return 0
    out = data_retention.apply(
        args.years, vacuum=args.vacuum, archives=not args.no_archive
    )
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

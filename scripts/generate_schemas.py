"""Generate or check the checked-in JSON Schema files.

Usage:
    python scripts/generate_schemas.py
    python scripts/generate_schemas.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from factory.schemas import SCHEMA_MODELS, json_schema  # noqa: E402

SCHEMA_DIR = PROJECT_ROOT / "schemas"


def _serialize(kind: str) -> str:
    return json.dumps(json_schema(kind), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if files are stale.")
    args = parser.parse_args(argv)

    SCHEMA_DIR.mkdir(parents=True, exist_ok=True)
    stale: list[str] = []
    for kind in sorted(SCHEMA_MODELS):
        path = SCHEMA_DIR / f"{kind}.schema.json"
        expected = _serialize(kind)
        if args.check:
            try:
                actual = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                stale.append(f"missing: {path.name}")
                continue
            if actual != expected:
                stale.append(f"stale: {path.name}")
        else:
            path.write_text(expected, encoding="utf-8")
            print(f"wrote {path.relative_to(PROJECT_ROOT).as_posix()}")

    if args.check and stale:
        for item in stale:
            print(item, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

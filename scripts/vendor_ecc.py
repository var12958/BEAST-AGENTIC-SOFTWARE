"""Vendor the pinned, curated ECC snapshot into this repository.

Usage:
    python scripts/vendor_ecc.py
    python scripts/vendor_ecc.py --verify-only
    python scripts/vendor_ecc.py --replace   # keeps a timestamped backup
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from factory.ecc.snapshot import verify_snapshot  # noqa: E402
from factory.ecc.vendor import (  # noqa: E402
    ECC_REPOSITORY,
    PINNED_ECC_COMMIT,
    VendorResult,
    vendor_ecc,
)
from factory.errors import FactoryError  # noqa: E402


def _git(source: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(source), *arguments],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(arguments)} failed: {completed.stderr.strip()}"
        )
    return completed.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=PROJECT_ROOT.parent / "everything-claude-code",
        help="Path to the ECC checkout (read-only).",
    )
    parser.add_argument(
        "--destination",
        type=Path,
        default=PROJECT_ROOT / "vendor" / "everything-claude-code",
        help="Destination for the vendored snapshot.",
    )
    parser.add_argument(
        "--commit",
        default=PINNED_ECC_COMMIT,
        help="Expected ECC commit. Defaults to the pinned audit commit.",
    )
    parser.add_argument(
        "--allow-unpinned",
        action="store_true",
        help="Allow a commit other than the pinned audit commit.",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Move a conflicting destination to a timestamped backup before copying.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify the existing snapshot without copying.",
    )
    args = parser.parse_args(argv)

    if args.verify_only:
        snapshot = verify_snapshot(args.destination)
        print(
            json.dumps(
                {
                    "verified": True,
                    "root": str(args.destination),
                    "commit": snapshot.commit,
                    "files": len(snapshot.files),
                    "counts": dict(snapshot.counts),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    source = args.source.resolve()
    try:
        actual_commit = _git(source, "rev-parse", "HEAD")
        branch = _git(source, "rev-parse", "--abbrev-ref", "HEAD")
        try:
            repository = _git(source, "remote", "get-url", "origin")
        except RuntimeError:
            repository = ECC_REPOSITORY
    except RuntimeError as exc:
        print(f"error: could not inspect ECC git metadata: {exc}", file=sys.stderr)
        return 2

    if not args.allow_unpinned:
        if args.commit != PINNED_ECC_COMMIT:
            print(
                f"error: --commit {args.commit} is not the pinned commit "
                f"{PINNED_ECC_COMMIT}; pass --allow-unpinned to override.",
                file=sys.stderr,
            )
            return 2
        if actual_commit != PINNED_ECC_COMMIT:
            print(
                f"error: ECC checkout is at {actual_commit}, expected pinned "
                f"{PINNED_ECC_COMMIT}; pass --allow-unpinned to vendor it anyway.",
                file=sys.stderr,
            )
            return 2

    try:
        result: VendorResult = vendor_ecc(
            source=source,
            destination=args.destination,
            commit=actual_commit,
            branch=branch,
            repository=repository,
            replace=args.replace,
            require_pinned_commit=not args.allow_unpinned,
        )
    except FactoryError as exc:
        print(json.dumps(exc.to_dict(), indent=2, sort_keys=True), file=sys.stderr)
        return 1

    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

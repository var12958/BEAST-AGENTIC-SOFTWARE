"""Compatibility CLI wrapper with a friendly dependency check.

The installed application exposes BEAST through the single ``asf`` command.
This module remains for callers that imported the former BEAST entry point.
"""

from __future__ import annotations

import sys


def report_missing_dependency(error: ModuleNotFoundError) -> None:
    """Explain how to repair an install that is missing a package."""
    package = error.name or "a required package"
    if package.startswith("beast"):
        message = (
            "BEAST is not installed correctly: its own package could not be "
            "imported."
        )
    else:
        message = f"BEAST can't start because the Python package '{package}' is missing."
    print(
        f"{message}\n"
        "Install the unified application from its repository root:\n"
        '  python -m pip install -e ".[dev]"',
        file=sys.stderr,
    )


def main() -> None:
    """Run the compatibility BEAST CLI."""
    try:
        # Imported lazily so a missing dependency is caught and explained.
        from beast.cli import app
    except ModuleNotFoundError as error:
        report_missing_dependency(error)
        raise SystemExit(1) from None

    app()

"""BEAST — the integrated AI coding and execution engine.

The package is deliberately split into layers so the interactive agent can
grow without rewrites:

* :mod:`beast.ollama`  — Ollama model discovery and streaming chat
* :mod:`beast.core`    — conversation state and the agent orchestration seam
* :mod:`beast.workspace` — knowing which project the user is working in
* :mod:`beast.ui`      — the full-screen Textual interface
* :mod:`beast.cli`     — the compatibility BEAST command interface
"""

from __future__ import annotations

__version__ = "0.1.0"
__all__ = ["__version__"]

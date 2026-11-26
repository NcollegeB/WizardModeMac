# Upstream

WizardModeMac adapts portable gameplay rules from [Deimos v3.14.1](https://github.com/Deimos-Wizard101/Deimos-Wizard101/tree/99194d7d053b011f2db36bcc2d2bf6635acb7d7e). Deimos declares GPL-3.0-only. The accompanying LICENSE applies to this port. Upstream contributors retain credit for their original work.

Wizard101 is a KingsIsle game. Supply your own installation through the official Mac launcher.

## What the app runs and ships

The Deimos engine in this repository runs upstream code directly. `Tools/DeimosRuntime/prepare.sh` takes two things from the pinned upstream commit and neither is stored in this repository:

- the Python sources of Deimos (`src/`), wizwalker and wizsprinter, used unmodified. Every behavioural difference is applied at run time by `Engine/mac_adapter.py` and `Engine/engine.py` and listed in `Docs/Deimos-Engine.md`;
- the Windows CPython 3.13 runtime and third-party packages contained in the upstream `Deimos.exe` release (among them pymem, loguru, lark, regex, PyYAML, requests, thefuzz and rapidfuzz), each under its own licence.

An app built with `scripts/build-app.sh` contains both, together with this notice and the GPL-3.0 licence text.

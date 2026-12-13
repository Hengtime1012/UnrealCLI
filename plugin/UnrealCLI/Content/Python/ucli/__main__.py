"""``python -m ucli``: the command line (see ``ucli.cli``)."""

import sys

# The Claude Code hooks (the prompt hook, and the tool-call guard) stay out of the user's way,
# whatever happens: they exit 0 even when the package cannot load.
_HOOK = sys.argv[1:2] in (["hook"], ["guard"])

if sys.version_info < (3, 11):
    if _HOOK:
        sys.exit(0)
    sys.exit(f"ucli needs Python 3.11 or newer; this is Python {sys.version.split()[0]} ({sys.executable})")

try:
    from .cli import main
except Exception:  # noqa: BLE001
    # A prompt hook must stay out of the user's way even when the package cannot load.
    if _HOOK:
        sys.exit(0)
    raise

if __name__ == "__main__":
    sys.exit(main())

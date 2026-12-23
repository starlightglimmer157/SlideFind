"""``python -m slidefind.api serve``; the same as ``slidefind serve``."""

from .server import main

if __name__ == "__main__":
    raise SystemExit(main())

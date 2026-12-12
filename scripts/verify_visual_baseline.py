"""Require manually approved Linux Chromium images for a release candidate."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys

BASELINE = Path(__file__).resolve().parents[1] / "tests" / "browser" / "visual-baseline"


def main() -> int:
    try:
        approval = json.loads((BASELINE / "approved.json").read_text(encoding="utf-8"))
        if not re.fullmatch(r"[a-f0-9]{40}", approval["source_sha"]):
            raise ValueError("Invalid source_sha")
        if approval["renderer"] != "linux-chromium-css":
            raise ValueError("Expected linux-chromium-css")
        for size in ("wide", "compact"):
            for theme in ("light", "dark"):
                for screen in ("chat", "library", "devices", "settings"):
                    path = BASELINE / f"wisea-{size}-{theme}-{screen}.png"
                    if path.is_symlink() or path.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
                        raise ValueError(f"Invalid baseline image: {path.name}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"BLOCKED visual baseline: {exc}", file=sys.stderr)
        return 1
    print(f"Approved visual baseline: {approval['source_sha']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

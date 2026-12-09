#!/usr/bin/env python3
"""Print the repository's standard DST modicon texture build command.

Run from the mod's parent directory with a source PNG already placed in the mod.
The tex pack command performs conversion using the installed DST toolchain.
"""

import argparse
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mod_dir", type=Path, help="mod directory containing modicon.png")
    args = parser.parse_args()
    if not args.mod_dir.is_dir():
        parser.error("mod_dir must be an existing directory")
    print("Place an original 128x128 RGBA modicon.png in:", args.mod_dir.resolve())
    print("Then run from the repository root: python dst.py tex pack", args.mod_dir)
    print("Set icon_atlas = 'modicon.xml' and icon = 'modicon.tex' in modinfo.lua.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

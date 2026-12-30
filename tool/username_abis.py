#!/usr/bin/env python3
"""Check the public username ABIs against the local, pinned Solidity compiler."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ("UplinkBatchRegistrar", "UplinkCollectiblesMainnet")


def inspect_abi(name):
    output = subprocess.check_output(
        ["forge", "inspect", "--offline", f"src/{name}.sol:{name}", "abi", "--json"],
        cwd=ROOT,
    )
    abi = json.loads(output)
    if not isinstance(abi, list) or not abi:
        raise ValueError(f"No ABI for {name}")
    return (json.dumps(abi, indent=2) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="compare checked-in files (default)")
    mode.add_argument("--write", action="store_true", help="regenerate both files locally")
    args = parser.parse_args()
    checked = {ROOT / "abi" / f"{name}.json": inspect_abi(name) for name in CONTRACTS}
    if args.write:
        (ROOT / "abi").mkdir(exist_ok=True)
    ok = True
    for path, data in checked.items():
        if args.write:
            path.write_bytes(data)
        if not path.is_file() or path.read_bytes() != data:
            print(f"{path.name} is missing or stale. Run python3 tool/username_abis.py --write.", file=sys.stderr)
            ok = False
        else:
            print(f"{path.name} matches the compiled ABI")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

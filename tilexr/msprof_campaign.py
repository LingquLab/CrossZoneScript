"""Collect a new msprof dataset using the original EP64 placement and binary."""
import json
from pathlib import Path
import sys

from phase import main


if __name__ == "__main__":
    binding = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    if json.loads(binding.read_text(encoding="utf-8"))["mode"] != "campaign50":
        raise SystemExit("missing verified EP64 campaign endpoint binding")
    sys.argv[1:] = ["--args-file", str(binding)]
    try:
        main(msprof=True)
    except Exception as error:
        sys.exit(str(error)[:1400])

"""Collect a new msprof dataset using the original EP64 placement and binary."""
import json
from pathlib import Path
import sys

from phase import main


if __name__ == "__main__":
    request = json.loads(Path(sys.argv[sys.argv.index("--args-file")+1]).read_text(encoding="utf-8"))
    batch_size = request.get("batch_size", 50)
    if batch_size not in (20, 50):
        raise SystemExit("expected a supported msprof batch size")
    binding = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    if json.loads(binding.read_text(encoding="utf-8"))["mode"] != "campaign50":
        raise SystemExit("missing verified EP64 campaign endpoint binding")
    sys.argv[1:] = ["--args-file", str(binding)]
    try:
        main(msprof=True, pipeline=batch_size == 20)
    except Exception as error:
        sys.exit(str(error)[:1400])

"""Resume the existing campaign with its original endpoint binding and batch plan."""
import json
from pathlib import Path
import sys

from phase import main


if __name__ == "__main__":
    request = json.loads(Path(sys.argv[sys.argv.index("--args-file")+1]).read_text(encoding="utf-8"))
    binding = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    if json.loads(binding.read_text(encoding="utf-8"))["mode"] != "campaign50":
        raise ValueError("expected the original batch-of-fifty campaign")
    sys.argv[1:] = ["--args-file", str(binding)]
    try:
        main(retest_case=request.get("retest_case"))
    except Exception as error:
        sys.exit(str(error)[:1400])

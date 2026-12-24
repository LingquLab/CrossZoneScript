import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ablation_runner as ar


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ma_script = ar.find_ma_script()
    job_file = Path(args["job_file"])
    worker = args.get("worker", "worker-2")
    cmd = (
        "echo '=== /mnt/sfsturbo/tilexr top ==='; ls -la /mnt/sfsturbo/tilexr/ 2>/dev/null | head -n 40; "
        "echo '=== lock files under /mnt/sfsturbo/tilexr (maxdepth 3) ==='; "
        "find /mnt/sfsturbo/tilexr -maxdepth 3 \\( -iname '*lock*' -o -iname '*lease*' -o -iname '*mutex*' -o -iname '*claim*' -o -iname '*occupy*' \\) -ls 2>/dev/null | head -n 60; "
        "echo '=== /tmp locks ==='; "
        "ls -la /tmp/*lock* /tmp/*lease* /tmp/*npu* /tmp/*tilexr* /var/lock/* 2>/dev/null | head -n 40; "
        "echo '=== lslocks ==='; lslocks 2>/dev/null | grep -iE 'sfsturbo|tilexr|npu|lock|lease|train|bench' | head -n 30 || true"
    )
    rc, d = ar.ma_exec(ma_script, job_file, worker, cmd, timeout=60)
    w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
    out = (w0.get("stdout") or "") if isinstance(w0, dict) else str(w0)
    print(out[:8000])


if __name__ == "__main__":
    main()

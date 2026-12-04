#!/usr/bin/env python3
"""从 64 组 READ 失败记录提取 PC，在对应产物上定位指令。"""
import json
from pathlib import Path
import re
from pod_deploy_build import REMOTE, REVISION
from pod_read_fault import main as collect_fault
from pod_read_fault_pc import map_pc


def main():
    status = collect_fault()
    if status:
        return status
    root = Path.cwd() / "urma-bench" / REVISION
    report = json.loads((root / "read-rank1-fault-summary.json").read_text(encoding="utf-8"))
    for row in report["records"]:
        pc = re.search(r"pc start:\s*(0x[0-9a-f]+),\s*current:\s*(0x[0-9a-f]+)", row["fields"], re.I)
        if pc:
            start, current = (int(value, 16) for value in pc.groups())
            if current >= start:
                build = json.loads((root / "host0-build.stdout.json").read_text(encoding="utf-8"))
                assert build["revision"] == REVISION
                digest = build["builds"][0]["artifact_sha256"]["lib/tilexr/kernels/tilexr_urma_coalesce.o"]
                return map_pc(root, (REMOTE, digest, hex(current - start)))
    print(json.dumps({"stage": "tile64_fault_pc", "status": "PC_NOT_FOUND_IN_SELECTED_PLOG"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""在 CPU 上验证 CTP self 端点回归：旧实现应暴露缺陷，固定候选必须通过。"""

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


parser = argparse.ArgumentParser(description="只运行 self 端点的 CPU 集成回归，不访问 NPU。")
parser.add_argument("--source", type=Path, required=True, help="固定候选的源码根目录。")
parser.add_argument("--run-dir", type=Path, required=True, help="独立结果与临时 C++ 文件目录，必须不存在。")
args = parser.parse_args()
args.run_dir.mkdir(parents=True, exist_ok=False)
tempfile.tempdir = str(args.run_dir)
sys.dont_write_bytecode = True
test_path = args.source / "tests/ccu/test_tilexr_ccu_ra_custom_channel_loader.py"
spec = importlib.util.spec_from_file_location("self_transport_test", test_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
current = module.DIRECT_RUNTIME_SOURCE
previous = args.run_dir / "previous_direct_runtime.cpp"
with previous.open("wb") as stream:
    subprocess.run(["git", "-C", str(args.source), "show",
                    "5ff74887831c74753f172a65dbacfcb5f0acd33a:src/comm/ccu/host/tilexr_ccu_direct_runtime.cpp"],
                   stdout=stream, stderr=subprocess.PIPE, check=True, timeout=15)
rows = []
for label, source in (("previous", previous), ("candidate", current)):
    module.DIRECT_RUNTIME_SOURCE = source
    with (args.run_dir / (label + ".log")).open("w", encoding="utf-8") as log:
        result = unittest.TextTestRunner(stream=log, verbosity=2).run(unittest.TestSuite([
            module.TileXRCcuRaCustomChannelLoaderTest("test_peer_completion_queue_targets_the_mission_die")]))
    no_setup_error = result.testsRun == 1 and not result.errors and not result.skipped
    expected = (no_setup_error and len(result.failures) == 1 and "0 != 4" in result.failures[0][1]
                if label == "previous" else no_setup_error and result.wasSuccessful())
    rows.append({"implementation":label, "testsRun":result.testsRun,
                 "errors":len(result.errors), "failures":len(result.failures),
                 "skipped":len(result.skipped), "expectedOutcomeConfirmed":bool(expected)})
    if not expected:
        break
passed = len(rows) == 2 and all(row["expectedOutcomeConfirmed"] for row in rows)
report = {"operation":"CPU self transport regression", "deviceTestsRun":False,
          "passed":passed, "checks":rows}
(args.run_dir / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, ensure_ascii=False))
sys.exit(0 if passed else 1)

"""Confirm the historical host fixture's source-order fault and replay its isolated fix."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess

os.environ["TILEXR_VALIDATION_RUN_LABEL"] = "ht-intra-fixture-order"
import remote
from matrix import run_group, SHELL

RESULT = {"revision": "4d37ae67cf2f6baa06b3efbe65c71649a6f24203", "log_dir": str(remote.root)}
BASE = remote.root.parent / "ht-intra-57848da6-1795967131"
BUILD = BASE / "build"
EXE = BUILD / "src/moonep/combine_ht/tilexr_combine_ht_test"


def result_name(text):
    known = ("gateway source group/order", "backward gap/overlap", "backward coverage", "token ownership",
             "backward source/chunk identity", "forward source coverage", "missing forward contribution")
    return next((phrase for phrase in known if phrase in text), "other")


def run():
    snapshot = json.loads((BASE / "result.json").read_text())
    if snapshot.get("build") != "pass" or snapshot.get("revision") != RESULT["revision"]:
        raise ValueError("retained build provenance mismatch")
    before = RESULT["before"] = {}
    for path in BASE.glob("w64-fused-*"):
        before[path.name] = dict(Counter(result_name(log.read_text(errors="replace"))
                                         for log in path.glob("rank-*.log")))
    if sum(counts.get("gateway source group/order", 0) for counts in before.values()) != 14:
        return
    cache = (BUILD / "CMakeCache.txt").read_text()
    source = Path(re.search(r"^CMAKE_HOME_DIRECTORY:INTERNAL=(.+)$", cache, re.M)[1])
    fixture = source / "tests/moonep_combine_ht/integration.cpp"
    original = fixture.read_text()
    old = """                std::stable_sort(records.begin(), records.end(), [](const BackwardRecord &a, const BackwardRecord &b) {
                    return a[kSource] < b[kSource];
                });"""
    replacement = """                const auto *order = schedule.data() + uint64_t(server + g) * c.world * 2;
                std::vector<uint32_t> sourceOrdinal(c.world);
                for (uint32_t i = 0; i < c.world; ++i) {
                    sourceOrdinal[order[i]] = i;
                }
                std::stable_sort(records.begin(), records.end(), [&](const BackwardRecord &a, const BackwardRecord &b) {
                    return sourceOrdinal[a[kSource]] < sourceOrdinal[b[kSource]];
                });"""
    if original.count(old) != 1:
        raise ValueError("unexpected fixture source")
    fixture.write_text(original.replace(old, replacement, 1))
    try:
        built = remote.command("build_fixture_order",
            SHELL + ["cmake", "--build", str(BUILD), "--target", "tilexr_combine_ht_test", "-j4"], 110)
        if not built:
            RESULT["errors"] = remote.result.get("first_errors")
            return
        env = dict(os.environ, TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16",
                   TILEXR_UDMA_ROOTINFO_PATH=str(remote.write_eid_rootinfo()))
        rows = RESULT["after"] = {}
        for tokens, cores, qps in [(32, 8, 39), (256, 4, 48)]:
            label = f"t{tokens}"
            def args(rank):
                return [str(EXE), "--mode", "fused", "--world", "64", "--rank", str(rank), "--device", str(rank),
                        "--local-comm", "1", "--tokens", str(tokens), "--hidden", "128", "--topk", "4",
                        "--chunk", "32", "--splits", "4", "--reduce-begin", "8", "--intra-cores", str(cores),
                        "--reducers", "16", "--iterations", "4", "--domain", "0"]
            logs, row = run_group(label, args, range(8), dict(env, TILEXR_UDMA_SHARED_QP_COUNT=str(qps)), 60)
            rows[label] = row
            if logs:
                row["checked_rounds"] = sum(log.count("correctness=pass") for log in logs)
                row["last_stages"] = dict(Counter((re.findall(r"^HT_STAGE (\w+)", log, re.M) or ["none"])[-1]
                                                for log in logs))
    finally:
        fixture.write_text(original)


try:
    run()
except (OSError, ValueError, subprocess.SubprocessError) as error:
    RESULT["error_type"] = type(error).__name__
(remote.root / "result.json").write_text(json.dumps(RESULT, indent=2) + "\n")
print("TILEXR_RESULT " + json.dumps(RESULT, ensure_ascii=True, separators=(",", ":")))

"""Read the saved worker evidence for revision-pinned native MTE latency failures."""
import json
import re
import shlex
import sys
from pathlib import Path


def inspect_log(text):
    lines = text.splitlines()
    cases = list(dict.fromkeys(re.findall(r'\[\s*\d+/\d+\].*?tokens=\s*(\d+)', text)))
    frames = re.findall(r'File "([^"]+\.py)", line (\d+), in ([\w<>]+)', text)
    locations = list(dict.fromkeys(f"{Path(path).name}:{line}:{name}" for path, line, name in frames))
    evidence = []
    pattern = (r"^(?:[\w.]*Error|[\w.]*Exception):|errorStr:|HcclChannelAcquire\(.*failed|clock calibration failed|"
               r"header verification failed|device error type|fatal error:|The current working operator|No space left|"
               r"MegaMoE .*timeout|(?:end-to-end|per-token) output:|signal SIG(?:TERM|KILL|SEGV|ABRT)|out of memory")
    for line in lines:
        if re.search(r"password|credential|secret|Authorization:|://[^ ]+@", line, re.I):
            continue
        line = line.strip()
        if "Terminating process " in line and "via signal SIGTERM" in line:
            continue
        if re.search(pattern, line, re.I) and not line.startswith(("raise ", "if ", "return ")):
            message = re.sub(r'0x[0-9a-f]{8,}', '0x...', line[:380], flags=re.I)
            if message not in evidence:
                evidence.append(message)
    phase = re.search(r'^worker_phase=(\{.*?\})$', text, re.M)
    return dict(cases=cases, passed=bool(re.search(r'\bPASS\s*$', text, re.M)),
                phase=json.loads(phase[1]) if phase else None, frames=locations[-12:], messages=evidence[:10])


def tail_worker():
    folder = Path(sys.argv[2])
    path = folder / "worker.log"
    if not path.is_file():
        return {"worker_exists": False}
    with path.open("rb") as stream:
        head = stream.read(98304)
        if path.stat().st_size > len(head):
            stream.seek(max(len(head), path.stat().st_size - 262144))
            head += b"\n" + stream.read(262144)
    result = inspect_log(head.decode(errors="replace"))
    result["worker_bytes"] = path.stat().st_size
    result["bs64_sample_files"] = len(list(folder.glob("case*_bs64_shared1/rank*_msprof.csv")))
    return result


def main():
    import resume
    cfg = resume.cfg
    subjects = {
        "reduce-window-f0a8767-r14": ("f0a87672879909c0bad2d684fc59cc52d0a9cc20", "latency-window-mte100"),
        "routed-prefetch-2fa2c1b-r15": ("2fa2c1b38941cded26d589e70e9c99dbd0374fb7", "latency-prefetch-mte100"),
        "native-aiv0-a4046f5-r16": ("a4046f56ed0f655555843d243a0d0634b031f1e4", "latency-historical-native-mte"),
    }
    candidate, tag = subjects[cfg["run"]]
    assert cfg["container"] == "deepep_test" and len(set(cfg["nodes"])) == 8
    state = json.loads((resume.job / "state.json").read_text(encoding="utf-8"))
    assert state["candidate"] == cfg["candidate"] == candidate
    assert state["base"] == cfg["base"] == "d488218ad678a81497a6422849d03894a1886b1c"
    failures = state["failures"]["failed:" + tag]
    program = Path(__file__).read_text(encoding="utf-8")
    probe = shlex.join([cfg["python"], "-c", program, "--worker", resume.run_output + "/" + tag])
    resume.client = resume.connect()
    try:
        reports = resume.many(lambda i: resume.run_node(i, resume.docker(probe), 45))
    finally:
        resume.client.close()
    groups = {}
    rows = []
    for item in failures:
        node = item["node"]
        path = resume.job / f"{tag}-{node}.log"
        saved = inspect_log(path.read_text(encoding="utf-8", errors="replace")) if path.exists() else {}
        rc, answer = reports[node]
        worker = json.loads(answer.strip().splitlines()[-1]) if not rc else {"read_rc": rc}
        row = dict(node=node, rc=item["rc"], phase=saved.get("phase"))
        row.update({k:v for k,v in worker.items() if k not in ("messages","frames","phase")})
        rows.append(row)
        for field in ("messages","frames"):
            for value in dict.fromkeys([*worker.get(field, []),*saved.get(field, [])]):
                groups.setdefault(field, {}).setdefault(value, []).append(node)
    if cfg["run"] == "native-aiv0-a4046f5-r16":
        from native_receive_owners import retryable_clock_failure
        print(json.dumps(dict(run=cfg["run"], case=tag, tested_revision="03a7fc0635941c502278352ea5e519f19180b07b",
                              candidate=candidate, stage=state["stage"], workers=rows,
                              automatic_retry_eligible=retryable_clock_failure(resume.job, "historical-native-mte", failures),
                              messages=dict(list(groups.get("messages", {}).items())[:12]),
                              frames=dict(list(groups.get("frames", {}).items())[:12]))))
        return
    baseline = json.loads((resume.root / "reduce-window-f0a8767-r14" / "state.json").read_text(encoding="utf-8"))
    assert baseline["base"] == state["base"] and baseline["candidate"] == subjects["reduce-window-f0a8767-r14"][0]
    urma = baseline.get("timer", {}).get("upstream-v0", {}).get("64", {})
    print(json.dumps(dict(candidate=candidate, case=tag, stage=state["stage"], workers=rows,
                          bs64_us={k: v["64"] for k, v in state["latency_us"].items() if "64" in v},
                          r14_urma_bs64={k: urma[k] for k in ("rank", "span_us", "fleet") if k in urma},
                          messages=dict(list(groups.get("messages", {}).items())[:20]),
                          frames=dict(list(groups.get("frames", {}).items())[:24]))))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        print(json.dumps(tail_worker()))
    else:
        main()

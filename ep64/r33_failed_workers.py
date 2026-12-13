"""Recover stage and worker evidence for the R33 or R34/R35 comparison."""
import argparse
import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path


def summarize(text):
    patterns = {
        "storage_full": r"No space left on device|disk quota exceeded",
        "port_busy": r"EADDRINUSE|address already in use",
        "allocation_failure": r"out of memory|memory allocation fail|cannot allocate memory",
        "clock_alignment": r"clock calibration failed",
        "reference": r"AssertionError:.*(?:output|diff|expert counts)",
        "header_mismatch": r"\.hpp verification failed",
        "process_terminated": r"terminated with signal|killed by signal|received signal",
        "operator_timeout": r"MegaMoE[^\n]{0,120}timeout",
        "collective_timeout": r"(?:collective|socket|HCCL|store)[^\n]{0,100}timed out",
        "compile": r"fatal error:|static assertion failed|error: no matching|undefined reference",
        "missing_file": r"no such file or directory|cannot open shared object file|not found",
        "channel": r"HcclChannelAcquire|ChannelException|connection refused|connection reset|connect failed",
        "device": r"AICORE_ERROR|device error type|device-side assert|vector core exception",
        "permission": r"permission denied|operation not permitted",
    }
    signatures = [key for key,pattern in patterns.items() if re.search(pattern,text,re.I)]
    cases = re.findall(r"\[\s*\d+/\s*\d+\][^\n]*?tokens=\s*(32|64|128)\b",text)
    frames = re.findall(r'File "[^"]*[/\\]([\w.-]+\.py)", line (\d+), in ([\w<>]+)',text)
    phase = re.search(r"^worker_phase=(\{[^\n]*\})",text,re.M)
    fields = {}
    if phase:
        data = json.loads(phase[1])
        fields = {k:data[k] for k in ("phase","rc","seconds","log_exists") if k in data}
    codes = re.findall(r'(?:error\s*code|errcode|retCode|result code|error code is|Errno)\s*[=: ]*\s*(0x[0-9a-fA-F]+|\d{1,10})',text,re.I)
    # Keep short exception and compiler diagnostics. Drop lines carrying credentials or network addresses.
    messages = []
    for line in text.splitlines():
        line = re.sub(r"^\[rank\d+\]:\s*", "", line.strip()).strip()
        if not re.search(r"^(?:[\w.]+(?:Error|Exception)|AssertionError|OSError):|\b(?:fatal error|error):|\.hpp verification failed|No space left on device",line,re.I):
            continue
        if re.search(r"password|credential|secret|token_value|bearer\s|authorization|://|\b(?:\d{1,3}\.){3}\d{1,3}\b",line,re.I):
            continue
        line = re.sub(r"0x[0-9a-fA-F]{8,}", "<address>",line)
        if line[:200] not in messages:
            messages.append(line[:200])
    return dict(cases=list(dict.fromkeys(cases)),pass_markers=len(re.findall(r"\bPASS\s*$",text,re.M)),
                phase=fields,signals=signatures,codes=list(dict.fromkeys(codes))[:8],
                frames=list(dict.fromkeys(frames))[-3:],diagnostics=messages[:3])


def sample_log(path):
    if not path.is_file():
        return {"exists":False}
    with path.open("rb") as f:
        head = f.read(131072)
        end = path.stat().st_size
        if end > len(head):
            f.seek(max(len(head),end-131072))
            head += b"\n" + f.read(131072)
    return summarize(head.decode(errors="replace"))


def probe(root,tags):
    samples = {}
    for tag in tags:
        folder = root / tag
        report = sample_log(folder / "worker.log")
        report["sample_files"] = {bs:sum(1 for _ in folder.glob(f"case*_bs{bs}_shared1/rank*_msprof.csv")) for bs in (32,64,128)}
        samples[tag] = report
    return dict(cases=samples,tmp_free_mib=shutil.disk_usage(root if root.exists() else root.parent).free//2**20)


def collect(directory, trial="r33"):
    import native_domain_half as half
    from last_block_v0_sentinel import NATIVE
    from native_saved_tail import BASE,read
    from reduce_stage_pairs import read_node
    if trial == "r34-r35":
        import ready_tail_and_checkpoint as tail
        run, sha, control = tail.RUN, tail.PURE, tail.MIXED
        identities = dict(pure=sha,pure_parent=NATIVE,hybrid=control,hybrid_parent=tail.OLD_SHA)
        tags = ["latency-"+c for c in (tail.V0,tail.N,tail.P,tail.ALL,tail.M)]
    else:
        run, sha, control = half.RUN, half.SHA, NATIVE
        identities = dict(candidate=sha,parent=control)
        tags = ["latency-upstream-v0","latency-"+half.LABEL,"latency-native-mte-512","check-skew-domain-half"]
    task = "ep64-" + run
    location = directory.parents[2] / task / "1" / "execution"
    assert read(location/"execution.json")["status"] == "EXITED"
    manifest = location / (run+".json")
    plan = read(manifest)
    assert (plan["run"],plan["candidate"],plan["base"],plan["control_build"]["revision"]) == (run,sha,BASE,control)
    roots = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    saved = roots / run
    state = read(saved / "state.json")
    assert (state["candidate"],state["base"],state["stage"]) == (sha,BASE,"failed:comparison")
    assert set(state["failures"]) == {"failed:"+tag for tag in tags}
    result = dict(run=run,urma=BASE,failures={},nodes={},**identities)
    for tag in tags:
        result["failures"][tag] = {entry["node"]:dict(rc=entry["rc"],saved=sample_log(saved/f"{tag}-{entry['node']}.log"))
                                   for entry in state["failures"]["failed:"+tag]}
    sys.argv = [sys.argv[0],"--args-file",str(manifest)]
    import resume
    resume.client = None
    try:
        script = Path(__file__).read_text(encoding="utf-8")
        for node in range(8):
            command = shlex.join([plan["python"],"-c",script,"--root",resume.run_output,"--cases",*tags])
            try:
                result["nodes"][node], = read_node(resume,node,command)
            except (RuntimeError,OSError,EOFError) as error:
                result["nodes"][node] = {"read_error":type(error).__name__}
    finally:
        if resume.client is not None:
            resume.client.close()
    # Group identical worker reports before returning them to the bridge.
    for tag in tags:
        groups = {}
        for node,record in result["failures"][tag].items():
            worker = result["nodes"][node].get("cases",{}).get(tag)
            if worker is not None:
                record["worker"] = {key:value for key,value in worker.items() if record["saved"].get(key) != value}
            encoded = json.dumps(record,sort_keys=True)
            groups.setdefault(encoded,[]).append(node)
        result["failures"][tag] = [dict(nodes=nodes,**json.loads(encoded)) for encoded,nodes in groups.items()]
    result["nodes"] = {node:{k:v for k,v in r.items() if k!="cases"} for node,r in result["nodes"].items()}
    if trial == "r34-r35":
        retry = roots / (half.RUN+"-retry-143") / "state.json"
        if retry.is_file():
            current = read(retry)
            assert (current["candidate"],current["base"]) == (half.SHA,BASE)
            result["r33_retry"] = dict(stage=current["stage"], baseline=current["latency_us"].get(tail.V0),
                                       reference=current["correctness"].get(tail.V0))
        else:
            result["r33_retry"] = dict(state_available=False)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file",type=Path)
    parser.add_argument("--root",type=Path)
    parser.add_argument("--cases",nargs="+")
    args = parser.parse_args()
    if args.root is not None:
        result = probe(args.root,args.cases)
    else:
        trial = json.loads(args.args_file.read_text(encoding="utf-8-sig")).get("trial","r33")
        assert trial in ("r33","r34-r35")
        result = collect(args.args_file.parent,trial)
    print(json.dumps(result,separators=(",",":")))

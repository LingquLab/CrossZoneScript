"""Recover complete case data from a terminated native batch using the upstream validators."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from matrix import CLUSTER, DISTRIBUTED


class SavedLines:
    def __init__(self, lines):
        self.rows = lines

    def read_text(self, **kwargs):
        return "\n".join(self.rows)


def local_samples(bench, suite, case, manifests, ranks, lib, batch_dir=None, hosts=()):
    cid = case["case_id"]
    warm, rounds = manifests["warmup"], manifests["rounds"]
    result = []
    for rank in range(ranks):
        log = bench/"batch"/f"server-0-rank-{rank}.log"
        if suite in DISTRIBUTED:
            if batch_dir is None: return None
            log=batch_dir/f"rank-{rank}.log"
            meta=log.with_suffix(".host.json")
            if not meta.is_file(): return None
            binding=json.loads(meta.read_text())
            if binding.get("host")!=hosts[rank//8] or binding.get("device")!=manifests["devices"][rank%8]:
                return None
        if not log.is_file():
            return None
        lines=lib.split_batch_log(log,[cid])[cid]
        logfields=[dict(t.split("=",1) for t in line.split() if "=" in t) for line in lines]
        full={int(f["round"]) for f in logfields if f.get("row_check")=="full" and "round" in f}
        if not {0,warm+rounds-1}<=full:
            return None
        try:
            host=lib.latency_samples(SavedLines(lines),rank,manifests["mode"],case.get("wait",0),
                                     warm+rounds,True,world=64)
        except (KeyError,ValueError):
            return None
        for i in range(warm,warm+rounds):
            result.append(dict(server=rank//8,rank=rank,device=manifests["devices"][rank%8],
                               round=i-warm,iteration=i,kernel_us=None,kernel_start_us=None,**host[i]))
    return result


def recover(base, group, suite, ids):
    import sys
    sys.path.insert(0,str(base/"src/tests/moonep_combine_ht"))
    from perf_suite.common import benchmark as lib
    dest = group/"checkpoints"
    dest.mkdir(exist_ok=True)
    ranks=64 if suite in DISTRIBUTED else 8
    revision,digest=(base/"build.ok").read_text().split()
    for attempt in sorted(group.glob(suite+"-attempt-*")):
        remaining=[cid for cid in ids if not (dest/cid/"recovery.json").is_file()]
        if not remaining: break
        bench=attempt/"bench"
        outcome=attempt/"outcome.json"
        if not outcome.is_file(): continue
        status=json.loads(outcome.read_text())
        if not status.get("killed") and not (suite in DISTRIBUTED and status.get("exit_code") not in (None,0)):
            continue
        invocation=json.loads((attempt/"invocation.json").read_text())
        if invocation["revision"]!=revision or not (bench/"manifest.json").is_file(): continue
        manifest=json.loads((bench/"manifest.json").read_text())
        if not manifest.get("clock_align") or (manifest["warmup"],manifest["rounds"])!=(5,20): continue
        if manifest.get("routes_sha256")!=hashlib.sha256((base/"routes.u8").read_bytes()).hexdigest(): continue
        if suite in CLUSTER:
            from cluster_recovery import recover_cluster
            if manifest.get("commit") != revision or manifest.get("binary_sha256") != digest:
                continue
            selected = set(invocation["cases"]).intersection(remaining)
            if selected:
                recover_cluster(base,bench,dest,selected,manifest,revision,digest)
            continue
        groups={}
        hosts=()
        if suite in DISTRIBUTED:
            hosts=json.loads((base/"placement.json").read_text())["names"]
            for commands in bench.glob("batch-*/commands.json"):
                for cid in json.loads(commands.read_text()).get("case_ids",[]):
                    if cid in groups: raise ValueError(f"duplicate native group for {cid}")
                    groups[cid]=commands.parent
        rows=json.loads((bench/"cases.json").read_text())["cases"]
        for case in rows:
            cid=case["case_id"]
            if cid not in remaining or cid not in invocation["cases"]: continue
            samples=local_samples(bench,suite,case,manifest,ranks,lib,groups.get(cid),hosts)
            if samples is None: continue
            per_round,summary=lib.statistics_by_round(samples,range(ranks),20)
            with tempfile.TemporaryDirectory(dir=dest) as tmp:
                stage=Path(tmp)/cid
                stage.mkdir()
                lib.write_csv(stage/"raw_rounds.csv",lib.RAW_FIELDS,samples)
                lib.write_csv(stage/"rounds.csv",per_round[0].keys(),per_round)
                lib.write_json(stage/"summary.json",summary)
                lib.write_json(stage/"meta.json",{**manifest,**case,"source_attempt":str(attempt)})
                lib.write_json(stage/"recovery.json",{"case":cid,"revision":revision,"binary_sha256":digest,
                    "attempt":str(attempt),"source_manifest":str(bench/"manifest.json"),
                    "group_status":"interrupted" if status.get("killed") else "failed",
                    "clock_env":invocation.get("clock_env",{}),
                    "ranks":ranks,"warmup":5,"rounds":20,"clock_align":True})
                try: stage.rename(dest/cid)
                except FileExistsError: pass
    return {cid:dest/cid for cid in ids if (dest/cid/"recovery.json").is_file()}


def attach(folder, checkpoints):
    if not checkpoints: return
    folder.mkdir(exist_ok=True)
    if not (folder/"manifest.json").is_file():
        proof=json.loads((next(iter(checkpoints.values()))/"recovery.json").read_text())
        manifest=json.loads(Path(proof["source_manifest"]).read_text())
        manifest.update(recovery_only=True)
        (folder/"manifest.json").write_text(json.dumps(manifest))
    for cid,path in checkpoints.items():
        link=folder/cid
        if not link.exists(): os.symlink(path,link,target_is_directory=True)
    (folder/"recovered-cases.json").write_text(json.dumps({cid:str(p) for cid,p in checkpoints.items()}))

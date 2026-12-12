"""Prepare per-node resume inputs from the common, validated part of the old run."""
import json
from pathlib import Path
import re
import sys

root=Path(sys.argv[1])
node_index=int(sys.argv[2])
mode=sys.argv[3]
sys.path.insert(0, str(root/"src/tools/urma_coalesce_bench"))
import run as bench
from run_dispatch_nightly import build_matrix

phase,source_output,new_output=sys.argv[4:7]
cases={c.name:c for c in build_matrix(phase)}
batches=root/source_output/phase/"batches"
destination=root/new_output/phase

def collect():
    passed=set()
    rank0_results={}
    for batch in sorted(batches.glob("*")):
        names={s.split("\t")[0] for s in (batch/"cases.tsv").read_text().splitlines()}
        matches=names & cases.keys()
        for rank in range(node_index*8, node_index*8+8):
            path=batch/f"rank{rank}.log"
            if not path.is_file():
                matches.clear()
                break
            lines=path.read_text(errors="replace").splitlines()
            pattern=re.compile(r"^URMA_CASE_PASS key=(\S+) rank="+str(rank)+r" warmup=5 samples=5$")
            matches &= {m[1] for s in lines if (m:=pattern.fullmatch(s))}
            if rank==0:
                blocks={}
                block=None
                for line in lines:
                    if line.startswith("URMA_CASE_BEGIN "):
                        block=blocks.setdefault(line.split(" ",1)[1],[])
                    if block is not None:
                        block.append(line)
                for name in tuple(matches):
                    try:
                        rank0_results[name]=bench.read_result(None,64,cases[name],lines=blocks[name])
                    except (KeyError,ValueError,IndexError,TypeError):
                        matches.discard(name)
        passed |= matches
    return passed,rank0_results

def main():
    # A lost SSH channel can outlive the node launcher. Only recover a stopped run.
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            executable=(proc/"exe").resolve(strict=True)
            if executable == root/"build/urma_sgl/urma_bench":
                raise RuntimeError("An original benchmark worker is still active")
            if (proc/"cwd").resolve(strict=True)==root:
                args=(proc/"cmdline").read_bytes().split(b"\0")
                if any(arg.endswith(b"/run_dispatch_nightly.py") for arg in args):
                    raise RuntimeError("An original node launcher is still active")
        except OSError:
            continue
    passed,rank0_results=collect()
    if mode=="inspect":
        print(json.dumps(sorted(passed)))
        return
    if mode!="seed":
        raise ValueError("Unknown recovery action")
    accepted=set(json.load(sys.stdin))
    if not accepted<=passed:
        raise ValueError("Insufficient evidence for resume on this node")
    destination.mkdir(parents=True,exist_ok=False)
    for name in sorted(accepted):
        folder=destination/name
        folder.mkdir()
        if node_index==0:
            bench.write_json(folder/"result.json",rank0_results[name])
        bench.write_json(folder/f"node{node_index}.json",{"name":name,"node":node_index,"passed":True,
                         "evidence":"original batch rank logs","source_output":source_output+"/"+phase})
        if not bench.is_case_completed(destination,cases[name],node_index):
            raise RuntimeError("Entry did not meet the branch resume contract")
    print(len(accepted))

if __name__=="__main__":
    main()

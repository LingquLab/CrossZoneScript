"""Apply the rank-specific trained clock model to the reference T7 Perfetto export."""
import csv
from decimal import Decimal, ROUND_HALF_UP
import gzip
import json
import os
from pathlib import Path

def align(directory, case, world=64):
    starts={}
    with (directory/"decoded_events.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            rank,cycle=int(row["rank"]),int(row["cycle"])
            if rank not in starts or cycle<starts[rank]:
                starts[rank]=cycle
    if set(starts)!=set(range(world)):
        raise ValueError("Missing rank in decoded events")
    offsets={}
    rates={}
    bounds=[]
    for rank,cycle in starts.items():
        p=directory/f"rank-{rank}"/"capture.clock"/f"rank{rank}"/"clock_drift_latest.json"
        clock=json.loads(p.read_text(),parse_float=Decimal)
        model=next(m for m in clock["drift_models"] if m["rank"]==rank)
        if model["state"]!=2 or clock["reference_rank"]!=0 or clock["cycles_per_second"]!=1000000000:
            raise ValueError(f"Invalid clock model for rank {rank}")
        rate=Decimal(model["rate_correction"])
        corrected=Decimal(cycle)+model["offset_cycles"]+rate*(cycle-model["anchor_cycle"])
        offsets[rank]=int(corrected.to_integral_value(rounding=ROUND_HALF_UP))
        rates[rank]=float(1+rate)
        bounds.append(clock["precision_ns"])
    origin=min(offsets.values())
    output=directory/f"{case}.rank0-aligned.perfetto.json.gz"
    tmp=output.with_suffix(".part")
    source=directory/f"{case}.perfetto.json"
    count=0
    per_rank=set()
    ended=False
    with source.open() as src,gzip.open(tmp,"wt",encoding="utf-8",compresslevel=1) as dest:
        if src.readline().strip()!='{"displayTimeUnit":"ns","traceEvents":[':
            raise ValueError("Unrecognized T7 Perfetto trace header")
        dest.write('{"displayTimeUnit":"ns","traceEvents":[\n')
        for row in src:
            line=row.strip()
            if line==']}':
                ended=True
                break
            if not line: continue
            e=json.loads(line.removesuffix(","))
            rank=e["pid"]
            if e["ph"] not in ("i","X") or rank not in offsets:
                raise ValueError("Unexpected Perfetto event")
            e["ts"]=(offsets[rank]-origin)/1000+e["ts"]*rates[rank]
            if "dur" in e: e["dur"]*=rates[rank]
            if count: dest.write(",\n")
            dest.write(json.dumps(e,separators=(",",":"),allow_nan=False))
            count+=1
            per_rank.add(rank)
        if not ended or per_rank!=set(range(world)):
            raise ValueError("Incomplete T7 trace")
        dest.write('\n]}\n')
    os.replace(tmp,output)
    return {"reference_rank":0,"model":"rank-local affine drift to rank 0","trace":str(output),
            "events":count,"ranks":len(per_rank),"entry_spread_us":(max(offsets.values())-origin)/1000,
            "clock_precision_bound_ns":max(bounds),"reference_origin_cycle":origin}

if __name__=="__main__":
    import sys
    results=Path(sys.argv[1])/"results"
    report={}
    for case in ("T7-2-dedicated-final24","T7-2-reuse-all64"):
        directory=results/case
        report[case]=align(directory/"profile_typical",case)
        chosen=json.loads((directory/"selected_round.json").read_text())
        with (directory/"raw_rounds.csv").open(newline="") as stream:
            sample=[r for r in csv.DictReader(stream) if int(r["iteration"])==chosen["iteration"]]
        if {int(r["rank"]) for r in sample}!=set(range(64)) or len(sample)!=64:
            raise ValueError("Invalid selected rank set")
        critical=max(sample,key=lambda r:float(r["operator_us"]))
        if abs(float(critical["operator_us"])-chosen["slowest_rank_us"])>1e-6:
            raise ValueError("Selected duration does not match rank timing table")
        report[case]["critical_rank"]=int(critical["rank"])
        report[case]["selected_round_bandwidth_GB_s_per_rank"]={
            name:sum(int(row[name]) for row in sample)/64/(chosen["slowest_rank_us"]*1000)
            for name in ("planned_fm_gather_bytes","planned_clos_gather_bytes","planned_fm_return_bytes",
                         "planned_clos_return_bytes","final_io_bytes")}
        (directory/"profile_typical"/"clock_alignment_summary.json").write_text(json.dumps(report[case],indent=2))
    (results/"aligned-traces.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report,separators=(",",":")))

"""Retain clock evidence without changing calibration or admission settings."""
import hashlib,json,shutil
from pathlib import Path

tests=root/'harness/tests'
shutil.copytree(Path(p['harness']).parents[1],tests,ignore=shutil.ignore_patterns('__pycache__'))
entry=tests/'ubx/test_combine.py';text=entry.read_text()
needle='                     for i in range(args.iters)]\n        with torch.npu.stream(stream):'
replacement='                     for i in range(args.iters)]\n        budgets=[reference.ll_clock_model.error_budget(model,d) for d in deadlines]\n        (Path(args.output)/f"rank-{rank}"/"combine-clock-deadline-budgets.json").write_text(json.dumps(dict(max_total_ns=max(b["total_ns"] for b in budgets),budgets=budgets)))\n        with torch.npu.stream(stream):'
assert text.count(needle)==1
text=text.replace(needle,replacement);compile(text,str(entry),'exec');entry.write_text(text)
ref=tests/'elastic/test_ep_low_latency.py';text=ref.read_text();original_hash=hashlib.sha256(text.encode()).hexdigest()
needle='    rows = samples.cpu().tolist()\n    anchor = ll_clock_model.window_from_rows(rows, runtime.rank, window)'
replacement='''    rows = samples.cpu().tolist()
    diagnostic = dict(rank=runtime.rank,window=window,generation=generation,rows=rows)
    (Path(args.output)/f"rank-{runtime.rank}"/f"{operation}-clock-window-{window}.json").write_text(json.dumps(diagnostic))
    anchor = ll_clock_model.window_from_rows(rows, runtime.rank, window)'''
assert text.count(needle)==1
text=text.replace(needle,replacement)
needle='    validate_clock_models(models, world, "calibration", rank, replay_id)'
replacement='''    diagnostic = dict(rank=rank,models=models,samples=args.clock_align_samples,
                      warmup=args.clock_align_warmup_samples,windows=count,gap_secs=gap)
    (Path(args.output)/f"rank-{rank}"/f"{operation}-clock-models.json").write_text(json.dumps(diagnostic))
'''+needle
assert text.count(needle)==1
text=text.replace(needle,replacement);compile(text,str(ref),'exec');ref.write_text(text)
p.update(harness=str(entry),harness_variant='clock_v2_original_settings_with_evidence',clock_protocol=2,reference_source_sha256=original_hash,diagnostic_reference_sha256=hashlib.sha256(text.encode()).hexdigest())
(root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))

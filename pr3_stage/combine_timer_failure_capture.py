"""在原解码器拒绝timer时记录CPU lane原值，保持原异常及全部校验。"""
import inspect
import json
from pathlib import Path
import weakref


def install(module,output):
    original=module.summarize_combine_rows
    output=Path(output)
    def summarize(rows,rank=0):
        try:return original(rows,rank)
        except ValueError as error:
            invalid=[dict(lane=i,values=list(row)) for i,row in enumerate(rows)
                if row[0]!=module.TIMER_PROTOCOL_VERSION or not 0<row[1]<=row[2]]
            report=dict(status='FAIL',error=str(error),rank=rank,timer_protocol=module.TIMER_PROTOCOL_VERSION,
                invalid_lanes=invalid,total_lanes=len(rows),decoder_error_preserved=True)
            (output/f'combine-timer-invalid-rank{rank:04d}.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
            raise
    module.summarize_combine_rows=summarize


def install_trace_capture(module, output, witness=False):
    output = Path(output)

    original_allocate = module.allocate_timer
    original_decode = module.decode
    last_timer = None

    def allocate_timer(device):
        nonlocal last_timer
        timer = original_allocate(device)
        last_timer = weakref.ref(timer)
        return timer

    def decode(raw, rank=0):
        if witness and len(raw) == module.TOTAL_BUFFER_SIZE:
            examples = []
            present = 0
            differences = 0
            for lane in range(module.N_CORE_COUNT):
                end = int(raw[lane * module.COUNTERS_PER_CORE + 1])
                base = module.N_TIMING_COUNTER + lane * module.DYNAMIC_ITER_PER_CORE + len(module.DYNAMIC_NAMES)
                sampled, readback = int(raw[base]), int(raw[base + 1])
                present += sampled > 0
                if not 0 < end == sampled == readback:
                    differences += 1
                    if len(examples) < 4:
                        examples.append(dict(lane=lane, end=end, sampled=sampled, immediate_readback=readback))
            try:
                (output/f'combine-trace-witness-rank{rank:04d}.json').write_text(
                    json.dumps(dict(rank=rank, lane_count=module.N_CORE_COUNT, sampled_nonzero=present,
                                    mismatched_lanes=differences, examples=examples))+'\n',encoding='utf-8')
            except OSError as evidence_error:
                print(f'combine trace witness write failed: {type(evidence_error).__name__}', flush=True)
        try:
            return original_decode(raw, rank)
        except ValueError as error:
            if len(raw) != module.TOTAL_BUFFER_SIZE:
                raise
            lanes = []
            lane_ids = []
            indices = []
            fixed_slots = len(module.FIXED_NAMES) * 2
            for lane in range(module.N_CORE_COUNT):
                base = lane * module.COUNTERS_PER_CORE
                first, last = int(raw[base]), int(raw[base + 1])
                version_index = base + module.VERSION_OFFSET
                version = int(raw[version_index])
                if version == module.TIMER_PROTOCOL_VERSION and 0 < first <= last:
                    continue
                lane_ids.append(lane)
                if len(lanes) == 8:
                    continue
                addresses = list(range(base, base + fixed_slots)) + [version_index]
                count_base = module.N_TIMING_COUNTER + lane * module.DYNAMIC_ITER_PER_CORE
                lanes.append(dict(lane=lane, full_cpu_copy=[int(raw[i]) for i in addresses],
                                  dynamic_counts=[int(raw[count_base + i]) for i in range(len(module.DYNAMIC_NAMES))]))
                indices.extend(addresses)
            report = dict(rank=rank, error=str(error)[:350], decoder_error_preserved=True,
                          fixed_names=list(module.FIXED_NAMES), invalid_lane_ids=lane_ids, lanes=lanes)
            timer = last_timer() if last_timer is not None else None
            if timer is not None and indices:
                try:
                    import torch
                    offsets = torch.tensor(indices, dtype=torch.int64, device=timer.device)
                    values = timer.index_select(0, offsets).cpu().tolist()
                    width = fixed_slots + 1
                    for i, row in enumerate(lanes):
                        row['device_gather'] = values[i * width:(i + 1) * width]
                except Exception as gather_error:
                    report['device_gather_error'] = type(gather_error).__name__
            try:
                (output/f'combine-trace-invalid-rank{rank:04d}.json').write_text(
                    json.dumps(report, indent=2) + '\n', encoding='utf-8')
            except OSError as evidence_error:
                print(f'combine trace evidence write failed: {type(evidence_error).__name__}', flush=True)
            raise

    module.allocate_timer = allocate_timer
    module.decode = decode


def inject_worker(worker,trace_lanes=False,witness=False):
    assert not witness or trace_lanes
    source='import json\nfrom pathlib import Path\n\n'+inspect.getsource(install)
    marker="    assert deep_gemm._C._tilexr_combine_protocol_version==2"
    assert worker.count(marker)==1
    if trace_lanes:
        source += '\nimport weakref\n\n' + inspect.getsource(install_trace_capture)
    setup="\n    from deep_gemm.mega import timer as timer_module\n    capture={}\n    exec(compile("+repr(source)+",'combine-timer-capture','exec'),capture)\n    capture['install'](timer_module,args.output)"
    if trace_lanes:
        setup += "\n    capture['install_trace_capture'](timer_module,args.output," + repr(witness) + ")"
    result=worker.replace(marker,marker+setup);compile(result,'combine-diagnostic-worker','exec')
    return result

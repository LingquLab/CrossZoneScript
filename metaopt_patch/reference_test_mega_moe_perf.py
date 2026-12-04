#!/usr/bin/env python3
"""Standalone CANN MegaMoE eager performance test (no repository imports).

Dependencies: Python >=3.10, torch, PyYAML; NPU runs additionally need
compatible torch_npu and installed cann_ops_transformer.ops, plus CANN env.
No correctness/golden comparison is performed. No shared experts.

hosts.yaml: {ips: [127.0.0.1]}  # multi-node: list hosts in rank order
python test_mega_moe_perf.py -c hosts.yaml --node-rank 0 --tprs 1,32,512
python test_mega_moe_perf.py -c hosts.yaml --gen-inputs-only
python test_mega_moe_perf.py -c hosts.yaml --load-inputs
Run the same arguments on every node, changing --node-rank only.
Inputs include weights and may consume substantial CPU/disk memory.
Profiling queues one first call without an extra warmup pass, followed by
20 matmuls and 100 eager calls (small vector adds between calls).
The parser keeps the last 50 records per named kernel/task type.
Matmul scratch uses 512 MiB/rank, excluding backend workspace.
Use --device-busy N to change the padding; 0 disables it.
"""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import statistics
from datetime import timedelta, datetime

PROFILE_STEPS = 50
CAPTURE_STEPS = 100
NAME_COLUMNS = ("Kernel Name", "KernelName", "kernelName", "Op Name", "OP Type", "Op Type")

def kernel_pattern(operator):
    # OP_ADD names also appear as snake_case, aclnn-prefixed names and
    # suffixed kernel variants. Keep version boundaries (V2 must not match V20).
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z]|[0-9]|$)|[A-Z]?[a-z]+|[0-9]+", operator)
    body = r"[_ ]*".join(map(re.escape, words))
    # Families verified against ops-transformer OP_ADD declarations. Keep
    # AddRmsNorm and routing Grad operators out of these forward families.
    if operator in ('MoeDistributeDispatch', 'MoeDistributeCombine'):
        body += r'(?:[_ ]*(?:v[_ ]*[123]|setup|teardown))?'
    elif operator in ('MoeInitRouting', 'MoeReRouting', 'MoeFinalizeRouting'):
        body += r'(?:[_ ]*v[_ ]*[234])?'
    return re.compile(r"(?:^|[^a-z0-9]|aclnn)" + body + r"(?=$|[^a-z0-9])", re.I)


def describe(values):
    ordered = sorted(values)
    result = dict(sample_count=len(values), mean=statistics.mean(values),
                  minimum=min(values), maximum=max(values))
    for percentile in (50, 95, 99):
        position = (len(ordered) - 1) * percentile / 100
        low, high = math.floor(position), math.ceil(position)
        result[f"p{percentile}"] = ordered[low] + (ordered[high] - ordered[low]) * (position - low)
    return result


def read_kernel_samples(path, operator, pattern=None):
    """Return last 50 records *per kernel/task type*, not per mixed operator.

    Names are retained verbatim. Separate kernels are never treated as one
    invocation, nor are overlapping task times added into wall-clock latency.
    """
    # An API name containing V2 does not guarantee the exported kernel is V2.
    family = re.sub(r'V[123]$', '', operator) if operator.startswith(
        ('MoeDistributeDispatch', 'MoeDistributeCombine')) else operator
    matcher = re.compile(pattern, re.I) if pattern else kernel_pattern(family)
    groups = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = set(reader.fieldnames or ())
        if "Task Duration(us)" not in fields or not fields.intersection(NAME_COLUMNS):
            raise ValueError(f"missing kernel name/duration columns in {path}")
        for row in reader:
            if not any(matcher.search(row.get(key) or "") for key in NAME_COLUMNS):
                continue
            name = next((row[key] for key in NAME_COLUMNS if row.get(key)), operator)
            task_type = row.get("Task Type", "")
            try:
                duration = float(row["Task Duration(us)"])
                wait = float(row.get("Task Wait Time(us)") or 0)
                start = float(row.get("Task Start Time(us)") or len(groups.get((name, task_type), ())))
            except (ValueError, TypeError) as exc:
                raise ValueError(f"invalid duration/wait in {path}: {name}") from exc
            if not all(math.isfinite(v) and v >= 0 for v in (duration, wait, start)):
                raise ValueError(f"invalid duration/wait in {path}: {name}")
            groups.setdefault((name, task_type), []).append((start, duration, wait))
    # Exported CSV row order need not be chronological. Legacy files without
    # timestamps retain their original per-kernel row order.
    return {key: [(duration, wait) for _, duration, wait in
                  sorted(values, key=lambda value: value[0])[-PROFILE_STEPS:]]
            for key, values in groups.items()}


def kernel_details(groups):
    return [dict(kernel_name=name, task_type=kind,
                 duration_us=describe([v[0] for v in values]),
                 wait_us=describe([v[1] for v in values]))
            for (name, kind), values in groups.items()]


def profile_operator(operator, trace_dir, operator_name, device_busy=20):
    """Queue a first call, matmuls and 100 calls without an extra warmup pass.

    Keep only the last 50 named kernel records when parsing. This measures
    repeated eager calls with perturbed caches, not a per-call L2 flush.
    """
    import torch
    import torch.distributed as dist
    import torch_npu

    if not isinstance(device_busy, int) or device_busy < 0:
        raise ValueError("device_busy must be a nonnegative integer")
    trace_dir = Path(trace_dir)
    trace_dir.mkdir(parents=True, exist_ok=True)
    # Retain and reuse both buffers through the final sync: 512 MiB total.
    matrix = torch.randn((8192, 8192), dtype=torch.float32, device="npu") if device_busy else None
    product = torch.empty_like(matrix) if device_busy else None
    vector_a = torch.ones(4096, dtype=torch.float16, device="npu")
    vector_b = torch.ones_like(vector_a)
    vector_out = torch.empty_like(vector_a)
    tmp = torch.ones(128, dtype=torch.float32, device="npu")

    with torch_npu.profiler.profile(
        schedule=torch_npu.profiler.schedule(wait=0, warmup=0, active=1, repeat=1, skip_first=0),
        on_trace_ready=torch_npu.profiler.tensorboard_trace_handler(str(trace_dir)),
        profile_memory=True,
        with_stack=False, with_flops=False, with_modules=False,
        experimental_config=torch_npu.profiler._ExperimentalConfig(
            aic_metrics=torch_npu.profiler.AiCMetrics.PipeUtilization,
            profiler_level=torch_npu.profiler.ProfilerLevel.Level1,
            l2_cache=False,
            data_simplification=False,
        ),
    ):
        tmp.fill_(1)
        # Ordinary HCCL wait establishes a current-stream dependency. It may
        # block the host when HCCL blocking-wait mode is enabled. It precedes
        # all padding, so it cannot drain the subsequently queued matmuls.
        dist.all_reduce(tmp, op=dist.ReduceOp.SUM, async_op=True).wait()
        with torch.profiler.record_function(f"{operator_name}_first_call"):
            output = operator()
        for _ in range(device_busy):
            torch.mm(matrix, matrix, out=product)
        for index in range(CAPTURE_STEPS):
            with torch.profiler.record_function(f"{operator_name}_operator"):
                output = operator()
            if index < CAPTURE_STEPS - 1:
                torch.add(vector_a, vector_b, out=vector_out)
        # No step(), CPU tensor readback, barrier or device sync between the
        # matmuls and the last measured call. Exit exports the single capture.
        torch_npu.npu.synchronize()
    return output


def to_device(data, device):
    if data is None:
        return None
    if isinstance(data, (list, tuple)):
        return [d.to(device) if hasattr(d, 'to') else d for d in data]
    return data.to(device) if hasattr(data, 'to') else data


def prepare_operator_weights(case_input, device, weight_dtype):
    """Preserve the per-expert list ABI and quantized NZ layout of MegaMoe."""
    import torch
    import torch_npu

    def _sorted_keys(prefix):
        return sorted([k for k in case_input if k.startswith(prefix)],
                      key=lambda k: int(k.rsplit('expert', 1)[-1]))

    w1_per_rank = [case_input[k] for k in _sorted_keys('weight1_expert')]
    w2_per_rank = [case_input[k] for k in _sorted_keys('weight2_expert')]

    has_scales = any(k.startswith('weight_scales1_expert') for k in case_input)
    has_bias = any(k.startswith('bias1_expert') for k in case_input)

    if has_scales:
        ws1_per_rank = [case_input[k] for k in _sorted_keys('weight_scales1_expert')]
        ws2_per_rank = [case_input[k] for k in _sorted_keys('weight_scales2_expert')]
    else:
        ws1_per_rank = []; ws2_per_rank = []
    if has_bias:
        b1_per_rank = [case_input[k] for k in _sorted_keys('bias1_expert')]
        b2_per_rank = [case_input[k] for k in _sorted_keys('bias2_expert')]
    else:
        b1_per_rank = []; b2_per_rank = []

    # ── NZ / format conversion ──
    if weight_dtype == 'int4':
        torch_npu.npu.config.allow_internal_format = True
        w1_per_rank = [w.view(torch.int8).to("npu") for w in w1_per_rank]
        w2_per_rank = [w.view(torch.int8).to("npu") for w in w2_per_rank]
        w1_per_rank = [torch_npu.npu_format_cast(w, 29).view(torch.int32)
                       for w in w1_per_rank]
        w2_per_rank = [torch_npu.npu_format_cast(w, 29).view(torch.int32)
                       for w in w2_per_rank]
    elif weight_dtype == 'int8':
        w1_per_rank = to_device(w1_per_rank, device)
        w2_per_rank = to_device(w2_per_rank, device)
        torch_npu.npu.config.allow_internal_format = True
        w1_per_rank = [torch_npu.npu_format_cast(w, 29) for w in w1_per_rank]
        w2_per_rank = [torch_npu.npu_format_cast(w, 29) for w in w2_per_rank]
    else:
        w1_per_rank = to_device(w1_per_rank, device)
        w2_per_rank = to_device(w2_per_rank, device)

    ws1_per_rank = to_device(ws1_per_rank, device)
    ws2_per_rank = to_device(ws2_per_rank, device)
    b1_per_rank = to_device(b1_per_rank, device) if has_bias else []
    b2_per_rank = to_device(b2_per_rank, device) if has_bias else []

    return (w1_per_rank, w2_per_rank, ws1_per_rank, ws2_per_rank,
            b1_per_rank, b2_per_rank, has_scales, has_bias)


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('-c', '--config', type=Path, required=True)
    p.add_argument('--node-rank', type=int, default=0)
    p.add_argument('--ranks-per-server', type=int, default=16)
    p.add_argument('--master-port', type=int, default=29600)
    p.add_argument('--timeout', type=int, default=1800)
    p.add_argument('--tprs', default='1,32,512')
    p.add_argument('--hidden-dim', type=int, default=4096)
    p.add_argument('--intermediate-dim', type=int, default=2048)
    p.add_argument('--moe-expert-num', type=int, default=256)
    p.add_argument('--topk', type=int, default=6)
    p.add_argument('--weight-dtype', choices=['bf16', 'int8', 'int4'], default='bf16')
    p.add_argument('--comm-alg', default='')
    p.add_argument('--activation-clamp', type=float)
    p.add_argument('--use-x-active-mask', action='store_true')
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--device-busy', type=int, default=20,
                   help='8192x8192 FP32 matmuls queued after first call; 0 disables padding')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--gen-inputs-only', action='store_true')
    mode.add_argument('--load-inputs', action='store_true')
    p.add_argument('--save-inputs', action='store_true')
    p.add_argument('--out-dir', type=Path, default=Path('mega_moe_perf_out'))
    a = p.parse_args()
    if a.device_busy < 0:
        p.error('device-busy must be nonnegative')
    import yaml
    config = yaml.safe_load(a.config.read_text(encoding='utf-8'))
    a.ips = config.get('ips') if isinstance(config, dict) else None
    if (not isinstance(a.ips, list) or not a.ips or
            any(not isinstance(ip, str) or not ip.strip() for ip in a.ips) or
            len(set(a.ips)) != len(a.ips)):
        p.error('config must contain a nonempty, unique ips list')
    a.tprs_list = [int(x) for x in a.tprs.split(',')]
    if not 0 <= a.node_rank < len(a.ips):
        p.error('node-rank is outside ips')
    if min(a.ranks_per_server, a.hidden_dim, a.intermediate_dim,
           a.moe_expert_num, a.topk, a.timeout, *a.tprs_list) <= 0:
        p.error('dimensions, ranks, tokens and timeout must be positive')
    a.world_size = len(a.ips) * a.ranks_per_server
    if a.moe_expert_num % a.world_size or a.topk > a.moe_expert_num:
        p.error('experts must be divisible by world size; topk must not exceed experts')
    if a.hidden_dim % 32 or a.intermediate_dim % 32:
        p.error('hidden/intermediate dimensions must be multiples of 32')
    a.out_dir = a.out_dir.resolve()
    return a


def input_metadata(a, rank, tokens):
    return dict(version=1, routing='normal_scores_topk_v1', rank=rank,
                tokens=tokens, world_size=a.world_size, seed=a.seed,
                hidden=a.hidden_dim, intermediate=a.intermediate_dim,
                experts=a.moe_expert_num, topk=a.topk, weight_dtype=a.weight_dtype,
                active_mask=a.use_x_active_mask)


def build_inputs(a, rank, tokens):
    import torch
    g = torch.Generator().manual_seed(a.seed + rank)
    route_g = torch.Generator().manual_seed(23000 + a.seed + rank)
    scores = torch.randn(tokens, a.moe_expert_num, generator=route_g, dtype=torch.float32)
    selected, ids = scores.topk(a.topk, dim=-1, sorted=False)
    result = dict(x=(torch.randn(tokens, a.hidden_dim, generator=g) * .05).bfloat16(),
                  topk_ids=ids.int(), topk_weights=selected.softmax(-1),
                  x_active_mask=torch.ones(tokens, dtype=torch.bool) if a.use_x_active_mask else None)
    for expert in range(a.moe_expert_num // a.world_size):
        for layer, rows, cols in ((1, a.hidden_dim, 2*a.intermediate_dim),
                                  (2, a.intermediate_dim, a.hidden_dim)):
            if a.weight_dtype == 'bf16':
                w = (torch.randn(rows, cols, generator=g) * .02).bfloat16()
            else:
                raw = torch.randint(-8, 8, (rows, cols), generator=g, dtype=torch.int8)
                scale = torch.rand(cols, generator=g).clamp_min(1e-6) / 127
                bits = scale.view(torch.int32).to(torch.int64) & 0xFFFFE000
                sf = bits | (1 << 46)
                result[f'weight_scales{layer}_expert{expert}'] = sf
                if a.weight_dtype == 'int4':
                    bias = raw.float().sum(0) * bits.to(torch.int32).view(torch.float32) * 8
                    result[f'bias{layer}_expert{expert}'] = bias
                    nibble = (raw.to(torch.int32) & 15).reshape(rows, cols//8, 8)
                    w = torch.zeros(rows, cols//8, dtype=torch.int32)
                    for shift in range(8):
                        w |= nibble[..., shift] << (shift * 4)
                else:
                    w = raw
            result[f'weight{layer}_expert{expert}'] = w
    return result


def get_inputs(a, rank, tokens):
    import torch
    path = a.out_dir / 'inputs' / a.weight_dtype / f'tprs_{tokens}' / f'rank_{rank:03d}.pt'
    metadata = input_metadata(a, rank, tokens)
    if a.load_inputs:
        import inspect
        load_kwargs = {'map_location': 'cpu'}
        if 'weights_only' in inspect.signature(torch.load).parameters:
            load_kwargs['weights_only'] = True
        saved = torch.load(path, **load_kwargs)
        if saved['metadata'] != metadata:
            raise ValueError(f'Input settings mismatch: {path}; regenerate inputs')
        return saved['inputs']
    inputs = build_inputs(a, rank, tokens)
    if a.save_inputs or a.gen_inputs_only:
        path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(dict(metadata=metadata, inputs=inputs), path)
        print(f'[INPUT] {path}', flush=True)
    return inputs


def make_operator(a, rank, tokens, inputs, group):
    import torch
    from cann_ops_transformer.ops import get_symm_buffer_for_mega_moe, mega_moe
    device = torch.device('npu')
    x, ids, weights = [inputs[k].to(device) for k in ('x', 'topk_ids', 'topk_weights')]
    mask = inputs['x_active_mask']
    mask = mask.to(device) if mask is not None else None
    w1, w2, s1, s2, b1, b2, scales, bias = prepare_operator_weights(inputs, device, a.weight_dtype)
    quantized = a.weight_dtype != 'bf16'
    buffer = get_symm_buffer_for_mega_moe(
        group=group, num_experts=a.moe_expert_num, num_max_tokens_per_rank=tokens,
        num_topk=a.topk, hidden=a.hidden_dim, intermediate_hidden=a.intermediate_dim,
        max_recv_token_num=tokens*a.world_size*min(a.topk, a.moe_expert_num//a.world_size),
        dispatch_quant_mode=2 if quantized else 0,
        dispatch_quant_out_dtype=torch.int8 if quantized else None,
        combine_quant_mode=0, comm_alg=a.comm_alg, topk_weights_type=0)
    def run():
        return mega_moe(x, ids, weights, w1, w2, buffer,
                        l1_weights_sf=s1 if scales else None,
                        l2_weights_sf=s2 if scales else None,
                        l1_bias=b1 if bias else None, l2_bias=b2 if bias else None,
                        x_active_mask=mask, activation='swiglu',
                        activation_clamp=a.activation_clamp, activation_params={})
    return run, buffer


def parse_trace(directory):
    records = []
    for path in sorted(directory.rglob('op_summary*.csv')):
        groups = read_kernel_samples(path, 'MegaMoe')
        for details in kernel_details(groups):
            if details['duration_us']['sample_count'] != PROFILE_STEPS:
                raise ValueError(f'Incomplete kernel sample window in {path}: {details}')
            records.append(dict(trace=str(path), **details))
    if not records:
        raise ValueError(f'No named MegaMoe kernels under {directory}')
    return records


def worker(local_rank, a):
    import torch
    import torch_npu
    import torch.distributed as dist
    rank = a.node_rank*a.ranks_per_server + local_rank
    torch_npu.npu.set_device(local_rank)
    host = a.ips[0]
    if ':' in host and not host.startswith('['):
        host = f'[{host}]'
    dist.init_process_group('hccl', rank=rank, world_size=a.world_size,
                            init_method=f'tcp://{host}:{a.master_port}',
                            timeout=timedelta(seconds=a.timeout))
    try:
        # SymmBuffer queries get_hccl_comm_name(init_comm=False). HCCL creates
        # its communicator lazily, so initialize it before constructing buffers.
        # This setup collective is outside every profiling capture.
        comm_init = torch.zeros(1, dtype=torch.float32, device='npu')
        dist.all_reduce(comm_init)
        for index, tokens in enumerate(a.tprs_list):
            inputs = get_inputs(a, rank, tokens)
            operator, buffer = make_operator(a, rank, tokens, inputs, dist.group.WORLD)
            trace = a.out_dir / 'profile' / a.run_id / f'case_{index}_tprs_{tokens}' / f'rank_{rank:03d}'
            try:
                dist.barrier()
                profile_operator(operator, trace, 'MegaMoe', device_busy=a.device_busy)
                # Gather parsing failures too, so peers do not hang in a collective.
                try:
                    local = dict(rank=rank, kernels=parse_trace(trace))
                except Exception as exc:
                    local = dict(rank=rank, error=str(exc))
                gathered = [None]*a.world_size
                dist.all_gather_object(gathered, local)
                errors = [item for item in gathered if 'error' in item]
                if errors:
                    raise RuntimeError(f'Invalid profiling results: {errors}')
                if rank == 0:
                    export_results(a, index, tokens, gathered)
            finally:
                destroy = getattr(buffer, 'destroy', None)
                if callable(destroy):
                    destroy()
            del operator, buffer, inputs
            torch_npu.npu.empty_cache()
            dist.barrier()
    finally:
        dist.destroy_process_group()


def export_results(a, index, tokens, ranks):
    root = a.out_dir / 'results' / a.run_id
    root.mkdir(parents=True, exist_ok=True)
    stem = root / f'case_{index}_tprs_{tokens}'
    metadata = {key: str(value) if isinstance(value, Path) else value
                for key, value in vars(a).items()}
    stem.with_suffix('.json').write_text(json.dumps(dict(
        config=metadata, capture_steps=CAPTURE_STEPS, sample_window=PROFILE_STEPS,
        capture_scheme='queued_eager_matmul', warmup_calls=0, extra_first_calls=1,
        measurement='kernel_task_duration_not_end_to_end', ranks=ranks), indent=2), encoding='utf-8')
    with stem.with_suffix('.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['rank', 'kernel', 'task_type', 'samples', 'mean_us', 'min_us', 'max_us', 'p50_us', 'p95_us', 'p99_us', 'wait_mean_us'])
        for item in ranks:
            for kernel in item['kernels']:
                d = kernel['duration_us']
                writer.writerow([item['rank'], kernel['kernel_name'], kernel['task_type'],
                                 *[d[k] for k in ('sample_count', 'mean', 'minimum', 'maximum', 'p50', 'p95', 'p99')],
                                 kernel['wait_us']['mean']])
                print(f"[PERF] tprs={tokens} rank={item['rank']} {kernel['kernel_name']} "
                      f"{kernel['task_type']} mean={d['mean']:.3f} us p95={d['p95']:.3f} us", flush=True)
    print(f'[RESULT] {stem}.csv / .json', flush=True)


def main():
    a = parse_args()
    for key, subdir in [('TORCH_EXTENSIONS_DIR', 'torch_extensions'),
                        ('TMPDIR', 'tmp'), ('XDG_CACHE_HOME', 'cache')]:
        path = a.out_dir / subdir
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)
    if a.gen_inputs_only:
        os.environ['TORCH_DEVICE_BACKEND_AUTOLOAD'] = '0'
        for tokens in a.tprs_list:
            for local_rank in range(a.ranks_per_server):
                inputs = get_inputs(a, a.node_rank*a.ranks_per_server+local_rank, tokens)
                del inputs
        return
    import torch_npu
    import torch.multiprocessing as mp
    if torch_npu.npu.device_count() < a.ranks_per_server:
        raise RuntimeError('Not enough visible NPU devices')
    # Unique local capture path; remote ranks need not share a filesystem.
    a.run_id = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    mp.spawn(worker, args=(a,), nprocs=a.ranks_per_server, join=True)


if __name__ == '__main__':
    main()

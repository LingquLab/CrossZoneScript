"""从绿区已有的 bench.py/run-case.sh 生成 EP32 测试入口。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/cyj/combine32-compare')


def once(source, old, new):
    assert source.count(old) == 1, 'BENCH_PATCH_CONTEXT_' + old[:60]
    return source.replace(old, new)


CHECK = '''                if args.check_output and iteration == args.warmups + args.rounds - 1:
                    # 先等所有 rank 完成，再从本卡读取输出和活动 bank 的 packet 尾部。
                    dist.barrier()
                    expected = torch.zeros((tokens, hidden), dtype=torch.float32)
                    for slot in range(topk):
                        base = rank * 3 + torch.arange(tokens, dtype=torch.int32)[:, None] * 5 + slot * 7
                        source_rank = local_routes[:, slot, None] // local_experts
                        expected += ((base + source_rank * 13 + iteration * 11 + indices) % 31 - 15).float()
                    expected = (expected + shared_values.float()).to(torch.bfloat16)
                    actual = output.cpu()
                    mismatch = int((actual.view(torch.int16) != expected.view(torch.int16)).sum())
                    nan = int(actual.isnan().sum())
                    tail_mismatch = 0
                    if args.sentinel:
                        tail = banks[bank, :topk, :, 255::256].cpu().contiguous().view(torch.int16)
                        tail_mismatch = int((tail != 0x7fc0).sum())
                    record.update(mismatch=mismatch, nan=nan, tail_mismatch=tail_mismatch)
                    if mismatch or nan or tail_mismatch:
                        raise RuntimeError(f'OUTPUT_CHECK_FAILED rank={rank} mismatch={mismatch} nan={nan} tail={tail_mismatch}')
'''


def bench32(source):
    text = once(source, 'world, tokens, hidden, intermediate, experts, topk, shared = 16, 32, 5120, 2304, 384, 6, 1',
                'world, tokens, hidden, intermediate, experts, topk, shared = 32, args.tokens, 5120, 2304, 384, 6, 1')
    text = once(text, 'capture_trace = iteration == 0 or iteration == args.warmups + args.rounds - 1',
                'capture_trace = args.profile and (iteration == 0 or iteration == args.warmups + args.rounds - 1)')
    text = once(text, 'measured=measured, duration_us=duration,',
                'measured=measured, profiled=capture_trace, world_size=world, sentinel=args.sentinel, urma=args.urma, duration_us=duration,')
    text = once(text, "                    record['expected_urma_rows'] = expected_cross_host\n",
                "                    record['expected_urma_rows'] = expected_cross_host\n                    assert record['urma_rows'] == expected_cross_host, 'URMA_ROW_COUNT_MISMATCH'\n")
    text = once(text, "                if iteration == args.warmups + args.rounds - 1:\n                    trace_path",
                CHECK + "                if args.profile and iteration == args.warmups + args.rounds - 1:\n                    trace_path")
    text = once(text, "    parser.add_argument('--sentinel', action='store_true')",
                "    parser.add_argument('--tokens', type=int, choices=(32, 64, 128, 256, 512, 1024), required=True)\n    parser.add_argument('--profile', action='store_true')\n    parser.add_argument('--check-output', action='store_true')\n    parser.add_argument('--sentinel', action='store_true')")
    compile(text, 'bench.py', 'exec')
    return text


def launcher32(source):
    text = once(source, '    0|1) ;;', '    0|1|2|3) ;;')
    text = once(text, 'Node rank must be 0 or 1', 'Node rank must be in 0..3')
    text = once(text, 'snapshot="$result/pr3-package"; work="$result/pr3-work"', 'snapshot="$result/original"; work="$result/original-work"')
    text = once(text, 'exec 9>/tmp/megamoe-eight-npu.lock', 'exec 9>"$result/eight-npu.lock"')
    text = once(text, 'occupancy=$(npu-smi info -t proc-mem -i "$id")', 'occupancy=$(timeout 7s npu-smi info -t proc-mem -i "$id")')
    text = once(text, 'if [[ $case_name == *-urma ]]; then options+=(--urma); fi',
                'if [[ $case_name == *-urma ]]; then options+=(--urma); fi\nif [[ ${MEGAMOE_PROFILE:-0} == 1 ]]; then options+=(--profile); fi\nif [[ ${MEGAMOE_CHECK_OUTPUT:-0} == 1 ]]; then options+=(--check-output); fi')
    text = once(text, '--warmups 10 --rounds 30', '--warmups "${MEGAMOE_WARMUPS:-10}" --rounds "${MEGAMOE_ROUNDS:-30}" --tokens "${MEGAMOE_BS:?}"')
    result = subprocess.run(['bash', '-n'], input=text, text=True, capture_output=True)
    assert result.returncode == 0, 'LAUNCHER_SYNTAX_ERROR'
    return text


def phase_names(path):
    source = path.read_text().split('enum class PhaseEvent', 1)[1].split('};', 1)[0].split('{', 1)[1]
    names, code = {}, 0
    for item in re.sub(r'//[^\n]*', '', source).split(','):
        if not item.strip():
            continue
        name, separator, value = item.strip().partition('=')
        code = int(value.strip(), 0) if separator else code + 1
        names[str(code)] = name.strip()
    return names


def main():
    original = Path('/home/cyj/DeepGEMM-Ascend/scripts/profiling/combine_only')
    bench_source, launcher_source = (original / 'bench.py').read_text(), (original / 'run-case.sh').read_text()
    assert hashlib.sha256(bench_source.encode()).hexdigest()=='a030943e18e5922d56fe9d2db94acd8c62db4b2c2a7a4416582424f7c012baca'
    assert hashlib.sha256(launcher_source.encode()).hexdigest()=='95cd8c4a052f3f8809800f2b696f9d888d09020cb7f422bc51d5c739d98c5821'
    output = ROOT / 'recipe'
    for name, text in [('bench.py', bench32(bench_source)), ('run-case.sh', launcher32(launcher_source))]:
        (output / name).write_text(text)
    metadata = dict(world_size=32, local_ranks=8, batch_scope='tokens per rank', hidden=5120,
        intermediate=2304, experts=384, topk=6, shared=1, input='deterministic balanced routing',
        performance=dict(warmups=10, rounds=30, phase_trace=False, output_check=False),
        profiling=dict(warmups=2, rounds=1, phase_trace=True, output_check=True),
        sources={name: hashlib.sha256(text.encode()).hexdigest() for name, text in [('bench.py', bench_source), ('run-case.sh', launcher_source)]},
        generated={name: hashlib.sha256((output/name).read_bytes()).hexdigest() for name in ('bench.py', 'run-case.sh')})
    (output / 'benchmark-plan.json').write_text(json.dumps(metadata, indent=2))
    for variant in ('sentinel', 'original'):
        names = phase_names(ROOT / variant / 'deep_gemm/include/deep_gemm/ep64_dispatch/phase_trace.hpp')
        (output / ('phase-names-' + variant + '.json')).write_text(json.dumps(names, indent=2))
    print('BENCH32_READY')


if __name__ == '__main__':
    main()

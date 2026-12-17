"""Common, deterministic diagnostic patch for the three fixed Combine versions."""
import hashlib

PINS = dict(original='2e382568da63fe28f45f4397949465a0d20980e1',
            fused='d6e8024294c9ea7f702bd06a7931bb9e490e447d',
            tokenmajor='0d169414b9e080b3e9e487da66ee4caf33557dc7')
SOURCES = dict(original='original', fused='sentinel-castfuse1216', tokenmajor='sentinel-tokenmajor1216')
TARGETS = {key: 'pushonly1217-' + key for key in PINS}
MEGA = 'deep_gemm/include/deep_gemm/ep64_dispatch/mega_moe.hpp'
PHASE = 'deep_gemm/include/deep_gemm/ep64_dispatch/phase_trace.hpp'
BENCH_SHA = '2a70477bd114ca0c770695893f7513f5001eb0e7cf100d8aa23344fb7d889bcb'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def once(text, old, new):
    assert text.count(old) == 1, 'PATCH_CONTEXT_COUNT'
    return text.replace(old, new)


def patch_kernel(mega, phase):
    before = mega[mega.index('    const auto advance_combine_push ='):mega.index('    // All ones marks final routed combine completion')]
    marker = 'inline constexpr bool kRunCombine = DEEP_GEMM_TILEXR_OP_MODE != 1 && DEEP_GEMM_TILEXR_OP_MODE != 3;'
    mega = once(mega, marker, marker + '\ninline constexpr bool kCombinePushOnlyDiagnostic = true;\n'
        'static_assert(kRunCombine and not kRunDispatch and not kRunGmm, "push-only requires combine-only mode");')
    mega = once(mega, '        if constexpr (kRunCombine)\n            combine_reduce<',
                '        if constexpr (kRunCombine and not kCombinePushOnlyDiagnostic)\n            combine_reduce<')
    mega = once(mega, '    combine_reduce<kWorkspace, kLowLatency, kRMSNorm, kTrace>(buffer, output, num_tokens, rank_idx, 2 * core_idx + 1,',
                '    if constexpr (not kCombinePushOnlyDiagnostic)\n    combine_reduce<kWorkspace, kLowLatency, kRMSNorm, kTrace>(buffer, output, num_tokens, rank_idx, 2 * core_idx + 1,')
    # Local retirement remains measurable even though combine_reduce is skipped.
    start = mega.index('    const auto drain_deferred_dispatch =')
    marker = '    if constexpr (kLowLatency'
    position = mega.index(marker, mega.index('        return;\n    }', start) + len('        return;\n    }'))
    mega = mega[:position] + '''    if constexpr (kCombinePushOnlyDiagnostic) {
        const uint64_t push_drain_begin = trace.now();
        notify<PIPE_MTE3, PIPE_S>(kCommDone);
        wait<PIPE_MTE3, PIPE_S>(kCommDone);
        trace.end(PhaseEvent::PushOnlyDrain, push_drain_begin);
    }
''' + mega[position:]
    after = mega[mega.index('    const auto advance_combine_push ='):mega.index('    // All ones marks final routed combine completion')]
    assert before == after, 'PUSH_LOOP_CHANGED'
    end = phase.index('\n};', phase.index('enum class PhaseEvent'))
    phase = phase[:end] + '\n    PushOnlyDrain = 65,' + phase[end:]
    assert phase.count('PushOnlyDrain = 65') == 1
    return mega, phase


PAYLOAD_CHECK = '''                if args.check_output and iteration == args.warmups + args.rounds - 1:
                    dist.barrier()
                    received = routed_banks[bank].cpu().contiguous()
                    mismatch = nan = 0
                    cpu_indices = torch.arange(hidden, dtype=torch.int32, device='cpu')
                    cpu_tokens = torch.arange(tokens, dtype=torch.int32, device='cpu')[:, None]
                    for slot in range(topk):
                        sender = (local_routes[:, slot] // local_experts).cpu()[:, None]
                        expected = ((rank * 3 + cpu_tokens * 5 + slot * 7 + sender * 13
                                     + iteration * 11 + cpu_indices) % 31 - 15).to(torch.bfloat16)
                        actual = received[slot]
                        mismatch += int((actual.view(torch.int16) != expected.view(torch.int16)).sum())
                        nan += int(actual.isnan().sum())
                    untouched = bool(output.isnan().all().item())
                    local_bad = bool(mismatch or nan or not untouched)
                    global_bad = torch.tensor([int(local_bad)], dtype=torch.int64, device='cpu')
                    dist.all_reduce(global_bad)
                    record.update(mismatch=mismatch, nan=nan, payload_checked=True,
                                  payload_elements=topk * tokens * hidden, reduced_output_untouched=untouched)
                    if int(global_bad.item()):
                        raise RuntimeError(f'PUSH_PAYLOAD_CHECK_FAILED rank={rank} mismatch={mismatch} nan={nan} output_untouched={untouched}')
'''


def patch_benchmark(text):
    assert sha(text.encode()) == BENCH_SHA, 'BASE_BENCHMARK_IDENTITY'
    text = once(text, '                if not args.sentinel:\n                    banks[bank, :topk].fill_(float("nan"))',
                '                routed_banks[bank].fill_(float("nan"))')
    text = once(text, 'measured=measured, profiled=capture_trace,',
        'measured=measured, profiled=capture_trace, push_only=True, output_checked=False, '
        'payload_checked=False, tail_restore_checked=False,')
    begin = text.index('                if args.check_output and iteration == args.warmups + args.rounds - 1:')
    end = text.index('                if args.profile and iteration == args.warmups + args.rounds - 1:', begin)
    text = text[:begin] + PAYLOAD_CHECK + text[end:]
    compile(text, 'pushonly_bench.py', 'exec')
    correctness = once(text, 'if args.check_output and iteration == args.warmups + args.rounds - 1:',
                       'if args.check_output:')
    return text, correctness

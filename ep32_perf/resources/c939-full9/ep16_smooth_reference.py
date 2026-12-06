"""CPU reference for the EP16 Smooth Dispatch ST (outside the timed graph)."""


def make_smooth(mode, experts, hidden):
    import torch

    rows = 1 if mode == "shared" else experts
    expert = torch.arange(rows, dtype=torch.int32)[:, None]
    col = torch.arange(hidden, dtype=torch.int32)[None, :]
    value = 0.5 + ((expert * 5 + col * 3) % 17).to(torch.float32) / 16
    return torch.where((col + expert) % 7 == 0, -value, value).contiguous()


def quantize_reference(x, smooth):
    """Mirror PR74 operation order, including two separately rounded divisions."""
    import torch

    product = x.float() * smooth
    maximum = product.abs().amax(dim=1, keepdim=True)
    active = maximum > 0
    # Tensor.__rtruediv__ uses reciprocal()*scalar: that adds rounding.
    # PR74 uses one FP32 division for127/max, then another for1/alpha.
    alpha = torch.where(active, torch.div(torch.full_like(maximum, 127.0), maximum), torch.zeros_like(maximum))
    scale = torch.where(active, torch.div(torch.ones_like(alpha), alpha), torch.zeros_like(alpha))
    if not bool(torch.isfinite(product).all() and torch.isfinite(alpha).all()):
        raise ValueError("Smooth ST fixture exceeds finite PR74 quantization domain")
    quantized = torch.round(product * alpha).to(torch.int32).to(torch.float16).to(torch.int8)
    return quantized, scale


def verify_smooth_dispatch(recv, entries, args, world, m, payload):
    import torch

    if not isinstance(recv, tuple) or len(recv) != 2:
        raise AssertionError("Smooth Dispatch must return INT8 and row scales")
    values, scales = recv
    exact = bool(args.do_cpu_sync) and not args.without_buffer_group
    count = sum(map(len, entries))
    rows = count if exact else world * m * min(args.num_topk, args.num_experts // world)
    if values.dtype != torch.int8 or tuple(values.shape) != (rows, args.hidden):
        raise AssertionError("Smooth INT8 layout mismatch")
    if scales.dtype != torch.float32 or tuple(scales.shape) != (rows, 1):
        raise AssertionError("Smooth row scale layout mismatch")
    table = make_smooth(args.smooth, args.num_experts, args.hidden)
    offset = 0
    for local_expert, identities in enumerate(entries):
        n = len(identities)
        if n:
            sources, tokens = zip(*identities)
            x = payload(sources, tokens, args.hidden, torch.bfloat16)
            expert = args.trace_rank * (args.num_experts // world) + local_expert
            expected, expected_scales = quantize_reference(x, table[0:1] if args.smooth == "shared" else table[expert:expert + 1])
            # q preserves expert/source/token ordering: do not recover identity
            # from quantized hidden bytes or sort away a row-association defect.
            actual = values[offset:offset + n].cpu()
            actual_scales = scales[offset:offset + n].cpu().contiguous()
            q_ok = torch.equal(actual, expected)
            scale_ok = torch.equal(actual_scales.view(torch.int32), expected_scales.view(torch.int32))
            if not q_ok or not scale_ok:
                evidence = write_mismatch(actual, actual_scales, expected, expected_scales,
                                          x, table[0:1] if args.smooth == "shared" else table[expert:expert + 1],
                                          identities, args, expert, offset)
                kind = "INT8 content/order" if not q_ok else "dequant scale bits/order"
                raise AssertionError(f"Smooth {kind} mismatch for expert {expert}; evidence={evidence}")
        offset += n


def write_mismatch(actual, actual_scales, expected, expected_scales, x, smooth,
                   identities, args, expert, offset):
    """Persist bounded first-error details only; no IO on a passing timed path."""
    import hashlib
    import json
    from pathlib import Path
    import torch

    product = x.float() * smooth
    maximum = product.abs().amax(dim=1, keepdim=True)
    active = maximum > 0
    direct_alpha = torch.where(active, torch.div(torch.full_like(maximum, 127.0), maximum), torch.zeros_like(maximum))
    legacy_alpha = torch.where(active, 127.0 / maximum, torch.zeros_like(maximum))
    legacy_scale = torch.where(active, 1.0 / legacy_alpha, torch.zeros_like(legacy_alpha))
    legacy_q = torch.round(product * legacy_alpha).to(torch.int32).to(torch.float16).to(torch.int8)
    q_bad = actual != expected
    scale_bad = actual_scales.view(torch.int32) != expected_scales.view(torch.int32)
    rows = torch.nonzero(q_bad.any(dim=1) | scale_bad.any(dim=1)).flatten().tolist()
    bits = lambda tensor: f"0x{int(tensor.reshape(-1).view(torch.int32)[0].item()) & 0xffffffff:08x}"
    digest = lambda tensor: hashlib.sha256(tensor.contiguous().numpy().tobytes()).hexdigest()
    samples = []
    for row in rows[:4]:
        cols = torch.nonzero(q_bad[row]).flatten().tolist()[:8]
        if not cols:
            cols = list(range(min(8, actual.shape[1])))
        source, token = identities[row]
        samples.append(dict(row=offset + row, expected_source=source, expected_token=token,
                            expected_maximum=float(maximum[row, 0]),
                            actual_scale_bits=bits(actual_scales[row]),
                            expected_scale_bits=bits(expected_scales[row]),
                            legacy_scale_bits=bits(legacy_scale[row]),
                            expected_alpha_bits=bits(direct_alpha[row]), legacy_alpha_bits=bits(legacy_alpha[row]),
                            actual_q_sha256=digest(actual[row]), expected_q_sha256=digest(expected[row]),
                            columns=[dict(column=col, actual=int(actual[row, col]), expected=int(expected[row, col]),
                                          legacy=int(legacy_q[row, col]), expected_x=float(x[row, col]),
                                          expected_smooth=float(smooth[0, col])) for col in cols]))
    report = dict(schema="ep16-smooth-mismatch-v1", oracle="fp32-tensor-div-v2",
                  rank=args.trace_rank, expert=expert, mode=args.smooth,
                  q_mismatch_elements=int(q_bad.sum()), scale_mismatch_rows=int(scale_bad.sum()),
                  mismatching_rows=len(rows), samples=samples)
    path = Path(args.run_directory) / f"smooth_mismatch_rank_{args.trace_rank:03d}.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    return str(path)

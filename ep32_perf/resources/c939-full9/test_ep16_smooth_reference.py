"""Actual Torch CPU oracle against scalar FP32 math; no NPU initialization."""
from pathlib import Path
import importlib.util
import json
import struct
from types import SimpleNamespace

import pytest

torch = pytest.importorskip('torch')
SPEC = importlib.util.spec_from_file_location('smooth_cpu_reference', Path(__file__).with_name('ep16_smooth_reference.py'))
ref = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ref)


def fp32(value):
    return struct.unpack('f', struct.pack('f', value))[0]


def scalar_oracle(x, smooth):
    values, scales = [], []
    for row in x.tolist():
        products = [fp32(value * coeff) for value, coeff in zip(row, smooth[0].tolist())]
        maximum = max(map(abs, products))
        alpha = fp32(127.0 / maximum) if maximum > 0 else 0.0
        scales.append([fp32(1.0 / alpha) if maximum > 0 else 0.0])
        values.append([round(fp32(value * alpha)) for value in products])
    return torch.tensor(values, dtype=torch.int8), torch.tensor(scales, dtype=torch.float32)


def test_reference_single_division_bits_and_zero():
    x = torch.tensor([[12, 6, -6, 0], [14, 7, -7, 0], [15, 7.5, -7.5, 0], [0, 0, 0, 0]], dtype=torch.bfloat16)
    smooth = torch.ones((1, 4), dtype=torch.float32)
    q, scale = ref.quantize_reference(x, smooth)
    expected, expected_scale = scalar_oracle(x, smooth)
    assert torch.equal(q, expected)
    assert torch.equal(scale.view(torch.int32), expected_scale.view(torch.int32))
    assert int(scale[0].view(torch.int32).item()) == 0x3dc18306
    maximum = x.float().abs().amax(dim=1, keepdim=True)
    legacy_alpha = 127.0 / maximum
    legacy_scale = 1.0 / legacy_alpha
    assert int(legacy_scale[0].view(torch.int32).item()) == 0x3dc18305


@pytest.mark.parametrize('hidden', [65, 3584])
def test_reference_actual_tensor_math_matches_scalar_fp32(hidden):
    x = (((torch.arange(6 * hidden).reshape(6, hidden) * 13) % 53 - 26) / 4).to(torch.bfloat16)
    x[0].zero_()
    smooth = ref.make_smooth('expert', 384, hidden)[73:74]
    q, scale = ref.quantize_reference(x, smooth)
    expected, expected_scale = scalar_oracle(x, smooth)
    assert torch.equal(q, expected)
    assert torch.equal(scale.view(torch.int32), expected_scale.view(torch.int32))


def test_mismatch_saves_identity_bits_and_bounded_elements(tmp_path):
    x = torch.tensor([[12, 6, -6, 0], [14, 7, -7, 0]], dtype=torch.bfloat16)
    smooth = torch.ones((1, 4), dtype=torch.float32)
    expected, scales = ref.quantize_reference(x, smooth)
    actual, actual_scale = expected.clone(), scales.clone()
    actual[0, 1] += 1
    actual_scale[1].view(torch.int32)[0] += 1
    args = SimpleNamespace(trace_rank=3, smooth='shared', run_directory=str(tmp_path))
    path = ref.write_mismatch(actual, actual_scale, expected, scales, x, smooth, [(2, 7), (9, 11)], args, 72, 4)
    report = json.loads(Path(path).read_text())
    assert report['q_mismatch_elements'] == report['scale_mismatch_rows'] == 1
    assert report['mismatching_rows'] == 2
    first, second = report['samples']
    assert (first['row'], first['expected_source'], first['expected_token']) == (4, 2, 7)
    assert first['actual_scale_bits'] == first['expected_scale_bits'] == '0x3dc18306'
    assert first['legacy_scale_bits'] == '0x3dc18305'
    assert first['columns'][0] == dict(column=1, actual=65, expected=64, legacy=64, expected_x=6.0, expected_smooth=1.0)
    assert first['actual_q_sha256'] != first['expected_q_sha256']
    assert (second['row'], second['expected_source'], second['expected_token']) == (5, 9, 11)
    assert second['actual_q_sha256'] == second['expected_q_sha256']
    assert second['actual_scale_bits'] != second['expected_scale_bits']
    assert all(len(row['columns']) <= 8 for row in report['samples'])


def test_verify_strict_failure_writes_report_and_pass_does_not(tmp_path):
    args = SimpleNamespace(smooth='shared', trace_rank=0, run_directory=str(tmp_path),
                           do_cpu_sync=0, without_buffer_group=False, num_topk=1,
                           num_experts=1, hidden=4)
    payload = lambda sources, tokens, hidden, dtype: torch.tensor([[12, 6, -6, 0]], dtype=dtype)
    x = payload([0], [0], 4, torch.bfloat16)
    q, scale = ref.quantize_reference(x, ref.make_smooth('shared', 1, 4))
    recv = (q.repeat(2, 1), scale.repeat(2, 1))
    ref.verify_smooth_dispatch(recv, [[(0, 0)]], args, 1, 2, payload)
    assert not list(tmp_path.iterdir())
    recv[1][0].view(torch.int32)[0] += 1
    with pytest.raises(AssertionError, match='dequant scale bits/order mismatch.*evidence='):
        ref.verify_smooth_dispatch(recv, [[(0, 0)]], args, 1, 2, payload)
    report = json.loads((tmp_path / 'smooth_mismatch_rank_000.json').read_text())
    assert report['scale_mismatch_rows'] == 1 and report['q_mismatch_elements'] == 0
    assert report['samples'][0]['expected_source'] == report['samples'][0]['expected_token'] == 0

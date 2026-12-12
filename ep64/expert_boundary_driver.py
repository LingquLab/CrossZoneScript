"""Add a deterministic skew input to the private copy of the EP64 correctness driver."""
from pathlib import Path
import sys


ROUTES = '''
def boundary_route_ids(num_tokens, num_topk, num_experts, num_ranks, rank_idx, routing_seed):
    assert num_ranks == 64 and num_experts == 384 and num_topk == 6
    assert num_tokens in (32, 64, 128)
    quotas = (257, 256, 255, 1, 0)
    result = []
    for token in range(rank_idx * num_tokens, (rank_idx + 1) * num_tokens):
        ids = []
        for slot, quota in enumerate(quotas):
            owner = 0 if token < quota else 1 + (token - quota + slot) % 62
            ids.append(((owner + routing_seed) % 64) * 6 + slot)
        owner = (token + 17) % 63
        ids.append(((owner + routing_seed) % 64) * 6 + 5)
        result.append(ids)
    return result

'''
GENERATOR = """    if routing == 'skew':
        ids = boundary_route_ids(num_tokens, num_topk, num_experts, num_ranks, rank_idx, routing_seed)
        topk_idx = torch.tensor(ids, dtype=torch.int64, device='npu')
        scores = torch.randn((num_tokens, num_topk), dtype=torch.float32, device='npu', generator=generator)
        return topk_idx, torch.softmax(scores, dim=-1)
"""
VERIFY = """            local_counts = recv_counts.cpu().tolist()
            if buffer.group.rank() == seed_offset % 64:
                assert local_counts[:5] == [257, 256, 255, 1, 0], local_counts
            if buffer.group.rank() == (63 + seed_offset) % 64:
                assert local_counts == [0] * 6, local_counts
"""


def render(source):
    anchors = ("def make_topk(", "    if routing == 'balanced':",
               "            references[seed_offset] = output.view(torch.int16).clone(), recv_counts")
    if any(source.count(anchor) != 1 for anchor in anchors):
        raise ValueError("Unrecognized route generator or correctness reference")
    for anchor, addition in zip(anchors, (ROUTES, GENERATOR, VERIFY)):
        source = source.replace(anchor, addition + anchor)
    return source


if __name__ == "__main__":
    src, dst = map(Path, sys.argv[1:])
    dst.write_text(render(src.read_text(encoding="utf-8")), encoding="utf-8")

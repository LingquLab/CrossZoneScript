"""Add one post-kernel snapshot before the driver's normal correctness checks."""
from pathlib import Path
import sys


SNAPSHOT = '''
def snapshot_split(case, output):
    import hashlib
    buf = case.buffer
    bs = output.shape[0]
    rank = buf.group.rank()
    assert bs in (64, 128) and output.shape[1] == 5120 and buf.num_max_tokens_per_rank == bs
    assert buf.group.size() == 64 and case.rms_weight is None
    # Offsets from layout::Workspace(view, base.num_max_progress_blocks, base.combine_geometry).
    # Both orderings of [64,128] reserve the BS128 base for the whole run.
    meta_off, src_off, shared_off, x_off = {
        64: (151192576,180591616,306420736,85766656),
        128: (153501184,183096832,308925952,87536128),
    }[bs]
    raw = buf.buffer
    assert buf.x.data_ptr() - raw.data_ptr() == x_off
    assert buf.expert_recv_count.data_ptr() - raw.data_ptr() == 41216
    torch.npu.synchronize()
    dist.barrier(buf.group)
    def read(offset, elements, dtype):
        width = torch.empty((), dtype=dtype).element_size()
        return raw.narrow(0, offset, elements*width).view(dtype).cpu()
    epoch = int(read(128, 1, torch.int64).item())
    assert epoch > 0
    bank_off = 67257344 + (epoch % 2) * 3932160 * 2
    payload = read(bank_off, 6*bs*5120, torch.bfloat16).reshape(6,bs,5120)
    shared = read(shared_off, bs*5120, torch.bfloat16).reshape(bs,5120)
    replay = payload[0].float()
    for r in range(1,6):
        replay += payload[r].float()
    replay += shared.float()
    actual = output.cpu()
    replay = replay.to(actual.dtype)
    def fingerprint(row):
        data = row.view(torch.int16).numpy().tobytes()
        return tuple(hashlib.blake2b(data[i:i+512],digest_size=16).digest() for i in range(0,10240,512))
    # Balanced routes occupy the first bs rows of each 256-row pool block.
    # All six blocks fit in the 48-block ring for both views.
    outgoing = []
    for block in range(6):
        meta = read(meta_off + block*256*4, bs, torch.int32).tolist()
        rows = read(src_off + block*256*10240, bs*5120, torch.bfloat16).reshape(bs,5120)
        for route,row in zip(meta,rows):
            outgoing.append((route >> 24, route & 0xffffff, block, fingerprint(row)))
    packets = [None]*64
    dist.all_gather_object(packets, outgoing, group=buf.group)
    counters = {}
    seen = set()
    for sender, packet in enumerate(packets):
        for dst, slot, block, expected in packet:
            if dst != rank:
                continue
            assert 0 <= slot < 6*bs and slot not in seen
            seen.add(slot)
            key = ('tail' if block == 5 else 'prefix') + ('_in_host' if sender//8 == rank//8 else '_cross_host')
            count = counters.setdefault(key, [0]*21)
            count[0] += 1
            observed = fingerprint(payload.reshape(-1,5120)[slot])
            for i in range(20):
                count[i+1] += observed[i] != expected[i]
    assert len(seen) == 6*bs
    unequal = actual.ne(replay).reshape(bs,20,256).sum(dim=(0,2)).tolist()
    result = dict(rank=rank,bs=bs,epoch=epoch,transport=counters,replay_unequal=unequal)
    path = Path(os.environ['DG_SPLIT_SNAPSHOT_DIR']) / f'snapshot-bs{bs}-rank{rank}.json'
    path.write_text(json.dumps(result))
    dist.barrier(buf.group)
'''


def render(source):
    definition = "def check_correctness(case, num_runs, low_latency=None):"
    launch = "        output = case.run_fused(stats, low_latency=low_latency)\n"
    assert source.count(definition) == source.count(launch) == 1
    return source.replace(definition, SNAPSHOT + "\n" + definition).replace(
        launch, launch + "        if run_idx == 0:\n            snapshot_split(case, output)\n")


if __name__ == "__main__":
    original, destination = map(Path,sys.argv[1:])
    destination.write_text(render(original.read_text(encoding="utf-8")), encoding="utf-8")

#!/usr/bin/env python3
"""Offline r3 256P replay Part 1: v3 0B self-check, Table 1, Table 2, Table 4, and compact shards."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import ctypes
from ctypes import wintypes
import json
import math
from pathlib import Path
import re
import struct
import sys
import tarfile
import time
import warnings

warnings.simplefilter("ignore")

_V2_HDR = struct.Struct("<8sHHHHQQQqQ")
_V3_HDR = struct.Struct("<8sHHHHQQQqQQ")
_U8 = struct.Struct("<B")
_U16 = struct.Struct("<H")
_U32 = struct.Struct("<I")
_U64 = struct.Struct("<Q")
_QQ = struct.Struct("<QQ")
_CALL9 = struct.Struct("<7i2Q")
_CLOCK7 = struct.Struct("<iiQQqQQ")
_STATUS4 = struct.Struct("<4i")
_DRIFT_PACK = struct.Struct("<IIQddQQIIddQIi")
# Exact drift bytes: U32,U32,U64,D64,D64,U64,U64,U32,U32,D64,D64,U64,U32,I32 = 88 bytes
_SHARD_REC = struct.Struct("<HBBHhBIIHqqqI")
# cid(u16), lane(u8), flags(u8), rank(u16), peer(i16), step(u8), k_in_step(u32), seq(u32),
# sig_local(u16), begin_aligned_ns(i64), dur_ns(i64), gap_sig_ns(i64), rec_idx(u32) = 47 B

_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_U64_MAX = (1 << 64) - 1
_I64_MAX = (1 << 63) - 1
_I64_MIN = -(1 << 63)
_SECOND = 1_000_000_000

CONFIGS = [(kf, oe) for kf in (4, 8) for oe in (4, 5, 6, 8)]
NUM_BUCKETS = 64


class _PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _rss_mb() -> tuple[float, float]:
    if sys.platform != "win32":
        return 0.0, 0.0
    try:
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(pmc)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        proc = k32.GetCurrentProcess()
        fn = getattr(k32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(proc, ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize / (1024 * 1024), pmc.PeakWorkingSetSize / (1024 * 1024)
        return 0.0, 0.0
    except Exception:
        return 0.0, 0.0


def _redact_comm(name: str) -> str:
    return _IP_RE.sub("<ip>", name)


def _var_bytes(value: int) -> bytes:
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def _var_len(v: int) -> int:
    if v < 128:
        return 1
    if v < 16384:
        return 2
    if v < 2097152:
        return 3
    if v < 268435456:
        return 4
    if v < 34359738368:
        return 5
    if v < 4398046511104:
        return 6
    if v < 562949953421312:
        return 7
    if v < 72057594037927936:
        return 8
    if v < 9223372036854775808:
        return 9
    return 10


def _pct(vals: list[float | int], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = math.ceil(q * len(s)) - 1
    idx = max(0, min(len(s) - 1, idx))
    return float(s[idx])


def _stats(vals: list[float | int]) -> dict:
    if not vals:
        return {"n": 0}
    s = sorted(vals)
    n = len(s)
    return {
        "n": n,
        "min": round(float(s[0]), 2),
        "p50": round(float(s[math.ceil(0.50 * n) - 1]), 2),
        "p95": round(float(s[math.ceil(0.95 * n) - 1]), 2),
        "max": round(float(s[-1]), 2),
        "mean": round(sum(s) / n, 2),
    }


def _read_varint(data: bytes, cur: int) -> tuple[int, int]:
    b = data[cur]
    if b < 128:
        return b, cur + 1
    val = b & 127
    cur += 1
    shift = 7
    while True:
        b = data[cur]
        cur += 1
        val |= (b & 127) << shift
        if b < 128:
            return val, cur
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def parse_v2_raw(path: Path):
    """Parse a v2 compact probe file preserving exact signature and clock raw bytes."""
    data = path.read_bytes()
    if len(data) < _V2_HDR.size:
        raise ValueError(f"{path}: truncated header")
    magic, version, header_size, rank, size, every, gen, freq, off, err_ns = _V2_HDR.unpack_from(data, 0)
    if version != 2 or magic != b"TXHCPB2\x00" or header_size != 56:
        raise ValueError(f"{path}: bad v2 header magic={magic!r} ver={version} hs={header_size}")

    sigs = {}
    sig_meta = {}
    clocks = []
    clock_map = {}
    # Parallel arrays (compact memory)
    rec_sig = []
    rec_clk = []
    rec_seq = []
    rec_beg = []
    rec_end = []
    rec_age = []
    rec_flg = []

    cur = 56
    n = len(data)
    base = None
    cur_clk_idx = -1
    dropped = None
    sampled_out = None
    epoch = 0

    unpack_u32 = _U32.unpack_from
    unpack_u64 = _U64.unpack_from
    unpack_call9 = _CALL9.unpack_from

    while cur < n:
        kind = data[cur]
        cur += 1
        if kind == 1:
            ident, cur = _read_varint(data, cur)
            s_start = cur
            comm_len = unpack_u32(data, cur)[0]
            c_end = cur + 4 + comm_len
            comm = data[cur + 4:c_end].decode("latin-1")
            cur = c_end
            op_len = unpack_u32(data, cur)[0]
            o_end = cur + 4 + op_len
            op = data[cur + 4:o_end].decode("latin-1")
            cur = o_end
            call9 = unpack_call9(data, cur)
            cur += 60  # 44 (call9) + 16 (status4)
            sig_raw = data[s_start:cur]
            if ident in sigs:
                raise ValueError(f"{path}: duplicate sig {ident}")
            sigs[ident] = sig_raw
            peer = call9[2]
            comm_size = call9[1]
            if op in ("HcclSend", "HcclRecv"):
                lane = (comm, op, peer)
                lane_code = 2 if op == "HcclSend" else 3
                lane_peer = peer
            elif op == "HcclBatchSendRecv":
                lane = (comm, "batch", -1)
                lane_code = 1
                lane_peer = -1
            else:
                lane = (comm, "collective", -1)
                lane_code = 0
                lane_peer = -1
            sig_meta[ident] = (comm, op, comm_size, peer, lane, lane_code, lane_peer)
            continue
        if kind == 5:
            clk_raw = data[cur:cur + 136]
            if len(clk_raw) != 136:
                raise ValueError(f"{path}: truncated clock frame")
            c_rank, c_size, c_gen, c_freq, c_off, c_err, c_max_age = _CLOCK7.unpack_from(clk_raw, 0)
            drift_vals = _DRIFT_PACK.unpack_from(clk_raw, 48)
            cur += 136
            if (c_rank, c_size) != (rank, size):
                raise ValueError(f"{path}: clock identity mismatch")
            epoch += 1
            cinfo = (clk_raw, epoch, c_freq, c_max_age, c_gen, c_off, c_err, drift_vals[1])
            clocks.append(cinfo)
            cur_clk_idx = len(clocks) - 1
            clock_map[cur_clk_idx] = cinfo
            continue
        if kind == 2:
            base = unpack_u64(data, cur)[0]
            cur += 8
            continue
        if kind == 3:
            if base is None or cur_clk_idx < 0:
                raise ValueError(f"{path}: record before base/clock")
            # Inline 5 varints
            vals = []
            for _ in range(5):
                b = data[cur]
                if b < 128:
                    vals.append(b)
                    cur += 1
                else:
                    v = b & 127
                    cur += 1
                    sh = 7
                    while True:
                        b = data[cur]
                        cur += 1
                        v |= (b & 127) << sh
                        if b < 128:
                            break
                        sh += 7
                    vals.append(v)
            ident, seq, delta, dur, age = vals
            flags = data[cur]
            cur += 1
            beg = base + delta
            end = beg - dur if (flags & 16) else beg + dur
            rec_sig.append(ident)
            rec_clk.append(cur_clk_idx)
            rec_seq.append(seq)
            rec_beg.append(beg)
            rec_end.append(end)
            rec_age.append(age)
            rec_flg.append(flags)
            base = beg
            continue
        if kind == 4:
            dropped, sampled_out = _QQ.unpack_from(data, cur)
            cur += 16
            if cur != n:
                raise ValueError(f"{path}: trailing bytes after summary")
            break
        raise ValueError(f"{path}: unknown frame kind {kind}")

    if dropped is None:
        raise ValueError(f"{path}: missing summary")
    header = (rank, size, every, gen, freq, off, err_ns)
    return {
        "file_size": n,
        "header": header,
        "sigs": sigs,
        "sig_meta": sig_meta,
        "clocks": clocks,
        "rec_sig": rec_sig,
        "rec_clk": rec_clk,
        "rec_seq": rec_seq,
        "rec_beg": rec_beg,
        "rec_end": rec_end,
        "rec_age": rec_age,
        "rec_flg": rec_flg,
        "dropped": dropped,
        "sampled_out": sampled_out,
    }


def encode_v3_exact(parsed: dict, shift: int) -> tuple[bytes, dict]:
    """Byte-exact Python mirror of ea1e0912 src/diagnostics/preload/compact_writer.h."""
    rank, size, every, gen, freq, off, err_ns = parsed["header"]
    out = bytearray()
    out += _V3_HDR.pack(b"TXHCPB3\x00", 3, 64, rank, size, every, gen, freq, off, err_ns, shift)
    counts = Counter()
    fbytes = Counter()
    fbytes["hdr"] = 64

    ids = {}
    sequences = {}
    last_clock = None
    have_clock = False
    last_epoch = 0
    have_base = False
    sync_age = False
    anchor = 0
    age_begin = 0
    age_ns = 0
    last_q = 0
    half = (1 << shift) >> 1

    sigs = parsed["sigs"]
    sig_meta = parsed["sig_meta"]
    clocks = parsed["clocks"]
    rec_sig = parsed["rec_sig"]
    rec_clk = parsed["rec_clk"]
    rec_seq = parsed["rec_seq"]
    rec_beg = parsed["rec_beg"]
    rec_end = parsed["rec_end"]
    rec_age = parsed["rec_age"]
    rec_flg = parsed["rec_flg"]

    for i in range(len(rec_sig)):
        ident = rec_sig[i]
        sig_raw = sigs[ident]
        if sig_raw not in ids:
            nid = len(ids)
            lane = sig_meta[ident][4]
            if lane not in sequences:
                sequences[lane] = 0
            ids[sig_raw] = (nid, lane)
            p0 = len(out)
            out.append(0x81)
            out += _var_bytes(nid)
            out += sig_raw
            counts["0x81"] += 1
            fbytes["0x81"] += len(out) - p0
        nid, lane = ids[sig_raw]

        clk_raw, epoch, c_freq, c_max_age, *_ = clocks[rec_clk[i]]
        if (not have_clock) or (epoch != last_epoch):
            if (not have_clock) or (clk_raw != last_clock):
                p0 = len(out)
                out.append(0x85)
                out += clk_raw
                last_clock = clk_raw
                have_clock = True
                counts["0x85"] += 1
                fbytes["0x85"] += len(out) - p0
            sync_age = have_base
            last_epoch = epoch

        seq = rec_seq[i]
        beg = rec_beg[i]
        end = rec_end[i]
        age = rec_age[i]
        flags = rec_flg[i]

        normal_ok = False
        if not (flags or not seq or not beg or end <= beg):
            prev = sequences[lane]
            dur_raw = end - beg
            if (seq - prev <= _I64_MAX) if seq >= prev else (prev - seq <= (1 << 63)):
                seq_code = ((seq - prev) << 1) if seq >= prev else (((prev - seq) << 1) - 1)
                anc = anchor if have_base else beg
                diff = (beg - anc) if beg >= anc else (anc - beg)
                if not (dur_raw < half or dur_raw > _U64_MAX - half or diff > _U64_MAX - half):
                    dur = (dur_raw + half) >> shift
                    mag = (diff + half) >> shift
                    room = (_U64_MAX - anc) if beg >= anc else (anc - 1)
                    if mag <= _I64_MAX and mag <= (room >> shift):
                        rec = (anc + (mag << shift)) if beg >= anc else (anc - (mag << shift))
                        if dur <= ((_U64_MAX - rec) >> shift):
                            q = mag if beg >= anc else -mag
                            if not ((last_q > 0 and q < _I64_MIN + last_q) or (last_q < 0 and q > _I64_MAX + last_q)):
                                # UpdateAnchors
                                if not have_base:
                                    anchor = rec
                                    have_base = True
                                    out.append(0x82)
                                    out += _QQ.pack(rec, age)
                                    age_begin = rec
                                    age_ns = age
                                    sync_age = False
                                    counts["0x82"] += 1
                                    fbytes["0x82"] += 17
                                else:
                                    need_sync = False
                                    if sync_age or rec < age_begin or not c_freq:
                                        need_sync = True
                                    else:
                                        delta = rec - age_begin
                                        whole = delta // c_freq
                                        rest = delta % c_freq
                                        if whole > (_U64_MAX - age_ns) // _SECOND or rest > _U64_MAX // _SECOND:
                                            need_sync = True
                                        else:
                                            b_ns = age_ns + whole * _SECOND
                                            f_ns = (rest * _SECOND) // c_freq
                                            if f_ns > _U64_MAX - b_ns:
                                                need_sync = True
                                            else:
                                                derived = b_ns + f_ns
                                                if ((age > c_max_age) != (derived > c_max_age)) or abs(age - derived) > 50_000_000:
                                                    need_sync = True
                                    if need_sync:
                                        out.append(0x86)
                                        out += _QQ.pack(rec, age)
                                        age_begin = rec
                                        age_ns = age
                                        sync_age = False
                                        counts["0x86"] += 1
                                        fbytes["0x86"] += 17
                                p0 = len(out)
                                nxt = (seq_code == 2)
                                out.append((0x40 if nxt else 0) | (nid if nid < 63 else 63))
                                if nid >= 63:
                                    out += _var_bytes(nid)
                                if not nxt:
                                    out += _var_bytes(seq_code)
                                dq = q - last_q
                                zz = (dq << 1) if dq >= 0 else ((-dq << 1) - 1)
                                out += _var_bytes(zz)
                                out += _var_bytes(dur)
                                last_q = q
                                counts["normal"] += 1
                                fbytes["normal"] += len(out) - p0
                                normal_ok = True

        if not normal_ok:
            p0 = len(out)
            out.append(0x83)
            out += _var_bytes(nid)
            out += _var_bytes(seq)
            out += _QQ.pack(beg, end)
            out += _var_bytes(age)
            out.append(flags)
            counts["0x83"] += 1
            fbytes["0x83"] += len(out) - p0

        if seq:
            sequences[lane] = seq

    out.append(0x84)
    out += _QQ.pack(parsed["dropped"], parsed["sampled_out"])
    counts["0x84"] += 1
    fbytes["0x84"] += 17
    return bytes(out), {"counts": dict(counts), "bytes": dict(fbytes), "total": len(out)}


def fast_v3_count_segments(
    rec_sig_int, rec_lane_int, sig_raw_lens,
    rec_clk, clocks_info, rec_seq, rec_beg, rec_end, rec_age, rec_flg,
    rec_step, keep_indices, seg_steps: int, shift: int = 8,
) -> tuple[int, int, int]:
    """Fast byte-exact CompactWriter v3 byte counter returning (total_bytes, sig81_bytes, seg_count)."""
    half = (1 << shift) >> 1
    # Map step -> segment index
    total_bytes = 0
    sig81_bytes = 0
    seg_count = 0

    cur_seg = -1
    ids = {}
    seq_prev = {}
    have_clock = False
    last_clk_bytes = None
    last_epoch = 0
    have_base = False
    sync_age = False
    anchor = 0
    age_begin = 0
    age_ns = 0
    last_q = 0
    vlen = _var_len

    for i in keep_indices:
        st = rec_step[i]
        seg = st // seg_steps
        if seg != cur_seg:
            if cur_seg >= 0:
                total_bytes += 17  # 0x84 trailer
            cur_seg = seg
            seg_count += 1
            total_bytes += 64  # header
            ids = {}
            seq_prev = {}
            have_clock = False
            last_clk_bytes = None
            last_epoch = 0
            have_base = False
            sync_age = False
            anchor = 0
            age_begin = 0
            age_ns = 0
            last_q = 0

        sid = rec_sig_int[i]
        nid = ids.get(sid)
        if nid is None:
            nid = len(ids)
            ids[sid] = nid
            sb = 1 + vlen(nid) + sig_raw_lens[sid]
            sig81_bytes += sb
            total_bytes += sb
            lid = rec_lane_int[i]
            if lid not in seq_prev:
                seq_prev[lid] = 0
        lid = rec_lane_int[i]

        clk_raw, epoch, c_freq, c_max_age = clocks_info[rec_clk[i]]
        if (not have_clock) or (epoch != last_epoch):
            if (not have_clock) or (clk_raw != last_clk_bytes):
                total_bytes += 137  # 0x85 + 136B
                last_clk_bytes = clk_raw
                have_clock = True
            sync_age = have_base
            last_epoch = epoch

        seq = rec_seq[i]
        beg = rec_beg[i]
        end = rec_end[i]
        age = rec_age[i]
        flags = rec_flg[i]

        normal_ok = False
        if not (flags or not seq or not beg or end <= beg):
            prev = seq_prev[lid]
            dur_raw = end - beg
            if (seq - prev <= _I64_MAX) if seq >= prev else (prev - seq <= 9223372036854775808):
                seq_code = ((seq - prev) << 1) if seq >= prev else (((prev - seq) << 1) - 1)
                anc = anchor if have_base else beg
                diff = (beg - anc) if beg >= anc else (anc - beg)
                if not (dur_raw < half or dur_raw > _U64_MAX - half or diff > _U64_MAX - half):
                    dur = (dur_raw + half) >> shift
                    mag = (diff + half) >> shift
                    room = (_U64_MAX - anc) if beg >= anc else (anc - 1)
                    if mag <= _I64_MAX and mag <= (room >> shift):
                        rec = (anc + (mag << shift)) if beg >= anc else (anc - (mag << shift))
                        if dur <= ((_U64_MAX - rec) >> shift):
                            q = mag if beg >= anc else -mag
                            if not ((last_q > 0 and q < _I64_MIN + last_q) or (last_q < 0 and q > _I64_MAX + last_q)):
                                if not have_base:
                                    anchor = rec
                                    have_base = True
                                    total_bytes += 17  # 0x82
                                    age_begin = rec
                                    age_ns = age
                                    sync_age = False
                                else:
                                    need_sync = False
                                    if sync_age or rec < age_begin or not c_freq:
                                        need_sync = True
                                    else:
                                        delta = rec - age_begin
                                        whole = delta // c_freq
                                        rest = delta % c_freq
                                        if whole > (_U64_MAX - age_ns) // _SECOND or rest > _U64_MAX // _SECOND:
                                            need_sync = True
                                        else:
                                            b_ns = age_ns + whole * _SECOND
                                            f_ns = (rest * _SECOND) // c_freq
                                            if f_ns > _U64_MAX - b_ns:
                                                need_sync = True
                                            else:
                                                derived = b_ns + f_ns
                                                if ((age > c_max_age) != (derived > c_max_age)) or abs(age - derived) > 50_000_000:
                                                    need_sync = True
                                    if need_sync:
                                        total_bytes += 17  # 0x86
                                        age_begin = rec
                                        age_ns = age
                                        sync_age = False
                                rec_b = 1
                                if nid >= 63:
                                    rec_b += vlen(nid)
                                if seq_code != 2:
                                    rec_b += vlen(seq_code)
                                dq = q - last_q
                                zz = (dq << 1) if dq >= 0 else ((-dq << 1) - 1)
                                rec_b += vlen(zz) + vlen(dur)
                                total_bytes += rec_b
                                last_q = q
                                normal_ok = True

        if not normal_ok:
            total_bytes += 1 + vlen(nid) + vlen(seq) + 16 + vlen(age) + 1

        if seq:
            seq_prev[lid] = seq

    if cur_seg >= 0:
        total_bytes += 17  # final 0x84
    else:
        seg_count = 1
        total_bytes = 81
    return total_bytes, sig81_bytes, seg_count


def _tar_member_bytes(name_len: int, file_size: int) -> int:
    # POSIX ustar header = 512B; data padded to 512B blocks (if path <= 100 chars)
    hdr = 512 if name_len <= 100 else 1024
    return hdr + ((file_size + 511) // 512) * 512


def main() -> int:
    t0 = time.perf_counter()
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        data_dir = Path(args["green_data_dir"])
        work_dir = Path(args["work_dir"])
        txr_root = Path(args["green_tilexr_root"])
        work_dir.mkdir(parents=True, exist_ok=True)
        shard_dir = work_dir / "shards"
        shard_dir.mkdir(parents=True, exist_ok=True)

        # Step 2.0: rank0 byte-exact self-check BEFORE anything else
        r0_path = sorted((data_dir / "rank0").glob("hccl_probe.*.bin"))[0]
        r0_parsed = parse_v2_raw(r0_path)

        # Cross-check raw v2 parser against official hccl_probe_compact.py on rank0
        sys.path.insert(0, str(txr_root / "tools/straggler"))
        import hccl_probe_compact as hpc_mod
        off_r, off_s, off_recs, off_stat = hpc_mod.read_compact(r0_path)
        assert (off_r, off_s) == (r0_parsed["header"][0], r0_parsed["header"][1])
        assert len(off_recs) == len(r0_parsed["rec_sig"]), (len(off_recs), len(r0_parsed["rec_sig"]))
        assert off_stat["dropped"] == r0_parsed["dropped"]
        assert sum(r["begin_cycle"] for r in off_recs) == sum(r0_parsed["rec_beg"])
        assert sum(r["end_cycle"] for r in off_recs) == sum(r0_parsed["rec_end"])
        assert sum(r["sequence"] for r in off_recs) == sum(r0_parsed["rec_seq"])
        assert sum(r["age_ns"] for r in off_recs) == sum(r0_parsed["rec_age"])
        del off_recs

        _, s8_info = encode_v3_exact(r0_parsed, shift=8)
        _, s0_info = encode_v3_exact(r0_parsed, shift=0)
        if s8_info["total"] != 427027 or s0_info["total"] != 584694:
            sys.stdout.write(json.dumps({
                "aborted": "self_check_mismatch",
                "rank0_ops": len(r0_parsed["rec_sig"]),
                "shift8_got": s8_info["total"], "shift8_exp": 427027, "shift8_detail": s8_info,
                "shift0_got": s0_info["total"], "shift0_exp": 584694, "shift0_detail": s0_info,
            }, ensure_ascii=True) + "\n")
            return 0

        # Verify fast counter matches byte-exact encoder on rank0
        def _prep_fast(p):
            sig_id_map = {}
            sig_raw_lens = []
            lane_id_map = {}
            rec_sig_int = []
            rec_lane_int = []
            for ident in p["rec_sig"]:
                sr = p["sigs"][ident]
                sid = sig_id_map.get(sr)
                if sid is None:
                    sid = len(sig_id_map)
                    sig_id_map[sr] = sid
                    sig_raw_lens.append(len(sr))
                rec_sig_int.append(sid)
                ln = p["sig_meta"][ident][4]
                lid = lane_id_map.get(ln)
                if lid is None:
                    lid = len(lane_id_map)
                    lane_id_map[ln] = lid
                rec_lane_int.append(lid)
            clocks_info = [(c[0], c[1], c[2], c[3]) for c in p["clocks"]]
            # Detect steps
            freq = p["header"][4]
            thresh = 10 * freq
            rec_step = []
            step = 0
            max_b = 0
            for i, beg in enumerate(p["rec_beg"]):
                if i > 0 and beg > max_b and (beg - max_b) > thresh:
                    step += 1
                rec_step.append(step)
                if beg > max_b:
                    max_b = beg
            return rec_sig_int, rec_lane_int, sig_raw_lens, clocks_info, rec_step, step + 1

        r0_fsig, r0_flane, r0_slens, r0_cinfo, r0_steps, r0_nsteps = _prep_fast(r0_parsed)
        r0_all = list(range(len(r0_fsig)))
        f_s8, f_s8_sig, f_s8_seg = fast_v3_count_segments(
            r0_fsig, r0_flane, r0_slens, r0_parsed["rec_clk"], r0_cinfo,
            r0_parsed["rec_seq"], r0_parsed["rec_beg"], r0_parsed["rec_end"],
            r0_parsed["rec_age"], r0_parsed["rec_flg"], r0_steps, r0_all, 10, 8,
        )
        f_s0, _, _ = fast_v3_count_segments(
            r0_fsig, r0_flane, r0_slens, r0_parsed["rec_clk"], r0_cinfo,
            r0_parsed["rec_seq"], r0_parsed["rec_beg"], r0_parsed["rec_end"],
            r0_parsed["rec_age"], r0_parsed["rec_flg"], r0_steps, r0_all, 10, 0,
        )
        assert f_s8 == 427027 and f_s0 == 584694, (f_s8, f_s0)

        # Verify tar formula against real tarfile on rank0 (fake 1-file tar check)
        import io
        tb = io.BytesIO()
        with tarfile.open(fileobj=tb, mode="w") as tf:
            ti = tarfile.TarInfo("rank0/hccl_probe.global.seg0.bin")
            ti.size = 12345
            tf.addfile(ti, io.BytesIO(b"x" * 12345))
            ti2 = tarfile.TarInfo("rank0/clock.json")
            ti2.size = 2303
            tf.addfile(ti2, io.BytesIO(b"y" * 2303))
        tar_formula_check = len(tb.getvalue()) == (
            _tar_member_bytes(len("rank0/hccl_probe.global.seg0.bin"), 12345)
            + _tar_member_bytes(len("rank0/clock.json"), 2303) + 1024
        )
        # Actual Python tar trailer rounds to 10240-byte blocking factor; measure both raw and 10240-padded!
        tar_pad_diff = len(tb.getvalue()) - (
            _tar_member_bytes(len("rank0/hccl_probe.global.seg0.bin"), 12345)
            + _tar_member_bytes(len("rank0/clock.json"), 2303) + 1024
        )
        # Set epoch0 from rank0 first record before 256-rank loop
        r0_epoch0 = r0_parsed["rec_beg"][0]
        del r0_parsed, r0_fsig, r0_flane, r0_slens, r0_cinfo, r0_steps, r0_all

        # Open 64 shard files for Part 2
        shard_fhs = [open(shard_dir / f"b_{b:02d}.bin", "wb", buffering=65536) for b in range(NUM_BUCKETS)]

        comm_to_cid = {}
        comm_sizes = {}
        comm_ops = defaultdict(set)
        rank_clocks = {}
        # Aggregate Table 1
        total_v2_bytes = 0
        total_ops = 0
        total_dropped = 0
        total_sampled_out = 0
        steps_per_rank_cnt = Counter()
        rank_ops_per_step = []
        rank_sig_counts = []
        rank_sig_bytes = []
        rank_lanes_counts = []
        rank_clock_bytes = {}
        op_counts = Counter()
        flag_counts = Counter()
        drift_states = Counter()
        neg_dt_total = 0
        max_intra_gap_s = 0.0
        min_inter_gap_s = 1e18
        lane_ops_per_step_vals = []
        global_comm_lanes = set()
        total_rank_lanes = 0
        ops_from_lane_le4 = 0
        ops_from_lane_le8 = 0
        ops_from_lane_gt8 = 0
        role_rows = []
        # Step alignment window check
        step_min_aligned_s = {}
        step_max_aligned_s = {}

        # Aggregate Table 2
        t2_keys = [("v3_full", 1, 1)] + [(f"kf{kf}_oe{oe}", kf, oe) for kf, oe in CONFIGS]
        # Store per-config, per-S: total_bytes, sig81_bytes, kept_ops, per_rank_bytes_per_step
        t2_totals = {(k, S): [0, 0, 0, 0] for k, _, _ in t2_keys for S in (1, 5, 10)}
        t2_rank_bps = {(k, S): [] for k, _, _ in t2_keys for S in (1, 5, 10)}
        t2_s0_full_10 = 0
        # For Table 4: per-rank segment bytes per window for S=5 and S=10
        t4_rank_seg_bytes = {(k, S): [] for k, _, _ in t2_keys for S in (5, 10)}
        t4_rank_v2_bytes = []

        # Naive global (seq - 1) % op_every == 0 blind spots
        naive_zero_rank_lanes = {oe: 0 for oe in (4, 5, 6, 8)}
        naive_zero_seqmod_rank_lanes = {oe: 0 for oe in (4, 5, 6, 8)}
        naive_comm_lane_total_ranks = defaultdict(int)
        naive_comm_lane_zero_ranks = {oe: defaultdict(int) for oe in (4, 5, 6, 8)}
        naive_examples = {oe: [] for oe in (4, 5, 6, 8)}
        naive_calls_dist_zero = {oe: Counter() for oe in (4, 5, 6, 8)}

        # Reference global_min_ns from rank0 first aligned cycle
        global_min_ns = r0_epoch0
        for r in range(256):
            clk_j = json.loads((data_dir / f"rank{r}/clock.json").read_text(encoding="utf-8"))
            rank_clock_bytes[r] = (data_dir / f"rank{r}/clock.json").stat().st_size
            rank_clocks[r] = {
                "generation": clk_j["generation"],
                "frequency": clk_j["frequency"],
                "offset_cycles": clk_j["offset_cycles"],
                "error_ns": clk_j["error_ns"],
            }
        global_min_ns = r0_epoch0 + rank_clocks[0]["offset_cycles"]
        clk_frame_off_mismatch = 0

        # Map workers -> ranks from directory metadata
        worker_ranks = {}
        for w in range(32):
            bs = sorted(int(p.stem.split("rank")[1]) for p in (data_dir / f"worker{w}").glob("batch0-rank*.json"))
            worker_ranks[w] = bs

        rank_clock_gens = set()
        rank_clock_freqs = set()
        shard_pack = _SHARD_REC.pack

        # Check all 256 ranks sequentially
        for r in range(256):
            bfiles = sorted((data_dir / f"rank{r}").glob("hccl_probe.*.bin"))
            assert len(bfiles) == 1, (r, bfiles)
            p = parse_v2_raw(bfiles[0])
            hdr = p["header"]
            assert hdr[0] == r and hdr[1] == 256
            freq = hdr[4]
            rc = rank_clocks[r]
            off_cyc = rc["offset_cycles"]
            rank_clock_gens.add(rc["generation"])
            rank_clock_freqs.add(rc["frequency"])
            assert rc["frequency"] == freq

            # Record drift states and verify clock offset matches clock.json
            for c in p["clocks"]:
                drift_states[c[7]] += 1
                if c[5] != off_cyc:
                    clk_frame_off_mismatch += 1

            n_rec = len(p["rec_sig"])
            total_v2_bytes += p["file_size"]
            t4_rank_v2_bytes.append(p["file_size"])
            total_ops += n_rec
            total_dropped += p["dropped"]
            total_sampled_out += p["sampled_out"]

            # Pre-resolve sigs & lanes
            sig_id_map = {}
            sig_raw_lens = []
            lane_id_map = {}
            lane_info = []
            ident_to_fsig = {}
            ident_to_flane = {}
            ident_to_cid = {}
            ident_to_lcode = {}
            ident_to_lpeer = {}
            ident_to_op = {}
            for ident, sr in p["sigs"].items():
                sid = sig_id_map.get(sr)
                if sid is None:
                    sid = len(sig_id_map)
                    sig_id_map[sr] = sid
                    sig_raw_lens.append(len(sr))
                ident_to_fsig[ident] = sid
                comm, op, csz, peer, lane, lcode, lpeer = p["sig_meta"][ident]
                cid = comm_to_cid.get(comm)
                if cid is None:
                    cid = len(comm_to_cid)
                    comm_to_cid[comm] = cid
                    comm_sizes[cid] = csz
                comm_ops[cid].add(op)
                lid = lane_id_map.get(lane)
                if lid is None:
                    lid = len(lane_id_map)
                    lane_id_map[lane] = lid
                    lane_info.append((comm, op, csz, lpeer, lane))
                ident_to_flane[ident] = lid
                ident_to_cid[ident] = cid
                ident_to_lcode[ident] = lcode
                ident_to_lpeer[ident] = lpeer
                ident_to_op[ident] = op

            # Step boundary detection (gap > 10s vs max_begin_so_far)
            thresh = 10 * freq
            rec_beg = p["rec_beg"]
            rec_end = p["rec_end"]
            rec_sig = p["rec_sig"]
            rec_seq = p["rec_seq"]
            rec_flg = p["rec_flg"]
            rec_clk = p["rec_clk"]
            rec_age = p["rec_age"]

            rec_step = [0] * n_rec
            rec_fsig = [0] * n_rec
            rec_flane = [0] * n_rec
            rec_k = [0] * n_rec
            step = 0
            max_b = 0
            prev_b = 0
            # Track per-(step, lane) ordinal k, and per-(step, sig) prev_end for gap
            lane_k = {}
            sig_prev_end = {}
            # Also track lane calls across steps for Table 1 & naive gcd check
            lane_total_calls = [0] * len(lane_info)
            lane_step_sets = [set() for _ in range(len(lane_info))]
            lane_seq_sample = [[] for _ in range(len(lane_info))]
            lane_hit_oe = {oe: [0] * len(lane_info) for oe in (4, 5, 6, 8)}
            lane_hit_mod0 = {oe: [0] * len(lane_info) for oe in (4, 5, 6, 8)}
            keep_lists = {(kf, oe): [] for kf, oe in CONFIGS}
            all_idx = list(range(n_rec))

            for i in range(n_rec):
                beg = rec_beg[i]
                end = rec_end[i]
                if i > 0:
                    if beg < prev_b:
                        neg_dt_total += 1
                    if beg > max_b:
                        dt = beg - max_b
                        dt_s = dt / freq
                        if dt > thresh:
                            if dt_s < min_inter_gap_s:
                                min_inter_gap_s = dt_s
                            step += 1
                            lane_k = {}
                            sig_prev_end = {}
                        else:
                            if dt_s > max_intra_gap_s:
                                max_intra_gap_s = dt_s
                if beg > max_b:
                    max_b = beg
                prev_b = beg
                rec_step[i] = step

                ident = rec_sig[i]
                sid = ident_to_fsig[ident]
                lid = ident_to_flane[ident]
                rec_fsig[i] = sid
                rec_flane[i] = lid

                k = lane_k.get(lid, 0)
                lane_k[lid] = k + 1
                rec_k[i] = k

                lane_total_calls[lid] += 1
                lane_step_sets[lid].add(step)
                seq = rec_seq[i]
                if len(lane_seq_sample[lid]) < 12:
                    lane_seq_sample[lid].append(seq)
                for oe in (4, 5, 6, 8):
                    if seq and ((seq - 1) % oe == 0):
                        lane_hit_oe[oe][lid] += 1
                    if seq and (seq % oe == 0):
                        lane_hit_mod0[oe][lid] += 1

                for kf, oe in CONFIGS:
                    if k < kf or (k - kf) % oe == 0:
                        keep_lists[(kf, oe)].append(i)

                # Flags & op stats
                op_counts[ident_to_op[ident]] += 1
                flg = rec_flg[i]
                if flg:
                    if flg & 1:
                        flag_counts["ambiguous"] += 1
                    if flg & 2:
                        flag_counts["hccl_error"] += 1
                    if flg & 4:
                        flag_counts["marker_error"] += 1
                    if flg & 8:
                        flag_counts["invalid_marker"] += 1
                    if flg & 16:
                        flag_counts["end_lt_begin"] += 1

                # Shard record for Part 2
                cid = ident_to_cid[ident]
                lcode = ident_to_lcode[ident]
                lpeer = ident_to_lpeer[ident]
                beg_al = beg + off_cyc
                beg_rel_ns = ((beg_al - global_min_ns) * _SECOND) // freq if freq != _SECOND else (beg_al - global_min_ns)
                dur_ns = ((end - beg) * _SECOND) // freq if freq != _SECOND else (end - beg)
                pe = sig_prev_end.get(sid)
                gap_ns = -1 if pe is None else ((((beg - pe) * _SECOND) // freq if freq != _SECOND else (beg - pe)) if beg >= pe else 0)
                sig_prev_end[sid] = end
                shard_fhs[cid % NUM_BUCKETS].write(
                    shard_pack(cid, lcode, flg, r, lpeer, step, k, seq, sid, beg_rel_ns, dur_ns, gap_ns, i)
                )

            n_steps = step + 1
            steps_per_rank_cnt[n_steps] += 1
            rank_ops_per_step.append(n_rec / n_steps)
            n_sigs = len(sig_raw_lens)
            n_sig_b = sum(1 + _var_len(idx) + ln for idx, ln in enumerate(sig_raw_lens))
            rank_sig_counts.append(n_sigs)
            rank_sig_bytes.append(n_sig_b)
            rank_lanes_counts.append(len(lane_info))

            # Step wall-clock alignment check (first/last record of each step)
            cur_s = 0
            s_first = rec_beg[0] + off_cyc
            for i in range(1, n_rec):
                if rec_step[i] != cur_s:
                    v0 = (s_first - global_min_ns) / freq
                    step_min_aligned_s[cur_s] = min(step_min_aligned_s.get(cur_s, 1e18), v0)
                    step_max_aligned_s[cur_s] = max(step_max_aligned_s.get(cur_s, -1e18), v0)
                    cur_s = rec_step[i]
                    s_first = rec_beg[i] + off_cyc
            v0 = (s_first - global_min_ns) / freq
            step_min_aligned_s[cur_s] = min(step_min_aligned_s.get(cur_s, 1e18), v0)
            step_max_aligned_s[cur_s] = max(step_max_aligned_s.get(cur_s, -1e18), v0)

            # Lane freq & naive gcd blind-spot stats
            total_rank_lanes += len(lane_info)
            for lid, (comm, op, csz, lpeer, lane_key) in enumerate(lane_info):
                global_comm_lanes.add(lane_key)
                c_per_step = lane_total_calls[lid] / n_steps
                lane_ops_per_step_vals.append(c_per_step)
                if c_per_step <= 4.0:
                    ops_from_lane_le4 += lane_total_calls[lid]
                if c_per_step <= 8.0:
                    ops_from_lane_le8 += lane_total_calls[lid]
                else:
                    ops_from_lane_gt8 += lane_total_calls[lid]
                ckey = (_redact_comm(comm), op, csz, lpeer)
                naive_comm_lane_total_ranks[ckey] += 1
                for oe in (4, 5, 6, 8):
                    if lane_hit_oe[oe][lid] == 0:
                        naive_zero_rank_lanes[oe] += 1
                        naive_comm_lane_zero_ranks[oe][ckey] += 1
                        naive_calls_dist_zero[oe][round(c_per_step, 1)] += 1
                        if len(naive_examples[oe]) < 5 and r < 16:
                            naive_examples[oe].append({
                                "rank": r, "comm": _redact_comm(comm), "op": op, "size": csz,
                                "calls_per_step": round(c_per_step, 2),
                                "seq_head": lane_seq_sample[lid][:6],
                            })
                    if lane_hit_mod0[oe][lid] == 0:
                        naive_zero_seqmod_rank_lanes[oe] += 1

            # Role summary row (bucket ranks by exact pattern later)
            role_rows.append((r, round(n_rec / n_steps, 1), len(lane_info), n_sigs, len(set(c for c, *_ in lane_info))))

            # Table 2 encodings for this rank
            clocks_info = [(c[0], c[1], c[2], c[3]) for c in p["clocks"]]
            b_s0, _, _ = fast_v3_count_segments(
                rec_fsig, rec_flane, sig_raw_lens, rec_clk, clocks_info,
                rec_seq, rec_beg, rec_end, rec_age, rec_flg, rec_step, all_idx, 10, 0,
            )
            t2_s0_full_10 += b_s0

            for k_name, kf, oe in t2_keys:
                kidx = all_idx if k_name == "v3_full" else keep_lists[(kf, oe)]
                for S in (1, 5, 10):
                    tb, sb, sc = fast_v3_count_segments(
                        rec_fsig, rec_flane, sig_raw_lens, rec_clk, clocks_info,
                        rec_seq, rec_beg, rec_end, rec_age, rec_flg, rec_step, kidx, S, 8,
                    )
                    acc = t2_totals[(k_name, S)]
                    acc[0] += tb
                    acc[1] += sb
                    acc[2] += len(kidx)
                    acc[3] += sc
                    t2_rank_bps[(k_name, S)].append(tb / n_steps)
                    if S in (5, 10):
                        t4_rank_seg_bytes[(k_name, S)].append(tb)

            del p
            if (r + 1) % 16 == 0 or r == 0 or r == 255:
                rc_mb, rp_mb = _rss_mb()
                (work_dir / "progress.txt").write_text(
                    f"rank={r+1}/256 elapsed_s={time.perf_counter()-t0:.1f} rss_mb={rc_mb:.1f} peak_rss_mb={rp_mb:.1f}\n",
                    encoding="utf-8",
                )

        for fh in shard_fhs:
            fh.close()

        # Save metadata for Part 2
        meta = {
            "global_min_ns": global_min_ns,
            "total_ops": total_ops,
            "num_buckets": NUM_BUCKETS,
            "comm_names": {str(cid): name for name, cid in comm_to_cid.items()},
            "comm_sizes": {str(cid): sz for cid, sz in comm_sizes.items()},
            "comm_ops": {str(cid): sorted(ops) for cid, ops in comm_ops.items()},
            "rank_clocks": {str(r): v for r, v in rank_clocks.items()},
        }
        (work_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=True), encoding="utf-8")

        # Build Table 1
        role_groups = defaultdict(list)
        for r, ops_s, nl, nsigs, ncomms in role_rows:
            role_groups[(int(round(ops_s / 50) * 50), nl, nsigs, ncomms)].append(r)
        role_summary = []
        for (ops_b, nl, nsigs, ncomms), rlist in sorted(role_groups.items(), key=lambda x: x[1][0]):
            vals = [rank_ops_per_step[r] for r in rlist]
            role_summary.append({
                "ranks": len(rlist), "sample_ranks": rlist[:6],
                "ops_per_step_min": round(min(vals), 1), "ops_per_step_max": round(max(vals), 1),
                "lanes": nl, "sigs": nsigs, "comms": ncomms,
            })

        freq_bins = Counter()
        for v in lane_ops_per_step_vals:
            if v <= 1:
                freq_bins["1"] += 1
            elif v <= 2:
                freq_bins["2"] += 1
            elif v <= 4:
                freq_bins["3-4"] += 1
            elif v <= 8:
                freq_bins["5-8"] += 1
            elif v <= 16:
                freq_bins["9-16"] += 1
            elif v <= 32:
                freq_bins["17-32"] += 1
            elif v <= 64:
                freq_bins["33-64"] += 1
            elif v <= 128:
                freq_bins["65-128"] += 1
            elif v <= 256:
                freq_bins["129-256"] += 1
            else:
                freq_bins[">256"] += 1

        comm_size_dist = Counter(comm_sizes.values())
        table1 = {
            "ranks": 256,
            "steps_per_rank": dict(steps_per_rank_cnt),
            "total_ops": total_ops,
            "total_v2_bytes": total_v2_bytes,
            "dropped": total_dropped,
            "sampled_out": total_sampled_out,
            "neg_dt_count": neg_dt_total,
            "max_intra_gap_s": round(max_intra_gap_s, 3),
            "min_inter_gap_s": round(min_inter_gap_s, 3),
            "step_start_spread_s": {str(s): round(step_max_aligned_s[s] - step_min_aligned_s[s], 3) for s in sorted(step_min_aligned_s)},
            "clock_gens": sorted(rank_clock_gens),
            "clock_freqs": sorted(rank_clock_freqs),
            "drift_states": {str(k): v for k, v in drift_states.items()},
            "clk_frame_off_mismatch": clk_frame_off_mismatch,
            "flags": dict(flag_counts),
            "ops_per_step_all_ranks": _stats(rank_ops_per_step),
            "role_summary": role_summary[:16],
            "role_groups_total": len(role_summary),
            "unique_comm_count": len(comm_to_cid),
            "comm_size_dist": {str(k): v for k, v in sorted(comm_size_dist.items())},
            "unique_global_comm_lanes": len(global_comm_lanes),
            "total_rank_lanes": total_rank_lanes,
            "lanes_per_rank": _stats(rank_lanes_counts),
            "lane_ops_per_step_dist": {
                "stats": _stats(lane_ops_per_step_vals),
                "p25": round(_pct(lane_ops_per_step_vals, 0.25), 2),
                "p75": round(_pct(lane_ops_per_step_vals, 0.75), 2),
                "p90": round(_pct(lane_ops_per_step_vals, 0.90), 2),
                "p99": round(_pct(lane_ops_per_step_vals, 0.99), 2),
                "bins": {k: freq_bins.get(k, 0) for k in ("1", "2", "3-4", "5-8", "9-16", "17-32", "33-64", "65-128", "129-256", ">256")},
                "le4_pct": round(100.0 * sum(1 for v in lane_ops_per_step_vals if v <= 4) / total_rank_lanes, 2),
                "le8_pct": round(100.0 * sum(1 for v in lane_ops_per_step_vals if v <= 8) / total_rank_lanes, 2),
                "ops_share_le4_pct": round(100.0 * ops_from_lane_le4 / total_ops, 2),
                "ops_share_le8_pct": round(100.0 * ops_from_lane_le8 / total_ops, 2),
                "ops_share_gt8_pct": round(100.0 * ops_from_lane_gt8 / total_ops, 2),
            },
            "sig0x81_count_per_rank": _stats(rank_sig_counts),
            "sig0x81_bytes_per_rank": _stats(rank_sig_bytes),
            "op_counts": dict(op_counts.most_common()),
        }

        # Build Table 2
        mib = 1024 * 1024
        t2_rows = []
        v2_bps = total_v2_bytes / 10.0
        v2_rank_bps = [b / 10.0 for b in t4_rank_v2_bytes]
        v2_p95 = _pct(v2_rank_bps, 0.95)
        t2_rows.append({
            "cfg": "raw_v2", "S": 10, "total_bytes": total_v2_bytes,
            "bytes_per_step": round(v2_bps, 1), "kept_ops": total_ops,
            "b_per_op": round(total_v2_bytes / total_ops, 3),
            "sig81_pct": None,
            "mib_2048_mean": round(v2_bps * 8 / mib, 2),
            "mib_2048_p95": round(v2_p95 * 2048 / mib, 2),
            "mib_20000_mean": round(v2_bps * (20000 / 256) / mib, 2),
            "mib_20000_p95": round(v2_p95 * 20000 / mib, 2),
        })
        t2_rows.append({
            "cfg": "v3_full_s0", "S": 10, "total_bytes": t2_s0_full_10,
            "bytes_per_step": round(t2_s0_full_10 / 10.0, 1), "kept_ops": total_ops,
            "b_per_op": round(t2_s0_full_10 / total_ops, 3),
            "sig81_pct": None,
            "mib_2048_mean": round((t2_s0_full_10 / 10.0) * 8 / mib, 2),
            "mib_2048_p95": None,
            "mib_20000_mean": round((t2_s0_full_10 / 10.0) * (20000 / 256) / mib, 2),
            "mib_20000_p95": None,
        })
        for k_name, _, _ in t2_keys:
            for S in (10, 5, 1):
                tb, sb, ko, sc = t2_totals[(k_name, S)]
                bps = tb / 10.0
                p95_bps = _pct(t2_rank_bps[(k_name, S)], 0.95)
                t2_rows.append({
                    "cfg": k_name, "S": S, "total_bytes": tb, "segs": sc,
                    "sig81_bytes": sb, "sig81_pct": round(100.0 * sb / tb, 2),
                    "bytes_per_step": round(bps, 1), "kept_ops": ko,
                    "kept_pct": round(100.0 * ko / total_ops, 2),
                    "b_per_op": round(tb / ko, 3) if ko else 0.0,
                    "mib_2048_mean": round(bps * 8 / mib, 2),
                    "mib_2048_p95": round(p95_bps * 2048 / mib, 2),
                    "mib_20000_mean": round(bps * (20000 / 256) / mib, 2),
                    "mib_20000_p95": round(p95_bps * 20000 / mib, 2),
                })

        naive_summary = {}
        for oe in (4, 5, 6, 8):
            all_zero_cl = sum(1 for ck, tot in naive_comm_lane_total_ranks.items() if naive_comm_lane_zero_ranks[oe].get(ck, 0) == tot)
            any_zero_cl = sum(1 for ck, tot in naive_comm_lane_total_ranks.items() if naive_comm_lane_zero_ranks[oe].get(ck, 0) > 0)
            naive_summary[str(oe)] = {
                "zero_rank_lanes": naive_zero_rank_lanes[oe],
                "zero_rank_lanes_pct": round(100.0 * naive_zero_rank_lanes[oe] / total_rank_lanes, 2),
                "zero_seqmod0_rank_lanes": naive_zero_seqmod_rank_lanes[oe],
                "all_ranks_zero_comm_lanes": all_zero_cl,
                "any_rank_zero_comm_lanes": any_zero_cl,
                "top_calls_per_step": dict(naive_calls_dist_zero[oe].most_common(8)),
                "examples": naive_examples[oe][:3],
            }

        # Build Table 4 (8-NPU host tar bundling vs loose files)
        # Note: for S=5, 10 sampled steps produce 2 segments/rank (2 rotation windows);
        # for S=10, 1 segment/rank (1 rotation window).
        t4_rows = []
        for k_name in ("v3_full", "kf4_oe4", "kf4_oe5", "kf4_oe6", "kf4_oe8", "kf8_oe4", "kf8_oe5", "kf8_oe6", "kf8_oe8"):
            for S in (5, 10):
                n_win = 10 // S
                per_tar_win = []
                for w in range(32):
                    wr = worker_ranks[w]
                    # Average single-window tar size = sum over 8 ranks of (bin_bytes/n_win + clock.json) + tar overhead
                    sz = 1024
                    for r in wr:
                        seg_b = t4_rank_seg_bytes[(k_name, S)][r] // n_win
                        sz += _tar_member_bytes(len(f"rank{r}/hccl_probe.global.seg0.bin"), seg_b)
                        sz += _tar_member_bytes(len(f"rank{r}/clock.json"), rank_clock_bytes[r])
                    per_tar_win.append(sz)
                loose_per_win_256 = 256 * 2  # 256 bins + 256 clock.json per window
                tar_per_win_256 = 32
                loose_per_win_20k = 20000 * 2
                tar_per_win_20k = 2500
                t4_rows.append({
                    "cfg": k_name, "S": S, "windows_in_10": n_win,
                    "loose_objs_256_win": loose_per_win_256, "tar_objs_256_win": tar_per_win_256,
                    "loose_objs_256_10st": 256 * (n_win + 1), "tar_objs_256_10st": 32 * n_win,
                    "loose_objs_20k_win": loose_per_win_20k, "tar_objs_20k_win": tar_per_win_20k,
                    "obj_reduction_x": 16,
                    "tar_bytes_min": min(per_tar_win),
                    "tar_bytes_p50": int(_pct(per_tar_win, 0.50)),
                    "tar_bytes_max": max(per_tar_win),
                })

        rss_cur, rss_peak = _rss_mb()
        wall_s = round(time.perf_counter() - t0, 2)
        report = {
            "self_check": {
                "rank0_shift8": s8_info["total"], "rank0_shift8_exp": 427027,
                "rank0_shift0": s0_info["total"], "rank0_shift0_exp": 584694,
                "fast_counter_match": True, "v2_official_match": True,
                "tar_formula_check": tar_formula_check, "tar_10k_pad_diff": tar_pad_diff,
            },
            "perf": {"wall_s": wall_s, "rss_mb": round(rss_cur, 1), "peak_rss_mb": round(rss_peak, 1)},
            "table1": table1,
            "table2_rows": t2_rows,
            "naive_gcd": naive_summary,
            "table4_rows": t4_rows,
        }
        (work_dir / "part1_summary.json").write_text(json.dumps(report, ensure_ascii=True, indent=1), encoding="utf-8")

        # Slim stdout JSON strictly under 24 KB
        slim_t2 = [
            {
                "c": row["cfg"], "S": row["S"], "B": row["total_bytes"],
                "s81%": row["sig81_pct"], "ops": row["kept_ops"],
                "b/op": row["b_per_op"],
                "2kM": row["mib_2048_mean"], "2kP95": row["mib_2048_p95"],
                "20kM": row["mib_20000_mean"], "20kP95": row["mib_20000_p95"],
            }
            for row in t2_rows
        ]
        slim_out = {
            "self_check": report["self_check"],
            "perf": report["perf"],
            "table1": table1,
            "table2": slim_t2,
            "naive_gcd": naive_summary,
            "table4": [r for r in t4_rows if r["cfg"] in ("v3_full", "kf4_oe4", "kf4_oe5", "kf4_oe8", "kf8_oe4", "kf8_oe5", "kf8_oe8")],
            "saved_json": str(work_dir / "part1_summary.json"),
        }
        payload = json.dumps(slim_out, ensure_ascii=True)
        if len(payload) > 25000:
            slim_out["table1"]["role_summary"] = slim_out["table1"]["role_summary"][:8]
            for oe in list(slim_out["naive_gcd"]):
                slim_out["naive_gcd"][oe]["examples"] = slim_out["naive_gcd"][oe]["examples"][:2]
            payload = json.dumps(slim_out, ensure_ascii=True)
        sys.stdout.write(payload + "\n")
        return 0
    except Exception as exc:
        import traceback
        sys.stdout.write(json.dumps({
            "error": type(exc).__name__, "detail": str(exc)[:400],
            "tb": traceback.format_exc()[-1200:],
        }, ensure_ascii=True) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

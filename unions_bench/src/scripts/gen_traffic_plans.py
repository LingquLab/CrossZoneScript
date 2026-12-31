#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
#
# 功能：为 A5 Pod（默认 128P = 2 机柜 × 8 框 × 8 卡，柜内:跨柜 = 1:1）生成 Stage 0 ~ Stage 5
#       的 MEM / URMA 双后端 .plan 流表文件与对应环境变量脚本。
# 设计要点：
#   - 6 口与 2 口流量字节配比默认 3:1，QP 个数组合独立（聚焦典型档 16+8、16+16、24+8）；
#   - 所有发送核/QP 在目标卡拥有独占 64B Flag 槽，零发端 SyncAll，匹配收端单次 SIMD ReduceMin；
#   - 生成阶段自动校验 URMA 单 SQ 总 WQE 数 <= 12000，防止触发 16384 CQ Wrap。

import argparse
import json
import math
import os
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

FLAG_BASE_OFFSET = 64 * 1024         # 64 KiB
FLAG_SLOT_STRIDE = 64                # 每槽 64B CacheLine
TOKEN_TABLE_OFFSET = 128 * 1024      # 128 KiB（留 512 KiB 给最多 16384 轮令牌）
DATA_BASE_OFFSET = 2 * 1024 * 1024   # 2 MiB 对齐数据区起点
MAX_SAFE_UDMA_WQES = 12000
MAX_RECV_SLOTS = 512

BACKEND_MAP = {
    "MEM": "MEM_WRITE",
    "MEM_WRITE": "MEM_WRITE",
    "MEM_READ": "MEM_READ",
    "URMA": "URMA_PUT",
    "URMA_PUT": "URMA_PUT",
    "URMA_GET": "URMA_GET",
}

TIER_FM = 0
TIER_INTRA_CAB = 1
TIER_INTER_CAB = 2

ROLE_MAIN = 0
ROLE_VICTIM = 1

PLANE_AUTO = 0
PLANE_CLOS6 = 1
PLANE_CLOS2 = 2
PLANE_FM = 3


def align_up(value: int, align: int) -> int:
    return (value + align - 1) // align * align


def rank_tier(src: int, dst: int) -> int:
    if src // 8 == dst // 8:
        return TIER_FM
    if src // 64 == dst // 64:
        return TIER_INTRA_CAB
    return TIER_INTER_CAB


def card_class(rank: int) -> str:
    return "A" if (rank % 8) < 4 else "B"


@dataclass
class SendSpec:
    src: int
    dst: int
    tier: int
    role: int
    plane: int
    core_begin: int
    core_count: int
    qp_begin: int
    qp_count: int
    inflight: int
    batch_k: int
    src_off: int
    dst_off: int
    msg_bytes: int
    wqe_bytes: int
    flag_off: int
    recv_slot: int
    send_flag: int = 1
    local_region: int = 0
    remote_region: int = 0


@dataclass
class RecvSpec:
    dst: int
    src: int
    tier: int
    role: int
    slot_idx: int
    flag_off: int
    expected_bytes: int
    dst_off: int
    rel_src_off: int = 0


@dataclass
class PlanBuilder:
    name: str
    stage: str
    pattern: str
    backend: str
    rank_size: int
    pacing: str = "CONTINUOUS"
    card_class_tag: str = "MIX"
    intra_inter_ratio: str = "1:1"
    clos6_clos2_bytes_ratio: str = "3:1"
    warmup_rounds: int = 10
    measured_rounds: int = 100
    window_rounds: int = 10
    use_shared_qp: int = 1
    qp_6p: int = 16
    qp_2p: int = 8
    simt_threshold_bytes: int = 0
    flag_backoff_cycles: int = 2000
    verify_data: int = 0
    period_ns: int = 200000
    guard_ns: int = 20000
    sends: List[SendSpec] = field(default_factory=list)
    recvs: List[RecvSpec] = field(default_factory=list)
    max_send_cores: int = 24
    _next_core: Dict[int, int] = field(default_factory=dict)
    _next_recv_slot: Dict[int, int] = field(default_factory=dict)
    _next_src_off: Dict[int, int] = field(default_factory=dict)
    _next_dst_off: Dict[int, int] = field(default_factory=dict)

    @property
    def is_urma(self) -> bool:
        return self.backend.startswith("URMA")

    def _alloc_mem_cores(self, rank: int, count: int) -> int:
        # 有界轮询分配 MEM 发送核，保证 totalBlocks 严格不超过 A5 物理 AIV 核数（防止波次调度与收端核互锁）
        cap = max(count, self.max_send_cores)
        cur = self._next_core.get(rank, 0)
        if cur + count > cap:
            cur = 0
        self._next_core[rank] = (cur + count) % cap
        return cur

    def _alloc_urma_cores(self, qp_begin: int, qp_count: int, requested_cores: int) -> Tuple[int, int]:
        # URMA Shared QP 严格按物理 qpIdx 固定绑定专属 AIV 核，杜绝任意两个 AIV 并发操作同一物理 SQ
        if self.use_shared_qp:
            total_qps = max(1, self.qp_6p + self.qp_2p)
            if total_qps <= self.max_send_cores:
                return qp_begin, qp_count
            # 若总 QP 数超过核数上限（如 36+12=48），按物理 qpIdx 折叠到同一专属核
            return qp_begin % self.max_send_cores, 1
        return qp_begin, min(requested_cores, qp_count)

    def _alloc_recv_slots(self, dst: int, count: int) -> int:
        cur = self._next_recv_slot.get(dst, 0)
        if cur + count > MAX_RECV_SLOTS:
            raise ValueError(f"plan {self.name}: dst rank {dst} exceeds {MAX_RECV_SLOTS} recv slots")
        self._next_recv_slot[dst] = cur + count
        return cur

    def _alloc_src_off(self, src: int, nbytes: int) -> int:
        cur = self._next_src_off.get(src, DATA_BASE_OFFSET)
        self._next_src_off[src] = align_up(cur + max(nbytes, 512), 4096)
        return cur

    def _alloc_dst_off(self, dst: int, nbytes: int) -> int:
        # 接收数据区与发送数据区错开（默认前 128 MiB 放发端源数据，后半放收端目的数据）
        cur = self._next_dst_off.get(dst, DATA_BASE_OFFSET + 128 * 1024 * 1024)
        self._next_dst_off[dst] = align_up(cur + max(nbytes, 512), 4096)
        return cur

    def add_flow(
        self,
        src: int,
        dst: int,
        msg_bytes: int,
        core_count: int = 1,
        qp_begin: int = 0,
        qp_count: int = 1,
        plane: int = PLANE_AUTO,
        role: int = ROLE_MAIN,
        inflight: int = 32,
        batch_k: int = 8,
        wqe_bytes: int = 0,
    ) -> None:
        assert src != dst, "self flow not supported"
        tier = rank_tier(src, dst)
        msg_bytes = align_up(msg_bytes, 512)
        src_off = self._alloc_src_off(src, msg_bytes)
        dst_off = self._alloc_dst_off(dst, msg_bytes)
        if self.is_urma:
            core_begin, core_count = self._alloc_urma_cores(qp_begin, qp_count, core_count)
        else:
            core_begin = self._alloc_mem_cores(src, core_count)

        flag_writers = qp_count if self.is_urma else core_count
        slot_base = self._alloc_recv_slots(dst, flag_writers)
        flag_off = FLAG_BASE_OFFSET + slot_base * FLAG_SLOT_STRIDE

        if wqe_bytes == 0 and self.is_urma:
            # 默认单 WQE 等于单 QP 分片大小（大包稳态少 WQE，严防 CQ Wrap）
            per_qp = max(512, align_up(msg_bytes // max(1, qp_count), 512))
            wqe_bytes = min(per_qp, 16 * 1024 * 1024)

        self.sends.append(
            SendSpec(
                src=src,
                dst=dst,
                tier=tier,
                role=role,
                plane=plane,
                core_begin=core_begin,
                core_count=core_count,
                qp_begin=qp_begin,
                qp_count=qp_count,
                inflight=inflight,
                batch_k=batch_k,
                src_off=src_off,
                dst_off=dst_off,
                msg_bytes=msg_bytes,
                wqe_bytes=wqe_bytes,
                flag_off=flag_off,
                recv_slot=slot_base,
                send_flag=1,
            )
        )

        # 为每个独立发射核/QP 注册对应收端槽，使收端单次 SIMD ReduceMin 覆盖全部在途分片
        if self.is_urma:
            per_writer_bytes = msg_bytes // flag_writers
            rem_bytes = msg_bytes % flag_writers
            for w in range(flag_writers):
                w_bytes = per_writer_bytes + (1 if w < rem_bytes else 0)
                rel_off = w * per_writer_bytes + min(w, rem_bytes)
                s_idx = slot_base + w
                self.recvs.append(
                    RecvSpec(
                        dst=dst,
                        src=src,
                        tier=tier,
                        role=role,
                        slot_idx=s_idx,
                        flag_off=FLAG_BASE_OFFSET + s_idx * FLAG_SLOT_STRIDE,
                        expected_bytes=w_bytes,
                        dst_off=dst_off + rel_off,
                        rel_src_off=rel_off,
                    )
                )
        else:
            # MEM 按 512B 块切分，与 unions_bench_mem_kernel.cpp::SliceFlowForCore 严格一致
            align = 512
            if flag_writers <= 1 or msg_bytes <= align:
                slices = [(0, msg_bytes)] + [(0, 0)] * (flag_writers - 1)
            else:
                total_blocks = (msg_bytes + align - 1) // align
                base_blocks = total_blocks // flag_writers
                extra = total_blocks % flag_writers
                slices = []
                for w in range(flag_writers):
                    my_blocks = base_blocks + (1 if w < extra else 0)
                    start_block = w * base_blocks + min(w, extra)
                    s_off = start_block * align
                    s_len = 0 if s_off >= msg_bytes else min(my_blocks * align, msg_bytes - s_off)
                    slices.append((s_off, s_len))
            for w, (rel_off, w_bytes) in enumerate(slices):
                s_idx = slot_base + w
                self.recvs.append(
                    RecvSpec(
                        dst=dst,
                        src=src,
                        tier=tier,
                        role=role,
                        slot_idx=s_idx,
                        flag_off=FLAG_BASE_OFFSET + s_idx * FLAG_SLOT_STRIDE,
                        expected_bytes=w_bytes,
                        dst_off=dst_off + rel_off,
                        rel_src_off=rel_off,
                    )
                )

    def add_clos_split_flow(
        self,
        src: int,
        dst: int,
        total_bytes: int,
        bytes_ratio: Tuple[int, int] = (3, 1),
        qp_6p_slice: Tuple[int, int] = (0, 16),
        qp_2p_slice: Tuple[int, int] = (16, 8),
        cores_6p: int = 4,
        cores_2p: int = 2,
        role: int = ROLE_MAIN,
    ) -> None:
        """对 URMA 跨框流按流量字节比（默认 3:1）拆到 6口/2口平面，QP 个数独立控制；MEM 则合并为单流。"""
        if not self.is_urma:
            self.add_flow(src, dst, total_bytes, core_count=cores_6p + cores_2p, plane=PLANE_AUTO, role=role)
            return

        r6, r2 = bytes_ratio
        denom = r6 + r2
        bytes_6p = align_up(total_bytes * r6 // denom, 512) if r6 > 0 else 0
        bytes_2p = align_up(total_bytes * r2 // denom, 512) if r2 > 0 else 0

        if bytes_6p > 0 and qp_6p_slice[1] > 0:
            self.add_flow(
                src, dst, bytes_6p,
                core_count=min(cores_6p, qp_6p_slice[1]),
                qp_begin=qp_6p_slice[0], qp_count=qp_6p_slice[1],
                plane=PLANE_CLOS6, role=role,
            )
        if bytes_2p > 0 and qp_2p_slice[1] > 0:
            self.add_flow(
                src, dst, bytes_2p,
                core_count=min(cores_2p, qp_2p_slice[1]),
                qp_begin=qp_2p_slice[0], qp_count=qp_2p_slice[1],
                plane=PLANE_CLOS2, role=role,
            )

    def required_buffer_bytes(self) -> int:
        max_src = max(self._next_src_off.values(), default=DATA_BASE_OFFSET)
        max_dst = max(self._next_dst_off.values(), default=DATA_BASE_OFFSET + 128 * 1024 * 1024)
        # 至少 256 MiB，按 2 MiB 向上对齐
        return align_up(max(256 * 1024 * 1024, max_src, max_dst + 4 * 1024 * 1024), 2 * 1024 * 1024)

    def validate_cq_budget(self) -> None:
        if not self.is_urma:
            return
        total_rounds = self.warmup_rounds + self.measured_rounds
        sq_wqes: Dict[Tuple[int, int], int] = {}
        for s in self.sends:
            slice_bytes = max(1, s.msg_bytes // max(1, s.qp_count))
            wqe_chunk = s.wqe_bytes if s.wqe_bytes > 0 else slice_bytes
            data_wqes_per_round = math.ceil(slice_bytes / wqe_chunk)
            flag_wqes_total = total_rounds // self.window_rounds if s.send_flag else 0
            per_qp_total = total_rounds * data_wqes_per_round + flag_wqes_total
            for lq in range(s.qp_count):
                key = (s.src, s.qp_begin + lq) if self.use_shared_qp else (s.src, (s.dst << 10) | (s.qp_begin + lq))
                sq_wqes[key] = sq_wqes.get(key, 0) + per_qp_total
                if sq_wqes[key] > MAX_SAFE_UDMA_WQES:
                    raise ValueError(
                        f"plan {self.name}: SQ {key} total WQEs {sq_wqes[key]} > {MAX_SAFE_UDMA_WQES} (CQ wrap guard)"
                    )

    def write(self, out_dir: str) -> Dict[str, object]:
        self.validate_cq_budget()
        os.makedirs(out_dir, exist_ok=True)
        plan_path = os.path.join(out_dir, f"{self.name}.plan")
        buf_bytes = self.required_buffer_bytes()

        lines = [
            f"# TileXR UnionsBench Plan: {self.name}",
            " ".join([
                "META",
                f"stage={self.stage}",
                f"pattern={self.pattern}",
                f"backend={self.backend}",
                f"pacing={self.pacing}",
                f"rank_size={self.rank_size}",
                f"card_class={self.card_class_tag}",
                f"intra_inter_ratio={self.intra_inter_ratio}",
                f"clos6_clos2_bytes_ratio={self.clos6_clos2_bytes_ratio}",
                f"warmup_rounds={self.warmup_rounds}",
                f"measured_rounds={self.measured_rounds}",
                f"window_rounds={self.window_rounds}",
                f"use_shared_qp={self.use_shared_qp}",
                f"qp_6p={self.qp_6p}",
                f"qp_2p={self.qp_2p}",
                f"simt_threshold_bytes={self.simt_threshold_bytes}",
                f"flag_backoff_cycles={self.flag_backoff_cycles}",
                f"verify_data={self.verify_data}",
                f"period_ns={self.period_ns}",
                f"guard_ns={self.guard_ns}",
                f"buffer_bytes={buf_bytes}",
                f"flag_base_offset={FLAG_BASE_OFFSET}",
                f"token_table_offset={TOKEN_TABLE_OFFSET}",
            ]),
        ]

        for s in self.sends:
            lines.append(
                f"SEND {s.src} {s.dst} {s.tier} {s.role} {s.plane} "
                f"{s.core_begin} {s.core_count} {s.qp_begin} {s.qp_count} "
                f"{s.inflight} {s.batch_k} {s.local_region} {s.remote_region} "
                f"{s.src_off} {s.dst_off} {s.msg_bytes} {s.wqe_bytes} "
                f"{s.flag_off} {s.recv_slot} {s.send_flag}"
            )
        for r in self.recvs:
            lines.append(
                f"RECV {r.dst} {r.src} {r.tier} {r.role} "
                f"{r.slot_idx} {r.flag_off} {r.expected_bytes} {r.dst_off} {r.rel_src_off}"
            )

        with open(plan_path, "w", encoding="utf-8", newline="\n") as fp:
            fp.write("\n".join(lines) + "\n")

        env = {
            "TILEXR_ENABLE_UDMA": "1" if self.is_urma else "0",
        }
        if self.is_urma and self.use_shared_qp:
            env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(self.qp_6p + self.qp_2p)
            env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(self.qp_6p)

        return {
            "name": self.name,
            "stage": self.stage,
            "pattern": self.pattern,
            "backend": self.backend,
            "plan_file": f"{self.name}.plan",
            "rank_size": self.rank_size,
            "send_flows": len(self.sends),
            "recv_slots": len(self.recvs),
            "buffer_bytes": buf_bytes,
            "env": env,
        }


def generate_stage0(backends: List[str], rank_size: int) -> List[PlanBuilder]:
    """Stage 0：精简低时延单卡打满标定（MEM 核数/SIMT 对比；URMA 典型 QP 16+8/16+16/24+8；1:1 柜内+跨柜核验）。"""
    plans: List[PlanBuilder] = []
    intra_dst = 8 if rank_size > 8 else 1
    inter_dst = 64 if rank_size > 64 else intra_dst

    for bk in backends:
        if bk.startswith("MEM"):
            # 0.1 MEM 核数与小包 SIMT 对比（4 / 8 / 16 / 24 核）
            for cores in (4, 8, 16, 24):
                p = PlanBuilder(
                    name=f"s0_mem_1to2_1to1_c{cores}_16m",
                    stage="stage0", pattern=f"mem_1to2_c{cores}",
                    backend=bk, rank_size=rank_size, card_class_tag="A",
                    use_shared_qp=0, qp_6p=0, qp_2p=0,
                    warmup_rounds=10, measured_rounds=80, window_rounds=10,
                )
                half_c = max(1, cores // 2)
                p.add_flow(0, intra_dst, 16 * 1024 * 1024, core_count=half_c)
                if inter_dst != intra_dst:
                    p.add_flow(0, inter_dst, 16 * 1024 * 1024, core_count=cores - half_c)
                plans.append(p)

            # 小包 4KB MTE vs SIMT 延迟对比
            for simt_th, tag in ((0, "mte"), (4096, "simt")):
                p = PlanBuilder(
                    name=f"s0_mem_small4k_{tag}",
                    stage="stage0", pattern=f"mem_4k_{tag}",
                    backend=bk, rank_size=rank_size, card_class_tag="A",
                    pacing="ALIGNED_BURST", use_shared_qp=0, qp_6p=0, qp_2p=0,
                    simt_threshold_bytes=simt_th,
                    warmup_rounds=20, measured_rounds=200, window_rounds=1,
                )
                p.add_flow(0, intra_dst, 4096, core_count=4)
                plans.append(p)
        else:
            # 0.2 URMA 固定流量字节比 3:1，对比典型 QP 个数组合：16+8、16+16、24+8
            for qp6, qp2 in ((16, 8), (16, 16), (24, 8)):
                p = PlanBuilder(
                    name=f"s0_urma_1to2_qp{qp6}p{qp2}_bytes3to1",
                    stage="stage0", pattern=f"urma_1to2_qp_{qp6}_{qp2}",
                    backend=bk, rank_size=rank_size, card_class_tag="A",
                    clos6_clos2_bytes_ratio="3:1",
                    use_shared_qp=1, qp_6p=qp6, qp_2p=qp2, max_send_cores=qp6 + qp2,
                    warmup_rounds=10, measured_rounds=80, window_rounds=10,
                )
                # 柜内与跨柜各分一半 QP，1:1 并发打满单卡全部 Clos 出框口
                h6, h2 = qp6 // 2, qp2 // 2
                p.add_clos_split_flow(
                    0, intra_dst, 32 * 1024 * 1024, (3, 1),
                    qp_6p_slice=(0, h6), qp_2p_slice=(qp6, h2),
                    cores_6p=min(8, h6), cores_2p=min(4, h2),
                )
                if inter_dst != intra_dst:
                    p.add_clos_split_flow(
                        0, inter_dst, 32 * 1024 * 1024, (3, 1),
                        qp_6p_slice=(h6, qp6 - h6), qp_2p_slice=(qp6 + h2, qp2 - h2),
                        cores_6p=min(8, qp6 - h6), cores_2p=min(4, qp2 - h2),
                    )
                plans.append(p)

            # 0.3 快速核验纯 6口 (1:0)、纯 2口 (0:1) 与仅柜内 / 仅跨柜叠加效率（以 16+8 为代表）
            for r6, r2, tag in ((1, 0, "only6p"), (0, 1, "only2p")):
                p = PlanBuilder(
                    name=f"s0_urma_plane_{tag}_qp16p8",
                    stage="stage0", pattern=f"urma_plane_{tag}",
                    backend=bk, rank_size=rank_size, card_class_tag="A",
                    clos6_clos2_bytes_ratio=f"{r6}:{r2}",
                    use_shared_qp=1, qp_6p=16, qp_2p=8,
                    warmup_rounds=10, measured_rounds=60, window_rounds=10,
                )
                p.add_clos_split_flow(
                    0, intra_dst, 32 * 1024 * 1024, (r6, r2),
                    qp_6p_slice=(0, 8), qp_2p_slice=(16, 4), cores_6p=8, cores_2p=4,
                )
                if inter_dst != intra_dst:
                    p.add_clos_split_flow(
                        0, inter_dst, 32 * 1024 * 1024, (r6, r2),
                        qp_6p_slice=(8, 8), qp_2p_slice=(20, 4), cores_6p=8, cores_2p=4,
                    )
                plans.append(p)
    return plans


def generate_stage1(backends: List[str], rank_size: int) -> List[PlanBuilder]:
    """Stage 1：三层级多锚点 P2P 端口与 NL 画像（L0 FM、L1 柜内锚点 0/4、L2 跨柜锚点 0/4）。"""
    plans: List[PlanBuilder] = []
    for bk in backends:
        # 本框 0..7 逐卡到异框上半区(8)与下半区(12)，及跨柜上半区(64)与下半区(68)
        anchors = []
        if rank_size >= 16:
            anchors.extend([(8, "L1_anchorA"), (12, "L1_anchorB")])
        if rank_size >= 72:
            anchors.extend([(64, "L2_anchorA"), (68, "L2_anchorB")])
        for dst, atag in anchors:
            for src in (0, 4):  # 代表 A 类(卡0) 与 B 类(卡4)；全扫描可扩展为 range(8)
                p = PlanBuilder(
                    name=f"s1_{bk.lower()}_p2p_r{src}_to_{atag}",
                    stage="stage1", pattern=f"p2p_{atag}",
                    backend=bk, rank_size=rank_size, card_class_tag=card_class(src),
                    intra_inter_ratio="1:0" if dst < 64 else "0:1",
                    use_shared_qp=1 if bk.startswith("URMA") else 0,
                    qp_6p=16 if bk.startswith("URMA") else 0,
                    qp_2p=8 if bk.startswith("URMA") else 0,
                    warmup_rounds=10, measured_rounds=60, window_rounds=10,
                )
                p.add_clos_split_flow(
                    src, dst, 32 * 1024 * 1024, (3, 1),
                    qp_6p_slice=(0, 16), qp_2p_slice=(16, 8), cores_6p=8, cores_2p=4,
                )
                plans.append(p)
    return plans


def generate_stage2(backends: List[str], rank_size: int) -> List[PlanBuilder]:
    """Stage 2：单卡上限与三路出口联合包络（FM 7口 + 柜内 Clos + 跨柜 Clos）。"""
    plans: List[PlanBuilder] = []
    if rank_size < 16:
        return plans
    inter_base = 64 if rank_size >= 72 else 8
    for bk in backends:
        for src, cls in ((0, "A"), (4, "B")):
            # 2.3 三路联合：Clos 1:1 满载 + 叠加 1 / 4 / 7 条框内 FM 流
            for fm_peers in (0, 1, 4, 7):
                p = PlanBuilder(
                    name=f"s2_{bk.lower()}_joint_cls{cls}_fm{fm_peers}_clos1to1",
                    stage="stage2", pattern=f"joint_fm{fm_peers}_clos1to1",
                    backend=bk, rank_size=rank_size, card_class_tag=cls,
                    use_shared_qp=1 if bk.startswith("URMA") else 0,
                    qp_6p=16 if bk.startswith("URMA") else 0,
                    qp_2p=8 if bk.startswith("URMA") else 0,
                    warmup_rounds=10, measured_rounds=60, window_rounds=10,
                )
                # 柜内 + 跨柜 1:1 Clos
                p.add_clos_split_flow(
                    src, 8 + (src % 4), 24 * 1024 * 1024, (3, 1),
                    qp_6p_slice=(0, 8), qp_2p_slice=(16, 4), cores_6p=4, cores_2p=2,
                )
                if inter_base != 8:
                    p.add_clos_split_flow(
                        src, inter_base + (src % 4), 24 * 1024 * 1024, (3, 1),
                        qp_6p_slice=(8, 8), qp_2p_slice=(20, 4), cores_6p=4, cores_2p=2,
                    )
                # 叠加 fm_peers 条框内 FM 流（使用独立 AIV 核，避免核竞争混淆 NL 竞争）
                fm_targets = [r for r in range(8) if r != src][:fm_peers]
                for idx, dst in enumerate(fm_targets):
                    if bk.startswith("URMA"):
                        p.add_flow(src, dst, 8 * 1024 * 1024, core_count=1,
                                   qp_begin=idx % 16, qp_count=1, plane=PLANE_FM)
                    else:
                        p.add_flow(src, dst, 8 * 1024 * 1024, core_count=1, plane=PLANE_FM)
                plans.append(p)
    return plans


def generate_stage3(backends: List[str], rank_size: int) -> List[PlanBuilder]:
    """Stage 3：一打多 (1-to-N) 与多打一 (K-to-1：多A->单A、多A->单B、多B->单A)。"""
    plans: List[PlanBuilder] = []
    for bk in backends:
        # 3.1 一打多（1:1 柜内+跨柜混合）
        for fanout in (2, 8, 16, 32):
            if fanout + 8 > rank_size:
                continue
            p = PlanBuilder(
                name=f"s3_{bk.lower()}_1to{fanout}_mixed",
                stage="stage3", pattern=f"1to{fanout}_mixed",
                backend=bk, rank_size=rank_size, card_class_tag="A",
                use_shared_qp=1 if bk.startswith("URMA") else 0,
                qp_6p=16 if bk.startswith("URMA") else 0,
                qp_2p=8 if bk.startswith("URMA") else 0,
                warmup_rounds=10, measured_rounds=60, window_rounds=10,
            )
            half = fanout // 2
            intra_targets = [r for r in range(8, min(64, rank_size))][:half]
            inter_targets = [r for r in range(64, rank_size)][:fanout - len(intra_targets)]
            targets = intra_targets + inter_targets
            per_dst = max(64 * 1024, (32 * 1024 * 1024) // len(targets))
            for i, dst in enumerate(targets):
                p.add_clos_split_flow(
                    0, dst, per_dst, (3, 1),
                    qp_6p_slice=(i % 16, 1), qp_2p_slice=(16 + (i % 8), 1),
                    cores_6p=1, cores_2p=1,
                )
            plans.append(p)

        # 3.2 多打一（对齐突发齐射 + 三组等价类对照）
        if rank_size >= 16:
            for k_fanin in (4, 8, 16):
                for src_cls, dst_rank, tag in (("A", 0, "multiA_to_A"), ("A", 4, "multiA_to_B"), ("B", 0, "multiB_to_A")):
                    srcs = [r for r in range(8, rank_size) if card_class(r) == src_cls][:k_fanin]
                    if len(srcs) < k_fanin:
                        continue
                    p = PlanBuilder(
                        name=f"s3_{bk.lower()}_{k_fanin}to1_{tag}",
                        stage="stage3", pattern=f"{k_fanin}to1_{tag}",
                        backend=bk, rank_size=rank_size, card_class_tag=tag,
                        pacing="ALIGNED_BURST",
                        use_shared_qp=1 if bk.startswith("URMA") else 0,
                        qp_6p=16 if bk.startswith("URMA") else 0,
                        qp_2p=8 if bk.startswith("URMA") else 0,
                        warmup_rounds=10, measured_rounds=40, window_rounds=1,
                    )
                    for i, s in enumerate(srcs):
                        p.add_clos_split_flow(
                            s, dst_rank, 4 * 1024 * 1024, (3, 1),
                            qp_6p_slice=(i % 16, 2), qp_2p_slice=(16 + (i % 8), 1),
                            cores_6p=2, cores_2p=1,
                        )
                    plans.append(p)
    return plans


def generate_stage4(backends: List[str], rank_size: int) -> List[PlanBuilder]:
    """Stage 4：多打多（纯 FM、单框聚合出口、纯 Clos、全域弱扩展 All2All、倾斜热点 + Victim）。"""
    plans: List[PlanBuilder] = []
    for bk in backends:
        # 4.2 单框 k=1,2,4(纯A),4(纯B),8 卡并发跨框出流，测整框聚合出口联合上限
        if rank_size >= 72:
            box_sets = [
                ([0], "k1_A"), ([0, 1], "k2_A"), ([0, 1, 2, 3], "k4_pureA"),
                ([4, 5, 6, 7], "k4_pureB"), (list(range(8)), "k8_full"),
            ]
            for senders, tag in box_sets:
                p = PlanBuilder(
                    name=f"s4_{bk.lower()}_box_egress_{tag}",
                    stage="stage4", pattern=f"box_egress_{tag}",
                    backend=bk, rank_size=rank_size, card_class_tag=tag,
                    use_shared_qp=1 if bk.startswith("URMA") else 0,
                    qp_6p=16 if bk.startswith("URMA") else 0,
                    qp_2p=8 if bk.startswith("URMA") else 0,
                    warmup_rounds=10, measured_rounds=60, window_rounds=10,
                )
                for s in senders:
                    # 每卡 1:1 发往柜内异框与跨柜不同目标，保证收端不汇聚
                    dst_intra = 8 + (s % 8) + ((s // 4) * 8)
                    dst_inter = 64 + (s % 8) + ((s // 4) * 8)
                    p.add_clos_split_flow(
                        s, dst_intra, 16 * 1024 * 1024, (3, 1),
                        qp_6p_slice=(0, 8), qp_2p_slice=(16, 4), cores_6p=4, cores_2p=2,
                    )
                    p.add_clos_split_flow(
                        s, dst_inter, 16 * 1024 * 1024, (3, 1),
                        qp_6p_slice=(8, 8), qp_2p_slice=(20, 4), cores_6p=4, cores_2p=2,
                    )
                plans.append(p)

        # 4.4 全域弱扩展与多形态 32P/64P/128P 对照：
        # 覆盖单柜内（如 0..63）、跨柜全速（前后 64P 各挑一半实现 1:1 满出口，如 0..31+64..95）、
        # 纯跨柜二分图（柜0<->柜1）、以及全 128P（0..127）
        all2all_topos: List[Tuple[str, List[int], str, bool]] = []
        if rank_size >= 8:
            all2all_topos.append(("p8_intra_box", list(range(8)), "0:0", False))
        if rank_size >= 16:
            all2all_topos.append(("p16_intra_cab", list(range(16)), "1:0", False))
        if rank_size >= 32:
            all2all_topos.append(("p32_intra_cab", list(range(32)), "1:0", False))
        if rank_size >= 64:
            all2all_topos.append(("p64_intra_cab", list(range(64)), "1:0", False))
        if rank_size >= 80:
            # 跨柜全速 32P：前 64P 挑 16P + 后 64P 挑 16P（1:1 满出口）
            all2all_topos.append(("p32_split16p16_fullspeed", list(range(16)) + list(range(64, 80)), "1:1", False))
        if rank_size >= 96:
            # 跨柜全速 64P：前 64P 挑 32P + 后 64P 挑 32P（1:1 满出口，对照单柜 64P）
            all2all_topos.append(("p64_split32p32_fullspeed", list(range(32)) + list(range(64, 96)), "1:1", False))
            # 纯跨柜二分图 64P（仅柜0 <-> 柜1，屏蔽框内与柜内）
            all2all_topos.append(("p64_bipartite_inter_only", list(range(32)) + list(range(64, 96)), "0:1", True))
        if rank_size >= 128:
            all2all_topos.append(("p128_full", list(range(128)), "1:1", False))
            all2all_topos.append(("p128_bipartite_inter_only", list(range(128)), "0:1", True))

        for tname, active_ranks, ratio_tag, inter_only in all2all_topos:
            scale = len(active_ranks)
            p = PlanBuilder(
                name=f"s4_{bk.lower()}_all2all_{tname}",
                stage="stage4", pattern=f"all2all_{tname}",
                backend=bk, rank_size=rank_size, card_class_tag="MIX",
                intra_inter_ratio=ratio_tag,
                use_shared_qp=1 if bk.startswith("URMA") else 0,
                qp_6p=16 if bk.startswith("URMA") else 0,
                qp_2p=8 if bk.startswith("URMA") else 0,
                warmup_rounds=10, measured_rounds=50, window_rounds=10,
            )
            for idx_s, s in enumerate(active_ranks):
                peers = [
                    active_ranks[(idx_s + step) % scale]
                    for step in range(1, scale)
                    if (not inter_only) or (rank_tier(s, active_ranks[(idx_s + step) % scale]) == TIER_INTER_CAB)
                ]
                if not peers:
                    continue
                per_peer = max(64 * 1024, (16 * 1024 * 1024) // len(peers))
                for step_i, d in enumerate(peers, start=1):
                    if rank_tier(s, d) == TIER_FM:
                        p.add_flow(s, d, per_peer, core_count=1,
                                   qp_begin=step_i % 16, qp_count=1, plane=PLANE_FM)
                    else:
                        p.add_clos_split_flow(
                            s, d, per_peer, (3, 1),
                            qp_6p_slice=(step_i % 16, 1), qp_2p_slice=(16 + (step_i % 8), 1),
                            cores_6p=1, cores_2p=1,
                        )
            plans.append(p)

        # 4.5 倾斜 All2All (50% 热点向卡0) + 双层 Victim（卡6->卡7 框内 FM Victim，卡14->卡22 跨框 Clos Victim）
        if rank_size >= 32:
            p = PlanBuilder(
                name=f"s4_{bk.lower()}_skew50_victim_p32",
                stage="stage4", pattern="skew50_dual_victim",
                backend=bk, rank_size=rank_size, card_class_tag="MIX",
                pacing="ALIGNED_BURST",
                use_shared_qp=1 if bk.startswith("URMA") else 0,
                qp_6p=16 if bk.startswith("URMA") else 0,
                qp_2p=8 if bk.startswith("URMA") else 0,
                warmup_rounds=10, measured_rounds=40, window_rounds=1,
            )
            victim_ranks = {6, 7, 14, 22}
            main_ranks = [r for r in range(32) if r not in victim_ranks]
            for s in main_ranks:
                if s != 0:
                    p.add_clos_split_flow(
                        s, 0, 2 * 1024 * 1024, (3, 1),
                        qp_6p_slice=(s % 16, 1), qp_2p_slice=(16 + (s % 8), 1),
                        cores_6p=1, cores_2p=1, role=ROLE_MAIN,
                    )
                peer = main_ranks[(main_ranks.index(s) + 1) % len(main_ranks)]
                if peer != 0 and peer != s:
                    p.add_clos_split_flow(
                        s, peer, 2 * 1024 * 1024, (3, 1),
                        qp_6p_slice=((s + 1) % 16, 1), qp_2p_slice=(16 + ((s + 1) % 8), 1),
                        cores_6p=1, cores_2p=1, role=ROLE_MAIN,
                    )
            # 两条独立 Victim 探测流
            p.add_flow(6, 7, 4 * 1024 * 1024, core_count=2, qp_begin=0, qp_count=2,
                       plane=PLANE_FM, role=ROLE_VICTIM)
            p.add_clos_split_flow(
                14, 22, 4 * 1024 * 1024, (3, 1),
                qp_6p_slice=(0, 4), qp_2p_slice=(16, 2), cores_6p=2, cores_2p=1, role=ROLE_VICTIM,
            )
            plans.append(p)
    return plans


def generate_stage5(backends: List[str], rank_size: int) -> List[PlanBuilder]:
    """Stage 5：二维临界边界精扫（数据量对数梯度 4KB ~ 16MB，单批突发 vs 持续流）。"""
    plans: List[PlanBuilder] = []
    scale = min(16, rank_size)
    if scale < 8:
        return plans
    for bk in backends:
        for msg_kb in (4, 16, 64, 256, 1024, 4096, 16384):
            for pacing, win in (("ALIGNED_BURST", 1), ("CONTINUOUS", 10)):
                p = PlanBuilder(
                    name=f"s5_{bk.lower()}_p{scale}_{msg_kb}k_{pacing.lower()}",
                    stage="stage5", pattern=f"2d_scan_p{scale}_{msg_kb}k",
                    backend=bk, rank_size=rank_size, card_class_tag="MIX",
                    pacing=pacing,
                    use_shared_qp=1 if bk.startswith("URMA") else 0,
                    qp_6p=16 if bk.startswith("URMA") else 0,
                    qp_2p=8 if bk.startswith("URMA") else 0,
                    warmup_rounds=10, measured_rounds=40 if win == 1 else 60, window_rounds=win,
                )
                # 偶数框 <-> 奇数框错配跨框流，覆盖对数包长
                for s in range(scale):
                    d = (s + 8) % scale if scale >= 16 else (s + 1) % scale
                    p.add_clos_split_flow(
                        s, d, msg_kb * 1024, (3, 1),
                        qp_6p_slice=(0, 4), qp_2p_slice=(16, 2), cores_6p=2, cores_2p=1,
                    )
                plans.append(p)
    return plans


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate TileXR A5 Pod UnionsBench traffic plans")
    parser.add_argument("--stage", default="all", choices=["stage0", "stage1", "stage2", "stage3", "stage4", "stage5", "all"])
    parser.add_argument("--backend", default="BOTH", choices=["MEM", "URMA", "BOTH"])
    parser.add_argument("--rank-size", type=int, default=128)
    parser.add_argument("--out-dir", default="plans")
    args = parser.parse_args()

    backends = ["MEM_WRITE", "URMA_PUT"] if args.backend == "BOTH" else [BACKEND_MAP[args.backend]]
    generators = {
        "stage0": generate_stage0,
        "stage1": generate_stage1,
        "stage2": generate_stage2,
        "stage3": generate_stage3,
        "stage4": generate_stage4,
        "stage5": generate_stage5,
    }
    selected = list(generators.keys()) if args.stage == "all" else [args.stage]

    manifest = []
    for st in selected:
        for pb in generators[st](backends, args.rank_size):
            manifest.append(pb.write(os.path.join(args.out_dir, st)))

    os.makedirs(args.out_dir, exist_ok=True)
    manifest_path = os.path.join(args.out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(manifest, fp, indent=2, ensure_ascii=False)

    print(f"[OK] Generated {len(manifest)} plans under {args.out_dir} (manifest: {manifest_path})")


if __name__ == "__main__":
    main()

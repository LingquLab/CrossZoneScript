"""为固定基线生成独立的32核MEM测试源码；不改SDK、URMA和原始工作目录。"""
import hashlib
from pathlib import Path

BASE_REVISION = '589a3af5ca92d774a29097f712854b68c88f1afd'
BASE_HASHES = {
    'host/plan.cpp': '940a047c0527837d22f30781c22eca70b7e82994d59654e2cbdf45c3752a1b4e',
    'host/main.cpp': '1b5dbd00a3ed60753a2c74c53612118b76691293e85a6ae82d6ce2574f80f01a',
    'device/bench.cpp': 'a584b88ecc7c46cba465e98464bf13a9b0b021241ac27720c564395f811c40ad',
}

MEMORY_PLAN = '''    if (c.IsMeshMixed() || c.meshMem) {
        constexpr uint32_t workers = 32;
        std::vector<QpPlan> memoryQueues;
        for (uint32_t i = 0; i < workers; ++i) {
            QpPlan q{i, false, {}};
            q.memory = true;
            q.core = i;
            memoryQueues.push_back(std::move(q));
        }
        uint32_t nextWorker = 0;
        auto appendMemory = [&](const Packet &p) {
            // 按行轮转，避免按peer分桶只用到8核；源、目标与字节范围保持不变。
            for (uint32_t row = 0; row < p.count; ++row) {
                auto part = p;
                part.localRow += row;
                part.remoteRow += row;
                part.count = 1;
                memoryQueues[nextWorker++ % workers].packets.push_back(part);
            }
        };
        for (auto &queue : result.queues) {
            std::vector<Packet> urma;
            for (const auto &p : queue.packets) {
                if (c.meshMem && (c.allTraffic || queue.fullmesh)) {
                    appendMemory(p);
                } else if (c.meshMemPct != 0) {
                    const uint64_t ordinal = uint64_t(rank) * result.maxLocalRows + p.localRow;
                    const bool useMem = (ordinal + 1) * c.meshMemPct / 100 != ordinal * c.meshMemPct / 100;
                    if (useMem) appendMemory(p);
                    else urma.push_back(p);
                } else if (c.meshPacketBytes != 0) {
                    const uint32_t rowBytes = c.RowBytes(false);
                    const uint32_t prefix = rowBytes / c.meshPacketBytes * c.meshPacketBytes;
                    for (uint32_t offset = 0; offset < prefix; offset += c.meshPacketBytes) {
                        auto part = p;
                        part.byteOffset = offset;
                        part.bytes = c.meshPacketBytes;
                        urma.push_back(part);
                    }
                    if (prefix < rowBytes) {
                        auto tail = p;
                        tail.byteOffset = prefix;
                        tail.bytes = rowBytes - prefix;
                        appendMemory(tail);
                    }
                } else {
                    urma.push_back(p);
                }
            }
            queue.packets = std::move(urma);
        }
        result.queues.insert(result.queues.end(), memoryQueues.begin(), memoryQueues.end());
    }
'''

MEMORY_LOOP = '''            // 循环槽仅在复用时等待MTE3，允许下一行MTE2与前一行MTE3重叠。
            // 与TileXR Memory Dispatch相同：槽内有序、槽间流水、阶段结束排空。
            for (uint32_t slot = 0; slot < kMemSlots; ++slot) {
                SetFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(slot));
            }
            for (uint32_t i = 0; i < q.memCount; ++i) {
                const TEventID eventId = static_cast<TEventID>(i % kMemSlots);
                auto buffer = temp[(i % kMemSlots) * kMemSlotWords];
                GlobalTensor<uint32_t> src, dst;
                src.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(tasks[i].src));
                dst.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(tasks[i].dst));
                WaitFlag<HardEvent::MTE3_MTE2>(eventId);
                DataCopy(buffer, src, tasks[i].bytes / sizeof(uint32_t));
                SetFlag<HardEvent::MTE2_MTE3>(eventId);
                WaitFlag<HardEvent::MTE2_MTE3>(eventId);
                DataCopy(dst, buffer, tasks[i].bytes / sizeof(uint32_t));
                SetFlag<HardEvent::MTE3_MTE2>(eventId);
            }
            for (uint32_t slot = 0; slot < kMemSlots; ++slot) {
                WaitFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(slot));
            }
            Sync<HardEvent::MTE3_S>();'''


def baseline_bytes(data, expected, name):
    # Windows导出的CRLF与Git里的LF代表同一源码；其他字节差异仍拒绝。
    normal = data.replace(b'\r\n', b'\n')
    assert hashlib.sha256(normal).hexdigest() == expected, 'BASE_SOURCE_CHANGED: ' + name
    return normal


def transform(bench):
    bench = Path(bench)
    texts = {}
    for name, expected in BASE_HASHES.items():
        data = baseline_bytes((bench / name).read_bytes(), expected, name)
        texts[name] = data.decode()
    plan = texts['host/plan.cpp']
    first = plan.index('    if (c.IsMeshMixed() || (c.allTraffic && c.meshMem)) {')
    last = plan.index('    // 分流后重新统计阶段边界', first)
    texts['host/plan.cpp'] = plan[:first] + MEMORY_PLAN + plan[last:]
    main = texts['host/main.cpp']
    old = 'return queue.packets.empty();'
    assert main.count(old) == 2
    texts['host/main.cpp'] = main.replace(old, 'return queue.packets.empty() && !queue.memory;')
    device = texts['device/bench.cpp']
    first = device.index('            for (uint32_t i = 0; i < q.memCount; ++i) {')
    last = device.index('            Sync<HardEvent::MTE3_S>();', first) + len('            Sync<HardEvent::MTE3_S>();')
    device = device[:first] + MEMORY_LOOP + device[last:]
    old = '    pipe.InitBuffer(scratch, 11 * 1024);'
    assert device.count(old) == 1
    device = device.replace(old, '    constexpr uint32_t kMemSlots = 8;\n'
                            '    constexpr uint32_t kMemSlotWords = 11 * 1024 / sizeof(uint32_t);\n'
                            '    pipe.InitBuffer(scratch, kMemSlots * kMemSlotWords * sizeof(uint32_t));')
    texts['device/bench.cpp'] = device
    return texts


def apply(bench):
    texts = transform(bench)
    for name, text in texts.items():
        (Path(bench) / name).write_text(text)
    return {name: hashlib.sha256(text.encode()).hexdigest() for name, text in texts.items()}


def select_case(config):
    path = config['mesh_transport']
    return path == 'mem' or path == 'all_mem' or path.startswith('all_mixed') or path.startswith('all_tail')

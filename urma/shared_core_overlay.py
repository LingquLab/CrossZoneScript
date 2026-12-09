"""在固定基线上生成共核比例分流候选；URMA和MEM任务配对给原来的同一个worker。"""
import hashlib
from pathlib import Path
from mem32_overlay import BASE_REVISION,MEMORY_PLAN,baseline_bytes,transform as split_transform

SHARED_PLAN = '''    {
        // 原URMA队列与MEM队列一一配对；MEM任务保持原owner，不再另加32个worker。
        std::vector<QpPlan> memoryQueues;
        for (const auto &queue : result.queues) {
            QpPlan memory{queue.qp, queue.fullmesh, {}};
            memory.memory = true;
            memoryQueues.push_back(std::move(memory));
        }
        for (size_t qi = 0; qi < result.queues.size(); ++qi) {
            auto &queue = result.queues[qi];
            auto &memory = memoryQueues[qi];
            std::vector<Packet> urma;
            for (const auto &p : queue.packets) {
                bool useMem = c.meshMem && (c.allTraffic || queue.fullmesh);
                if (c.meshMemPct != 0) {
                    const uint64_t ordinal = uint64_t(rank) * result.maxLocalRows + p.localRow;
                    useMem = (ordinal + 1) * c.meshMemPct / 100 != ordinal * c.meshMemPct / 100;
                }
                // 本候选只测试整行比例分流；不把字节尾部分流混入共核比较。
                (useMem ? memory.packets : urma).push_back(p);
            }
            queue.packets = std::move(urma);
        }
        result.queues.insert(result.queues.end(), memoryQueues.begin(), memoryQueues.end());
    }
'''

SHARED_PHASE = '''        const auto &q = table[phase];
        const auto &memory = table[GetBlockNum() * Phases + phase];
        const auto *tasks = reinterpret_cast<const __gm__ MeshTask *>(columns + memory.memOffset);
        if (memory.memCount != 0) {
            for (uint32_t slot = 0; slot < kMemSlots; ++slot) {
                SetFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(slot));
            }
        }
        const auto *batchTable = reinterpret_cast<const __gm__ Batch *>(batches) + q.firstBatch;
        uint32_t batch = 0, mem = 0;
        while (batch < q.batches || mem < memory.memCount) {
            // 先提交一批URMA；网络引擎传输期间，同核执行至多8条MEM任务。
            if (batch < q.batches) {
                SubmitBatch<Opcode, Simt, Single, Capture, Stride, BuildOnly>(q, batchTable[batch++],
                    columns, capture, rowBytes, data, output);
            }
            const uint32_t end = mem + kMemSlots < memory.memCount ? mem + kMemSlots : memory.memCount;
            for (; mem < end; ++mem) {
                const TEventID eventId = static_cast<TEventID>(mem % kMemSlots);
                auto buffer = temp[(mem % kMemSlots) * kMemSlotWords];
                GlobalTensor<uint32_t> src, dst;
                src.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(tasks[mem].src));
                dst.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(tasks[mem].dst));
                WaitFlag<HardEvent::MTE3_MTE2>(eventId);
                DataCopy(buffer, src, tasks[mem].bytes / sizeof(uint32_t));
                SetFlag<HardEvent::MTE2_MTE3>(eventId);
                WaitFlag<HardEvent::MTE2_MTE3>(eventId);
                DataCopy(dst, buffer, tasks[mem].bytes / sizeof(uint32_t));
                SetFlag<HardEvent::MTE3_MTE2>(eventId);
            }
        }
        if (memory.memCount != 0) {
            for (uint32_t slot = 0; slot < kMemSlots; ++slot) {
                WaitFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(slot));
            }
            Sync<HardEvent::MTE3_S>();
        }
        // 不在每批提交后等CQ；全部任务发出后再收齐本worker的URMA完成通知。
        if constexpr (!BuildOnly) {
            if (q.cqeCount != 0) Drain<Capture>(q, diagnostics);
        }
'''


def once(text,old,new):
    assert text.count(old)==1,'SHARED_OVERLAY_LAYOUT_CHANGED: '+old[:80]
    return text.replace(old,new)


def transform(bench):
    bench=Path(bench);texts=split_transform(bench)
    texts['host/plan.cpp']=once(texts['host/plan.cpp'],MEMORY_PLAN,SHARED_PLAN)
    main=texts['host/main.cpp']
    old='return queue.packets.empty() && !queue.memory;'
    assert main.count(old)==2
    main=main.replace(old,'return false; /* 保留空队列以维持URMA/MEM配对索引。 */')
    main=once(main,'o.config.multiJetty ? kCores : plan.queues.size(),','o.config.multiJetty ? kCores : plan.queues.size() / 2,')
    main=once(main,'c.spec.config.multiJetty ? kCores : c.plan.queues.size(),','c.spec.config.multiJetty ? kCores : c.plan.queues.size() / 2,')
    main=once(main,'return !q.memory && (!cfg.meshMem || !q.fullmesh);','return !q.memory && !q.packets.empty() && (!cfg.meshMem || !q.fullmesh);')
    texts['host/main.cpp']=main
    device=texts['device/bench.cpp']
    start=device.index('        const auto &q = table[phase];',device.index('__aicore__ inline void Run(GM_ADDR'))
    end=device.index('\n    }\n}\n\ntemplate <uint32_t Opcode>',start)
    texts['device/bench.cpp']=device[:start]+SHARED_PHASE+device[end:]
    for name in ('host/runtime.cpp','host/round.cpp'):
        expected={'host/runtime.cpp':'2ed97564f907f9e807a5a0e83f686576dd2950c0ec784fc9d17d72b4f0241cab',
                  'host/round.cpp':'e2536a85c6d4194e7cc96982cb867115ef776d608f08d5ef8ef910043bada31c'}
        texts[name]=baseline_bytes((bench/name).read_bytes(),expected[name],name).decode()
    texts['host/runtime.cpp']=once(texts['host/runtime.cpp'],'        if (plan.memory) {','        if (plan.memory || plan.packets.empty()) {')
    texts['host/round.cpp']=once(texts['host/round.cpp'],
        '        const uint32_t packetCount = endPacket - firstPacket;\n',
        '        const uint32_t packetCount = endPacket - firstPacket;\n'
        '        if (packetCount == 0) { result.queues.push_back(Queue{}); continue; }\n')
    return texts


def apply(bench):
    texts=transform(bench)
    for name,text in texts.items():(Path(bench)/name).write_text(text)
    return {name:hashlib.sha256(text.encode()).hexdigest() for name,text in texts.items()}

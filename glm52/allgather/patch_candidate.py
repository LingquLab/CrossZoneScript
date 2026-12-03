"""Apply the dedicated AllGather variant to a private original-source copy only."""
import hashlib,json,re
from pathlib import Path

EXPECTED={
 'opbase_test/aiv_urma_tilexr_main.cpp':'6559abbb00f75101f32021a0ad1a8a6ae44065cf199f617c686434870dc76806',
 'opbase_test/write_bw_kernel.cpp':'0345b0cfd812d0b91467bb9fd6fb8a85ff08916b420dfb2e9b24df482c5d7305',
 'opbase_test/alltoall_simt.h':'8f789226020ac5265dddc16569735868aa1d560fefafe843749ad8f20121621c',
 'common/config.cpp':'a3b3d46bcdb88f95ebce4226898971ea59645fd4db9b9815b9d838cc46e305fc'}

def function(text,name):
    match=re.search(r'\b'+re.escape(name)+r'\s*\(([^{};]*)\)\s*\{',text,re.S)
    assert match,'Function not found: '+name
    level=1;index=match.end()
    while level:
        assert index<len(text)
        if text[index]=='{':level+=1
        elif text[index]=='}':level-=1
        index+=1
    return match,index

def replace_once(text,old,new):
    assert text.count(old)==1,'Expected one exact anchor: '+old[:90]
    return text.replace(old,new,1)

def substitute_once(text,pattern,new):
    result,count=re.subn(pattern,new,text,flags=re.S)
    assert count==1,'Expected one structural anchor: '+pattern[:90]
    return result

VALIDATE_BODY=r'''
    (void)peerRanks; (void)wqeNum; (void)qpCount; (void)wqesPerSlot;
    if (!fullmeshEnabled || localRankSize <= 0 || rankSize < 2 || rank < 0 ||
        rank >= rankSize || sourceSpanPerPeer == 0U ||
        sourceSpanPerPeer != destinationSpanPerPeer ||
        sourceWqeStride != wqeBytes || destinationWqeStride != wqeBytes) {
        std::cerr << "[rank " << rank << "] invalid AllGather validation layout" << std::endl;
        return false;
    }
    const size_t dataBase = static_cast<size_t>(TileXRAllToAll::kControlBytes);
    const size_t txAddressSpan = sourceSpanPerPeer;
    if (destinationSpanPerPeer > std::numeric_limits<size_t>::max() / static_cast<size_t>(rankSize)) return false;
    const size_t rxAddressSpan = destinationSpanPerPeer * static_cast<size_t>(rankSize);
    if (txAddressSpan > std::numeric_limits<size_t>::max() - rxAddressSpan ||
        dataBase + 3U * kGuardBytes > std::numeric_limits<size_t>::max() - txAddressSpan - rxAddressSpan) return false;
    const size_t middleGuardOffset = dataBase + kGuardBytes + txAddressSpan;
    const size_t rxOffset = middleGuardOffset + kGuardBytes;
    std::vector<uint8_t> region(dataBase + 3U * kGuardBytes + txAddressSpan + rxAddressSpan);
    if (!CheckAcl(rank, "aclrtMemcpy AllGather region D2H", aclrtMemcpy(
            region.data(), region.size(), regionDev, region.size(), ACL_MEMCPY_DEVICE_TO_HOST))) return false;
    for (size_t i = 0U; i < kGuardBytes; ++i) {
        if (region[dataBase + i] != kPrefixGuard ||
            region[middleGuardOffset + i] != kMiddleGuard ||
            region[rxOffset + rxAddressSpan + i] != kSuffixGuard) {
            std::cerr << "[rank " << rank << "] AllGather guard mismatch at " << i << std::endl;
            return false;
        }
    }
    for (size_t i = 0U; i < txAddressSpan; ++i) {
        const uint8_t expected = PatternByte(rank, i) ^ static_cast<uint8_t>(payloadEpoch);
        if (region[dataBase + kGuardBytes + i] != expected) {
            std::cerr << "[rank " << rank << "] AllGather input modified at " << i << std::endl;
            return false;
        }
    }
    for (int source = 0; source < rankSize; ++source) {
        for (size_t i = 0U; i < destinationSpanPerPeer; ++i) {
            const uint8_t expected = PatternByte(source, i) ^ static_cast<uint8_t>(payloadEpoch);
            if (region[rxOffset + static_cast<size_t>(source) * destinationSpanPerPeer + i] != expected) {
                std::cerr << "[rank " << rank << "] AllGather output mismatch source="
                          << source << " offset=" << i << std::endl;
                return false;
            }
        }
    }
    return true;
'''

def patch(root,resources):
    root=Path(root);resources=Path(resources)
    assert any(re.fullmatch(r'allgather-source-[0-9]+', part) for part in root.parts),'Never edit original or system sources'
    contents={name:(root/name).read_text() for name in EXPECTED}
    for name,digest in EXPECTED.items():
        assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest,'Candidate is not pristine: '+name
    main=contents['opbase_test/aiv_urma_tilexr_main.cpp']
    field=re.search(r'options\.(\w+)\s*=\s*parsed\.fullmeshEnabled\s*;',main)
    assert field,'Cannot identify the existing Fullmesh Host option'
    fullmesh='options.'+field.group(1)
    main='#include "allgather_host_layout.h"\n'+main
    m,end=function(main,'CalculateMemoryLayout')
    layout_body='''
    if (IsWriteBwAllToAllOperator(options)) {
        if (!FULLMESH || options.rankSize < 2 || options.roundsPerLaunch == 0U ||
            options.sourceWqeStride != options.bytes ||
            options.destinationWqeStride != options.bytes || options.wqesPerSlot != 1U ||
            !TileXRAllGather::CalculateLayout(options.bytes, WqesPerBatch(options),
                static_cast<uint32_t>(options.rankSize),
                TileXRAllToAll::kControlBytes + 3U * kGuardBytes, layout)) {
            error = "AllGather requires Fullmesh, contiguous nonzero input, rounds >= 1 and a bounded layout";
            return false;
        }
        return true;
    }
'''.replace('FULLMESH',fullmesh)
    main=main[:m.end()]+layout_body+main[m.end():]
    m,end=function(main,'ValidateAllToAllRegion')
    main=main[:m.end()]+VALIDATE_BODY+main[end-1:]
    main=main.replace('"write_bw_alltoall"','"write_bw_allgather"').replace('tilexr_udma_write_bw_alltoall','tilexr_udma_write_bw_allgather').replace('alltoall_batched_write_bw','allgather_batched_write_bw')
    contents['opbase_test/aiv_urma_tilexr_main.cpp']=main
    contents['common/config.cpp']=contents['common/config.cpp'].replace('write_bw_alltoall','write_bw_allgather')
    simt=contents['opbase_test/alltoall_simt.h']
    simt=substitute_once(simt,r'const uint32_t sourceSlot\s*=\s*fullmeshEnabled\s*\?[^;]+;',
        'const uint32_t sourceSlot = static_cast<uint32_t>(args->rank);')
    simt=substitute_once(simt,r'sge->va\s*=\s*reinterpret_cast<uint64_t>\(base\)\s*\+\s*localOffset\s*\+[^;]+;',
        'sge->va = reinterpret_cast<uint64_t>(base) + localOffset + offset;')
    contents['opbase_test/alltoall_simt.h']=simt
    kernel=contents['opbase_test/write_bw_kernel.cpp']
    kernel=replace_once(kernel,'#include "alltoall_rounds.h"','#include "alltoall_rounds.h"\n#include "allgather_payload.h"')
    kernel=replace_once(kernel,'__aicore__ inline void TileXRAllToAllOneRound(',
        '#include "allgather_self_copy.h"\n\n__aicore__ inline void TileXRAllToAllOneRound(')
    kernel=substitute_once(kernel,r'const uint64_t peerLocalOffset\s*=\s*localOffset\s*\+[^;]+;',
        'const uint64_t peerLocalOffset = localOffset + static_cast<uint64_t>(closWqeStart) * bytes;')
    kernel=substitute_once(kernel,r'const uint64_t peerRemoteOffset\s*=\s*remoteOffset\s*\+[^;]+;',
        'const uint64_t peerRemoteOffset = remoteOffset + static_cast<uint64_t>(args->rank) * destinationBytesPerPeer + static_cast<uint64_t>(closWqeStart) * bytes;')
    anchor='    if (block >= fullmeshCount && destinationsPerJetty > 1U) {'
    copy='''    // Existing local/rank pre-transfer barriers have published all input writes.
    if (block == 0U) {
        AscendC::Simt::VF_CALL<TileXRAllGatherSelfCopy>(
            AscendC::Simt::Dim3{32U, 1U, 1U}, base, localOffset, remoteOffset,
            bytes * wqeNum, static_cast<uint32_t>(args->rank));
        AscendC::PipeBarrier<PIPE_ALL>();
    }
'''
    kernel=replace_once(kernel,anchor,copy+anchor)
    # Wrap every measured round, including real self copy and pre-transfer barriers.
    m,end=function(kernel,'TileXRAllToAllOneRound')
    parameters=m.group(1);names=[re.search(r'(\w+)\s*$',value.strip()).group(1) for value in parameters.split(',')]
    call=', '.join(names)
    wrapper='''
__aicore__ inline void TileXRAllGatherOneRound(PARAMETERS)
{
    const uint64_t gatherStart = AscendC::GetSystemCycle();
    TileXRAllToAllOneRound(ARGUMENTS);
    const uint64_t gatherEnd = AscendC::GetSystemCycle();
    const uint32_t block = AscendC::GetBlockIdx();
    auto row = reinterpret_cast<__gm__ uint32_t*>(statusGM) + block * 16U;
    if (row[0] == 0U && row[1] == 0U && row[15] == 0U && gatherEnd > gatherStart) {
        const uint64_t posted = static_cast<uint64_t>(row[13]) |
            (static_cast<uint64_t>(row[14]) << 32U);
        TileXRStoreWriteBwStatus(row, row[0], row[1], static_cast<int32_t>(row[2]),
            row[3], gatherEnd - gatherStart, gatherStart, gatherEnd, posted);
    }
}
'''.replace('PARAMETERS',parameters).replace('ARGUMENTS',call)
    kernel=kernel[:end]+wrapper+kernel[end:].replace('TileXRAllToAllOneRound(', 'TileXRAllGatherOneRound(')
    kernel=kernel.replace('TileXRAllToAllRoundPayload<','TileXRAllGatherRoundPayload<').replace('tilexr_udma_write_bw_alltoall','tilexr_udma_write_bw_allgather')
    contents['opbase_test/write_bw_kernel.cpp']=kernel
    for name,text in contents.items():(root/name).write_text(text)
    for name in ('allgather_payload.h','allgather_host_layout.h','allgather_self_copy.h'):
        (root/'opbase_test'/name).write_bytes((resources/name).read_bytes())
    # Confirm that both transfer paths use one TX input and rank-indexed RX slots.
    assert 'sge->va = reinterpret_cast<uint64_t>(base) + localOffset + offset;' in simt
    assert 'static_cast<uint64_t>(args->rank) * destinationBytesPerPeer' in kernel
    assert kernel.count('TileXRAllGatherSelfCopy>')==1
    assert kernel.index('#include "allgather_self_copy.h"') < kernel.index('TileXRAllGatherSelfCopy>')
    assert 'TileXRAllGatherRoundPayload<true>' in kernel and 'TileXRAllGatherRoundPayload<false>' in kernel
    result={'status':'PATCHED','fullmesh_host_option':field.group(1),'kernel_symbol':'tilexr_udma_write_bw_allgather','public_operator':'write_bw_allgather','timing_scope':'device counters including pre-transfer barriers, communication and real self copy; excludes per-round data preparation/validation','modified_files':{name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in contents},'resource_files':{name:hashlib.sha256((root/'opbase_test'/name).read_bytes()).hexdigest() for name in ('allgather_payload.h','allgather_host_layout.h','allgather_self_copy.h')}}
    return result

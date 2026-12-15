from pathlib import Path
import statistics,json,traceback
p=Path(__file__).with_name('k2h02.py')
s=p.read_text().split('def main():')[0].replace('host-03c3c3ffH01','host-4c6669aeH02').replace("if label=='H01'", "if label=='H02'")
extra="""    case='alltoall_full_32p_'+size+'_npu.json'
    assert 'alltoall_full_32p_1gib_rank_npu.json' in s
    s=s.replace('alltoall_full_32p_1gib_rank_npu.json',case)
    s=s.replace('33554432',str(peer)).replace('1073741824',str(peer*32))
    print('case',size,'bytes_per_rank',peer*32,flush=True)
"""
s=s.replace('    if quick:',extra+'    if quick:')
exec(compile(s,str(p),'exec'))
def scoped(s):
    a=s.index('    // A synchronous native baseline:',s.index('int LaunchA5FullAllToAll('))
    b=s.index('    auto *workspace',a)
    return s[:a]+'''    // 同尺寸的 32P Full 只有在上轮所有 rank 确认完成后才能复用预填模板。
    // 首次调用、尺寸变化和其他规模仍在改写共享工作区前确认全组就绪。
    const bool prewarmRequired = runtime->fullBytesPerPeer != bytes;
    const bool reuse32 = ranks == 32U && !prewarmRequired;
    int localStatus = aclrtSynchronizeStream(stream) == ACL_SUCCESS ?
        TILEXR_SUCCESS : TILEXR_ERROR_MKIRT;
    if (!reuse32) {
        ret = TileXRCommAgreeInternalStatus(comm, localStatus);
        if (ret != TILEXR_SUCCESS) return ret;
        if (prewarmRequired) {
            runtime->fullBytesPerPeer = 0U;
            localStatus = PrepareFullPrefill(*runtime, rank, ranks, layout, NativeFullClosSplit(ranks, bytes));
        }
        ret = TileXRCommAgreeInternalStatus(comm, localStatus);
        if (ret != TILEXR_SUCCESS) return ret;
    }
    // 稳态各 rank 一起推进 magic，启动前再汇总流同步、序号和本地状态区清零的错误。
    int64_t magic = 0;
    ret = TileXRCommNextMagic(comm, &magic);
    if (localStatus == TILEXR_SUCCESS) {
        localStatus = ret != TILEXR_SUCCESS ? ret :
            (magic <= 0 || magic > (INT32_MAX - 2) / 3 ? TILEXR_ERROR_INTERNAL : TILEXR_SUCCESS);
    }
'''+s[b:]

def main():
    global size,peer
    print('final',tag,flush=True)
    src=scoped(init())
    assert sha(src.encode())=='8339349e1dbd25b49d8785c7a749247ad4baf4c650d9eecd112eef5846686f3d'
    deploy('Final',src)
    for idx,(size,peer) in enumerate([('512b_peer',512),('512k_rank',16384),('4m_rank',131072),('16m_rank',524288)]):
        run('Final',idx)
    size,peer='1gib_rank',33554432
    scores={'B':[],'Final':[]}
    for n,label in enumerate(['B','Final','Final','B','B','Final','Final','B','B','Final'],4):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
    print('paired gain pct',[round(100*(b/a-1),2) for a,b in zip(scores['B'],scores['Final'])])
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

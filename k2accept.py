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
def main():
    global size,peer
    print('acceptance',tag,flush=True)
    for i in range(4):
        for folder in ['tilexr/install-off','host-4c6669aeH02']:
            assert base.encode() in call(i,'sha256sum '+root+'/'+folder+'/'+kernel)
        assert b'd24857f835022ed4bac7b978e6ae589f7eda6faf210c6cb13356304cbc545c05' in call(i,'sha256sum '+root+'/host-4c6669aeH02/lib/'+lib)
    for idx,(size,peer) in enumerate([('512b_peer',512),('512k_rank',16384),('4m_rank',131072),('16m_rank',524288)]):
        run('H02',idx)
    size,peer='1gib_rank',33554432
    scores={'B':[],'H02':[]}
    for n,label in enumerate(['B','H02','H02','B','B','H02','H02','B','B','H02'],4):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
    print('paired gain pct',[round(100*(b/a-1),2) for a,b in zip(scores['B'],scores['H02'])])
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

from pathlib import Path
import traceback
p=Path(__file__).with_name('k2device.py')
s=p.read_text().split('def prepare(')[0].replace("else tag+label","else 'host-e10bdeb6S2N2'")
exec(compile(s,str(p),'exec'))
hashes['S2N2']='93b6b05823d022fd3e358abde0a0ba7f81be4e302aaadd5b884505db0b597fb3'
try:
    print('experiment',tag,flush=True)
    for i in range(4):
        for folder,digest in [('host-4c6669aeH02','d24857f835022ed4bac7b978e6ae589f7eda6faf210c6cb13356304cbc545c05'),('host-e10bdeb6S2N2','46d2be068463fd7089c2f91669a45c729772fce6899b9267aa51f08a2bfcb992')]:
            assert digest.encode() in call(i,'sha256sum '+root+'/'+folder+'/lib/'+lib)
        cpus=call(i,"python3 -c 'import os; print(len(os.sched_getaffinity(0)))'")
        print('node',i,'available CPUs',int(cpus.splitlines()[-1]))
    scores={'H02':[],'S2N2':[]}
    for n,label in enumerate(['H02','S2N2','S2N2','H02','H02','S2N2','S2N2','H02','H02','S2N2']):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
    print('paired gain pct',[round(100*(b/a-1),2) for a,b in zip(scores['H02'],scores['S2N2'])])
except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

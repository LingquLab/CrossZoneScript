from whcombined import w,measure,statistics,json
from concurrent.futures import ThreadPoolExecutor
ref='host-2f9260aaFinal'
candidate='host-60633326Interleave'
digest='6c21a3ddbdddc342655584b4627d00153be883350602b67efcc7e7107491ff6e'
def verify(i):
    path=w.root+'/'+candidate+'/lib/libtile-comm.so'
    assert digest.encode() in w.call(i,'sha256sum '+path)
def main():
    print('paired',w.cache.name,flush=True)
    with ThreadPoolExecutor(4) as pool:list(pool.map(verify,range(4)))
    scores={'R':[],'I':[]}
    for k in 'IRRIIRRI':
        scores[k].append(measure(candidate if k=='I' else ref))
        (w.cache/'scores.json').write_text(json.dumps(scores))
    for label,f in [('first',lambda x:x[0]),('last4',lambda x:statistics.median(x[-4:]))]:
        gains=[100*(f(i)/f(r)-1) for i,r in zip(scores['I'],scores['R'])]
        print(label,'medians',{k:statistics.median(map(f,v)) for k,v in scores.items()},'paired',gains,'median',statistics.median(gains))
if __name__=='__main__':main()

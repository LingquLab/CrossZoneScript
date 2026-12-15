from whresume import w, ready, json, statistics
print('paired',w.cache.name,flush=True)
if not ready():raise SystemExit('busy')
for k,folder,digest in [('Ref','host-2f9260aaFinal','fe8c38e4d0e80c1b523a7eb302fbd0bd67458ce352bbbc2e13f8c7e12ab6ece2'),('Offset',w.tag+'Offset','67f7d807229626a74dd3219119f5c5b86a1ae65e80c81baba41a289ee44114ed')]:
    for i in range(4):
        for rel,h in [(w.kernel,w.hashes[k]),('lib/'+w.lib,digest)]:
            assert h.encode() in w.call(i,'sha256sum '+w.root+'/'+folder+'/'+rel)
scores={'Ref':[],'Offset':[]}
for n,k in enumerate(['Ref','Offset','Offset','Ref']*3):
    if n and not ready():raise SystemExit('busy')
    scores[k].append(w.run(k,n))
    (w.cache/'scores.json').write_text(json.dumps(scores))
gains=[100*(o/r-1) for o,r in zip(scores['Offset'],scores['Ref'])]
print('median',{k:statistics.median(v) for k,v in scores.items()},'gains',gains,'median_gain',statistics.median(gains))

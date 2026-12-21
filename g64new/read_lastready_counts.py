"""Read original retained JSON and recount summary scopes; no SSH or NPU work."""
from settings import load_request,evidence_dir
import json,hashlib,re
args,config=load_request();e=evidence_dir(config)
label=args['label'];assert re.fullmatch('[A-Za-z0-9_.-]+',label)
source=e/(label+'-lastready-full.json');raw=source.read_bytes()
digest=hashlib.sha256(raw).hexdigest()
assert digest=='a5fa81547f5bb292d831a0f65ce59e41e2f9b169320d6158647e084b9c1e510d'
data=json.loads(raw);captures={row['iteration']:row for row in data['summary']['captures']}
pairs={row['iteration']:row for row in data['pairs']};assert set(captures)==set(pairs)==set(range(4))
rows=[]
for i in range(4):
    all_rows=pairs[i]['last_ready_pairable'];g3_rows=[row for row in all_rows if row['group']==3]
    all_late=sum(row['delta_quiet_end_ns']>0 for row in all_rows)
    g3_late=sum(row['delta_quiet_end_ns']>0 for row in g3_rows)
    for name,selected,late in [('last_ready_all_pairable',all_rows,all_late),('last_ready_g3',g3_rows,g3_late)]:
        summary=captures[i][name]
        assert summary['pairs']==len(selected) and summary['primary_quiet_later_count']==late
        assert 0<=late<=len(selected) and abs(summary['primary_quiet_later_fraction']-late/len(selected))<1e-15
    rows.append(dict(iteration=i,all_last_ready=dict(primary_later=all_late,pairs=len(all_rows)),
        last_ready_g3=dict(primary_later=g3_late,pairs=len(g3_rows))))
assert rows[2]['all_last_ready']==dict(primary_later=64,pairs=64)
assert rows[2]['last_ready_g3']==dict(primary_later=61,pairs=61)
print(json.dumps(dict(label=label,original_artifact_sha256=digest,counts_recounted_from_original_pairs=rows,
    source_fields=['summary.captures[*].last_ready_all_pairable','summary.captures[*].last_ready_g3'],
    scope='Original full JSON hash unchanged; per-pair recount matches original summary. Offline file reads only, no SSH, NPU task or original evidence writes.')),flush=True)

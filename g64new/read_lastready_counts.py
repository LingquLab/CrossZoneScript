"""Read original retained JSON and recount summary scopes; no SSH or NPU work."""
from settings import load_request,evidence_dir
import json,hashlib,re
args,config=load_request();e=evidence_dir(config)
label=args['label'];assert re.fullmatch('[A-Za-z0-9_.-]+',label)
def lineending_evidence(raw,expected):
    normalized=raw.replace(b'\r\n',b'\n')
    raw_hash=hashlib.sha256(raw).hexdigest();lf_hash=hashlib.sha256(normalized).hexdigest()
    crlf=raw.count(b'\r\n');bare_cr=raw.count(b'\r')-crlf
    mode='raw_exact' if raw_hash==expected else 'crlf_export_equivalent' if crlf>0 and bare_cr==0 and lf_hash==expected else 'mismatch'
    return dict(raw_sha256=raw_hash,lf_normalized_sha256=lf_hash,expected_utf8_payload_sha256=expected,
        raw_bytes=len(raw),crlf_count=crlf,bare_cr_count=bare_cr,bare_lf_count=raw.count(b'\n')-crlf,match_mode=mode)
source=e/(label+'-lastready-full.json');raw=source.read_bytes()
hashes=lineending_evidence(raw,'a5fa81547f5bb292d831a0f65ce59e41e2f9b169320d6158647e084b9c1e510d')
print(json.dumps(dict(label=label,byte_identity_diagnosis=hashes)),flush=True)
assert hashes['match_mode']!='mismatch','neither raw bytes nor strict CRLF-to-LF export bytes match; stop without changing evidence'
assert json.loads(raw)==json.loads(raw.replace(b'\r\n',b'\n'))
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
print(json.dumps(dict(label=label,byte_identity=hashes,counts_recounted_from_original_pairs=rows,
    source_fields=['summary.captures[*].last_ready_all_pairable','summary.captures[*].last_ready_g3'],
    scope='Original file left untouched. Raw file bytes and exported UTF-8 payload identities are reported separately. Only strict CRLF-to-LF equivalence may reconcile their hashes; no arbitrary canonicalization or evidence rewrite. Per-pair recount matches original summary. Offline file reads only, no SSH or NPU task.')),flush=True)

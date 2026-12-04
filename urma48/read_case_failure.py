#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""只读提取首用例各 rank 的退出标记和错误摘要，日志原文保留在测试节点。"""
import json
import logging
from pathlib import Path
import sys
from deploy_run import connect_recovery, remote
from prepare import ROOT, REMOTE, REVISION

CASE = 'clos_fullmesh-bs256-read-simt-k1-db16-qp16_8-expert_peer-direct-sq0'


def main():
    logging.disable(logging.CRITICAL)
    prior=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0,str(prior/'urma-bench'/'ssh-deps'))
    report={'revision':REVISION,'case_index':1,'nodes':[]}
    for node in range(8):
        row={'node':node}
        try:
            with connect_recovery(node,[]) as client:
                code=r'''import json,re
from pathlib import Path
root=Path(REMOTE)
d=root/'results'/CASE
rows=[]
for rank in range(NODE*8,(NODE+1)*8):
    p=d/f'rank{rank}.log'
    if not p.is_file():
        rows.append({'rank':rank,'missing':True})
        continue
    with p.open('rb') as f:
        raw=f.read(131072)
    text=raw.decode('utf-8',errors='replace')
    failures=[s for s in text.splitlines() if s.startswith('FAIL ')]
    selected=failures[:1]
    if not selected:
        selected=[s for s in text.splitlines() if re.search(r'error while loading|Traceback|Error:|error:|\[ERROR\]',s)][:1]
    safe=[]
    for s in selected:
        if re.search(r'password|passwd|authorization|bearer|api[_-]?key|secret|credential',s,re.I):
            safe.append('[withheld sensitive field]')
        else:
            safe.append(''.join(c for c in s if c.isprintable())[:320])
    rows.append({'rank':rank,'log_bytes':p.stat().st_size,'head_truncated':p.stat().st_size>len(raw),
                 'failure':safe,'samples_in_head':text.count('URMA_SAMPLE '),
                 'ledger_in_head':'URMA_LEDGER ' in text,'pass_in_head':f'PASS rank={rank} ' in text})
node_result=json.loads((d/f'node{NODE}.json').read_text()) if (d/f'node{NODE}.json').is_file() else {}
groups={}
for row in rows:
    key=json.dumps(row.get('failure',[]),ensure_ascii=False)
    groups.setdefault(key,[]).append(row['rank'])
print(json.dumps({'node':NODE,'rank_exits':node_result.get('exit'),
    'errors':[{'ranks':ranks,'message':json.loads(key)} for key,ranks in groups.items()],
    'ranks_with_samples':[r['rank'] for r in rows if r.get('samples_in_head',0)],
    'ranks_with_ledger':[r['rank'] for r in rows if r.get('ledger_in_head')],
    'missing_logs':[r['rank'] for r in rows if r.get('missing')],
    'pass_ranks':[r['rank'] for r in rows if r.get('pass_in_head')],
    'truncated_logs':[r['rank'] for r in rows if r.get('head_truncated')]}))
'''.replace('REMOTE',repr(REMOTE)).replace('CASE',repr(CASE)).replace('NODE',str(node))
                row=remote(client,code,30)
        except Exception as exc:
            row['collection_error']=type(exc).__name__
        report['nodes'].append(row)
    (ROOT/'case01-failure-evidence.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
    return 0 if all('collection_error' not in row for row in report['nodes']) else 2


if __name__=='__main__':
    raise SystemExit(main())

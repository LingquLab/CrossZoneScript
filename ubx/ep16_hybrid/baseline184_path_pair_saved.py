"""Recover per-case outcomes from the failed pair's green-local logs; perform no SSH or tests."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

SESSION='85a94db2-3a94-40ae-9a34-715a35632a19'
TASK='ep16-baseline184-bs512-path-warm-control'


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={}
    cwd=Path.cwd().resolve()
    roots=[p for p in (cwd,*cwd.parents) if p.name==SESSION and (p/'runs').is_dir()]
    assert len(roots)==1
    root=roots[0]
    def locate(name):
        candidates=[root/name,root/'runs'/TASK/'1/execution'/name]
        found=[p for p in candidates if p.is_file()]
        return max(found,key=lambda p:p.stat().st_mtime) if found else None
    partial=locate('ep16-baseline184-path-warm-partial.json')
    assert partial and partial.stat().st_size<128000,'saved per-case output unavailable'
    cases=json.loads(partial.read_text())
    result={'saved_only':True,'ssh_requests_made':0,'npu_work_launched':False,
            'partial_sha256':hashlib.sha256(partial.read_bytes()).hexdigest(),'cases':[],'logs':[]}
    for row in cases:
        warm=row.get('path_warmup')
        if warm:
            summary={name:warm.get(name) for name in ('enabled','successful_paths','elapsed_ms','control_delay_ms','actual_delay_ms','scope')}
            for phase in ('before','after'):
                summary[phase+'_state_counts']=dict(Counter('/'.join(state) for item in warm.get(phase,[]) for state in item['states']))
            row['path_warmup']=summary
        row.pop('provenance',None)
        result['cases'].append(row)
    names=['ep16-baseline184-timeout-18-attempt11.green.log',
           'ep16-baseline184-timeout-18-attempt12.green.log',
           'ep16-baseline-bs512-ccfe746-184-12.green.log']
    for name in names:
        path=locate(name);row={'name':name,'exists':path is not None}
        if path:
            text=path.read_bytes()[-32000:].decode(errors='replace')
            row['errors']=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[:700] for line in text.splitlines()
                           if re.search(r'Error|failed|occupied|idle|launched|Permission|Assertion',line,re.I)][-5:]
        result['logs'].append(row)
    output=json.dumps(result,separators=(',',':'));assert len(output.encode())<20000
    print(output)


if __name__=='__main__':main()

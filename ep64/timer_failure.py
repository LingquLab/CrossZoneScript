"""Print the failed timer case and bounded device diagnostics from the saved run."""
import json
import shlex

import resume as bench

PROBE = r'''
import json, re, shutil, sys
from collections import Counter
from pathlib import Path

case = Path(sys.argv[1])
path = case / 'worker.log'
stages = []
hints = []
pcs = Counter()
seen = set()
for line in path.open(errors='replace'):
    for text in re.findall(r'\[\s*\d+/\d+\][^\r\n]*?tokens=\s*\d+|MegaMoE (?:local|peer|AIV|SIMT)[^\r\n]{0,180}?(?:timeout|rank=)[^\r\n]{0,145}|(?:exception info:|Error Message:|The error from device|errorStr:|error string:|reason:)[^\r\n]{0,190}|Assertion[^\r\n]{0,145}|(?:File "[^"]+/tests/test_mega_moe.py", line \d+, in \w+)|(?:RuntimeError|OSError|MemoryError):[^\r\n]{0,160}', line, re.I):
        text = re.sub(r'0x[0-9a-f]{8,}', '0x...', text.strip(), flags=re.I)
        if re.search(r'password|secret|token_value|://[^/ ]+@', text, re.I):
            continue
        if text.startswith('['):
            if text not in stages:
                stages.append(text)
        elif text not in seen and len(hints) < 16:
            hints.append(text)
            seen.add(text)
    for a,b in re.findall(r'pc start:\s*0x([0-9a-f]+),\s*current:\s*0x([0-9a-f]+)',line,re.I):
        pcs[hex(int(b,16)-int(a,16))]+=1
counts={}
for folder in sorted(case.glob('case*_bs*_shared1')):
    counts[folder.name]=sum(1 for _ in folder.glob('rank*_timer.csv*'))
print(json.dumps({'case_starts':stages[-3:], 'completed_rank_csv':counts,'signals':hints,'pc_offsets':pcs.most_common(4),
                  'free_MiB':shutil.disk_usage(case).free//2**20},ensure_ascii=True))
'''

if __name__ == "__main__":
    case=bench.run_output + "/timer-mte0"
    bench.client=bench.connect()
    try:
        def read(i):
            command=shlex.join([bench.cfg["python"],"-c",PROBE,case])
            rc,raw=bench.run_node(i,bench.docker(command),45)
            if rc:
                return {"node":i,"probe_rc":rc}
            return {"node":i,**json.loads(raw.strip().splitlines()[-1])}
        rows=bench.many(read)
        assert all("signals" in row for row in rows)
        print(json.dumps({"representatives":rows[:2],"other_nodes":[
              {k:row[k] for k in ("node","case_starts","completed_rank_csv","free_MiB")} for row in rows[2:]]}))
    finally:
        bench.client.close()

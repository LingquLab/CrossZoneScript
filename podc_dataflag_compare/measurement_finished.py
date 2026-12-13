from constants import COMMITS
import json,math

def finished(rows,node,branch,bs):
    return len(rows)==8 and {r.get('rank') for r in rows}==set(range(node*8,(node+1)*8)) and all(
        r.get('pass_') and r.get('stage')=='complete' and r.get('commit')==COMMITS[branch]
        and r.get('branch')==branch and r.get('bs')==bs and r.get('world')==64
        and r.get('output_verified_after_measurement') and r.get('verified_aligned_launches')==106
        and len(r.get('durations_us',[]))==50 and len(r.get('clock_samples',[]))==50
        and all(math.isfinite(v) and v>0 for v in r['durations_us'])
        and r.get('correctness',{}).get('mte_reference')=='PASS' for r in rows)

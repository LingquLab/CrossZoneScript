"""Recognize verified measurement completion before supervising process teardown."""
import json,math,sys
from pathlib import Path

def finished(folder,node,branch,bs):
 try:
  for rank in range(node*8,(node+1)*8):
   row=json.loads((folder/('rank'+format(rank,'04d')+'.json')).read_text())
   if not (row.get('pass_') and row.get('stage')=='complete' and row.get('rank')==rank
           and row.get('branch')==branch and row.get('bs')==bs
           and row.get('commit')=={'a':'6ed077d7fc75c46ca328fd1b08f9997caa4ca719','b':'2141ad22746e8f73b91269f172560acaf24e73aa'}.get(branch)
           and row.get('output_verified_after_measurement') and row.get('verified_aligned_launches')==106
           and len(row.get('durations_us',[]))==50 and len(row.get('clock_samples',[]))==50
           and all(math.isfinite(v) and v>0 for v in row['durations_us'])
           and row.get('correctness',{}).get('mte_reference')=='PASS'):
    return False
 except (OSError,ValueError,TypeError):return False
 return True

def main():
 run_id,node,branch,bs=sys.argv[1:]
 assert all(c.isalnum() or c in '-_' for c in run_id) and 0<=int(node)<8
 print(json.dumps(dict(measurement_finished=finished(Path(__file__).parent/'results'/run_id,int(node),branch,int(bs)))))

if __name__=='__main__':main()

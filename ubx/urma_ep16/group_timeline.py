"""Read saved rank1 group2 and paired-rank first-hop timelines without hardware work."""
import argparse,collections,hashlib,json
from pathlib import Path
from clos_analysis import summary

CASES=(('9cc750a','26fe661614e8b96b13488adbe0671aee2e212745c9a33b4534185bf8f65bd7f1'),
       ('a0fc15e','e38080ca4a39b49deadc95da3ce59a1697954ee74fae93c09288c31d297f6af5'))

def producer_timing(events,rank,core):
 dispatch=[event for event in events if event.get('ph')=='X' and event['name']=='Dispatch']
 assert len(dispatch)==1
 start=dispatch[0]['ts']
 issues=sorted([event for event in events if event.get('ph')=='X' and event['name']=='send_issue'],key=lambda event:event['ts'])
 waits=[event for event in events if event.get('ph')=='X' and event['name']=='send_completion_wait']
 return {'rank':rank,'core':core,'dispatch_start_clock_us':round(start,3),
         'issue_count':len(issues),'last_issue_end_us':round(max(event['ts']+event['dur'] for event in issues)-start,3) if issues else None,
         'last_issue_end_clock_us':round(max(event['ts']+event['dur'] for event in issues),3) if issues else None,
         'nda_wait_start_us':round(waits[0]['ts']-start,3) if waits else None,
         'last_issues_token_start_duration':[[event.get('args',{}).get('token'),round(event['ts']-start,3),round(event['dur'],3)] for event in issues[-6:]]}

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');parser.parse_args()
 output=[]
 for revision,digest in CASES:
  path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/revision/'bs512-urma-nda32p5-attempt2.last.trace.json'
  data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
  by_core=collections.defaultdict(list)
  for event in json.loads(data)['traceEvents']:
   if event.get('pid') in (1,3) and isinstance(event.get('tid'),int) and 6<=event['tid']<12:
    by_core[event['pid'],event['tid']].append(event)
  owners=[summary(by_core[1,core],1,core,True) for core in (6,7)]
  upstream=summary(by_core[3,9],3,9,True)
  producers=[producer_timing(by_core[rank,core],rank,core) for rank in (1,3) for core in range(6,12)]
  output.append({'revision':revision,'trace_sha_verified':True,'rank1_clos_owners':owners,
                 'rank3_xor2_first_hop_owner':upstream,'producer_issue_timing':producers})
 print(json.dumps({'cases':output},separators=(',',':')))

if __name__=='__main__':main()

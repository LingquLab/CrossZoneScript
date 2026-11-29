"""Read saved queue state after a failed dispatch; no kernel or test launch."""
import argparse
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION, claim_owner
from ssh_login import ssh_options


REMOTE = r'''
import collections,json,pathlib,sys
root=pathlib.Path(sys.argv[1]); rows=[]; hist=collections.Counter(); first=None; worker=''
for directory in sorted(root.glob('results/dispatch-deepep-rdma-bs32-02-host*/rank*')):
 path=directory/'failure-flags.json'
 if path.exists():
  data=json.loads(path.read_text()); rows.append(data)
  for q in data.get('sender_qps',[]):
   hist[(q.get('state_copy_error'),q.get('error'),q.get('syndrome'))]+=1
   if first is None and (q.get('state_copy_error') or q.get('error')):
    first={'rank':directory.name,'aiv':q.get('aiv'),'copy':q.get('state_copy_error'),
     'error':q.get('error'),'syndrome':q.get('syndrome'),'producer':q.get('producer'),
     'completed':q.get('completed'),'cq':q.get('cq_consumer')}
 log=directory/'worker.log'
 if not worker and log.exists():
  lines=log.read_text(errors='replace').splitlines()
  selected=[line for line in lines if 'completion:' in line or line.startswith('ERROR')]
  if selected:worker=selected[-1][-80:]
print(json.dumps({'snapshots':len(rows),'hist':[[list(k),v] for k,v in hist.most_common(2)],
 'first_bad':first,'worker':worker}))
'''


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
    ownership = claim_owner('dispatch')
    result = {'owns': ownership['owns']}
    if ownership['owns']:
        index = args.get('host', 0)
        host = ['90.90.93.86', '90.90.93.83'][index]
        completed = subprocess.run(
            ['ssh', *ssh_options(), 'root@' + host, 'python3', '-',
             '/root/deepep-rdma-' + REVISION[:12]],
            input=REMOTE.encode(), capture_output=True, timeout=40)
        assert completed.returncode == 0, 'Saved snapshot read failed; no launch attempted'
        result.update(json.loads(completed.stdout))
        pathlib.Path('ep32-fixed-snapshot-host' + str(index) + '.json').write_text(json.dumps(result))
    output = json.dumps(result, separators=(',', ':'), ensure_ascii=True)
    assert len(output.encode()) <= 400
    print(output)

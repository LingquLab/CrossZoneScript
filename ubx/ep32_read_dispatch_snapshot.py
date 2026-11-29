"""Read saved queue state after a failed dispatch; no kernel or test launch."""
import argparse
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION, claim_owner
from ssh_login import is_selected_green, ssh_options


REMOTE = r'''
import collections,json,pathlib,sys
root=pathlib.Path(sys.argv[1]); rows=[]; hist=collections.Counter(); first=None; worker=''
part=sys.argv[2]; packet=int(sys.argv[3]); wire=None; sample=None; wire_state=None
for directory in sorted(root.glob('results/dispatch-deepep-rdma-bs32-*-host*/rank*')):
 path=directory/'failure-flags.json'
 if path.exists():
  data=json.loads(path.read_text()); rows.append(data)
  for q in data.get('sender_qps',[]):
   hist[(q.get('state_copy_error'),q.get('error'),q.get('syndrome'))]+=1
   if first is None and (q.get('state_copy_error') or q.get('error')):
    first={'rank':directory.name,'aiv':q.get('aiv'),'copy':q.get('state_copy_error'),
     'error':q.get('error'),'syndrome':q.get('syndrome'),'producer':q.get('producer'),
     'completed':q.get('completed'),'cq':q.get('cq_consumer')}
   if sample is None and q.get('queue')=='sender':
    sample=[q.get(k) for k in ['producer','completed','cq_consumer','pending_wrs']]
   if wire is None and q.get('queue')=='sender' and q.get('producer') and q.get('wire'):
    wire=q['wire']; wire_state=[q.get(k) for k in ['producer','completed','cq_consumer','pending_wrs','error']]
 log=directory/'worker.log'
 if not worker and log.exists():
  lines=log.read_text(errors='replace').splitlines()
  selected=[line for line in lines if 'completion:' in line or line.startswith('ERROR')]
  if selected:worker=selected[-1][-80:]
result={'snapshots':len(rows),'hist':[[list(k),v] for k,v in hist.most_common(2)],
 'first_bad':first,'sample':sample,'worker':worker}
if part in ('wire','values','inputs'):
 result={'wire_found':wire is not None}
 if wire is not None:
  result['copies']=[wire['cq_copy_error'],wire['sq_copy_error']]
  if not any(result['copies']):
   cq=wire['cq_words']; sq=wire['sq_words']
   def be(value): return int.from_bytes(value.to_bytes(4,'little'),'big')
   offset=packet*32
   word=lambda index:be(sq[offset+index])
   count=(word(0)&255)//2
   result['cq']={'op':cq[1]>>27,'syndrome':cq[7]&255,'wr':cq[7]>>16,'qpn_ok':(cq[0]&0xfffff)==wire['qpn']}
   result['sges']=count
   if 1<=count<=4:
    lengths=[]; flags=[]; bounds=[]; keys=[]
    for index in range(count):
     pos=12+index*4; address=(word(pos)<<32)|word(pos+1); size=word(pos+2); key=word(pos+3)
     lengths.append(size); flags.append(key>>30)
     bounds.append(wire['local_base']<=address and address+size<=wire['local_base']+wire['local_bytes'])
     keys.append((key&0x3fffffff)==(wire['local_key']&0x3fffffff))
    address=(word(8)<<32)|word(9)
    result.update({'packet':packet,'owner':word(0)>>24,'msn':(word(0)>>12)&3,
     'signaled':bool(word(4)&(1<<29)),'bytes':word(5),'length_ok':sum(lengths)==word(5),
     'local_ok':all(bounds),'keys_ok':all(keys),'lkey_high':wire['local_key']>>30,'sge_flags':flags,
     'remote_ok':wire['remote_base']<=address and address+word(5)<=wire['remote_base']+wire['remote_bytes'],
     'rkey_ok':word(10)==wire['remote_key']})
    if part=='values':
     source=(word(12)<<32)|word(13)
     result={'cq_op':cq[1]>>27,'rkey':[word(10),wire['remote_key']],
      'sge_key':[word(15)&0x3fffffff,wire['local_key']&0x3fffffff],
      'va_hi':[word(12),wire['local_base']>>32,word(8),wire['remote_base']>>32],
      'va_delta':[source-wire['local_base'],address-wire['remote_base']],
      'rkey_native_ok':sq[offset+10]==wire['remote_key']}
    if part=='inputs':
     loaded=wire.get('loaded_keys',0)
     result={'capture_error':wire.get('capture_copy_error'),
      'view_local_ok':wire.get('loaded_local')==wire['local_base'],
      'view_lkey_ok':loaded>>32==wire['local_key'],
      'view_rkey_ok':loaded&0xffffffff==wire['remote_key'],
      'encoded_lkey_matches_view':word(15)&0x3fffffff==(loaded>>32)&0x3fffffff,
      'encoded_rkey_matches_view':word(10)==loaded&0xffffffff,
      'encoded_local_hi_matches_view':word(12)==wire.get('loaded_local',0)>>32,
      'cq_op':cq[1]>>27,'syndrome':cq[7]&255,'queue_state':wire_state}
print(json.dumps(result))
'''


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
    result = {'selected': is_selected_green()}
    if result['selected']:
        ownership = claim_owner('snapshot')
        assert ownership['owns'], 'Selected computer does not own this candidate'
        index = args.get('host', 0)
        host = ['90.90.93.86', '90.90.93.83'][index]
        completed = subprocess.run(
            ['ssh', *ssh_options(), 'root@' + host, 'python3', '-',
             '/root/deepep-rdma-' + REVISION[:12], args.get('part', 'queues'), str(args.get('packet', 0))],
            input=REMOTE.encode(), capture_output=True, timeout=40)
        assert completed.returncode == 0, 'Saved snapshot read failed; no launch attempted'
        result.update(json.loads(completed.stdout))
        if result.get('wire_found') is False:
            errors = []
            for host_index in range(2):
                path = pathlib.Path('ep32-case-bs32-' + str(host_index) + '-ssh.log')
                lines = path.read_text(errors='replace').splitlines() if path.exists() else []
                selected = [line for line in lines if line.startswith(('AssertionError:', 'RuntimeError:', 'OSError:'))]
                errors.append((selected[-1] if selected else 'No exception line')[:70])
            result['startup_errors'] = errors
        saved = ('ep32-' + REVISION[:12] + '-snapshot-host' + str(index) + '-' +
                 args.get('part', 'queues') + '-' + str(args.get('packet', 0)) + '.json')
        pathlib.Path(saved).write_text(json.dumps(result))
    output = json.dumps(result, separators=(',', ':'), ensure_ascii=True)
    assert len(output.encode()) <= 400
    print(output)

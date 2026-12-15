"""Read the ten retained cleanup/calibration attempts; never clean or launch anything."""
import argparse
import json
from pathlib import Path
import re
import runpy

QUERY=r'''import json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);out={'read_only':True,'root':str(root),'cleanup':[],'calibration':[]}
for name in ('build-status.txt','build-revision','build-mode'):
 p=root/name
 if p.is_file():out[name]=p.read_text().strip()
for attempt in range(1,11):
 trial='trial'+str(51200+attempt);p=root.parent/('operator-full-'+root.name.rsplit('-',1)[1]+'-'+trial+'-release.json')
 if p.is_file():
  data=json.loads(p.read_text());item={k:data.get(k) for k in ('phase','ready','error','configuration_changed','signals')}
  item['trial']=trial
  for key in ('before','after'):
   snap=data.get(key) or {};item[key]={'npu_busy':snap.get('npu_busy'),'process_count':len(snap.get('processes',{})),
    'resource_owner_entries':snap.get('resource_owner_entries'),'handle_holder_count':len(snap.get('device_handles',{}))}
  out['cleanup'].append(item)
 folder=root/('operator-full-'+trial+'-clock')/'clock-calibration'
 if not folder.is_dir():continue
 item={'trial':trial,'models':len(list(folder.glob('local*.model'))),'logs':[]}
 for path in sorted(folder.glob('*.log')):
  lines=path.read_text(errors='replace').splitlines()
  hits=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[-260:] for s in lines if re.search(r'error|fail|timeout|exception|invalid|denied|deadline',s,re.I)]
  if hits:item['logs'].append({'name':path.name,'errors':list(dict.fromkeys(hits[:1]+hits[-1:]))})
 out['calibration'].append(item)
value=json.dumps(out,separators=(',',':'));assert len(value.encode())<20000
print(value)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args=={'host':'root@90.90.93.79','revision':'d595cca85ba84b5d059a04284f4d56f12d5d2946'}
    directory=Path('operator-full-d595cca85ba8-ssh-recovery1')
    log=directory/'operator-full-clock-calibration.green.log'
    local={'read_only':True,'calibration_log_found':log.is_file()}
    if log.is_file():
        lines=log.read_text(encoding='utf-8',errors='replace').splitlines()
        local['calibration_errors']=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[-260:] for s in lines if re.search(r'Error|failed|deadline',s)][-4:]
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-','/root/ubx-ep16-urma-d595cca85ba8'],QUERY.encode(),timeout=90)
    Path('operator-full-prerequisite-failures.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'retained prerequisite evidence query failed; no workload launched'
    out={'local':local,'server':json.loads(result.stdout)}
    value=json.dumps(out,separators=(',',':'));assert len(value.encode())<24000
    print(value)


if __name__=='__main__':main()

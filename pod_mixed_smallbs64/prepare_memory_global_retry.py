"""Enable all C64 using existing shared tmpfs; retain original artifacts and deadline."""
import itertools
import json
from pathlib import Path
import prepare_global_retry_20261215 as setup
import runtime_files
from prepare import jump
import inspect_retry_capacity

cfg=setup.cfg
cfg.ROOT='/dev/shm/pr43-m128-global128-20261215-948612e9'
pool=['7.248.102.'+str(n) for n in range(57,65)]
cfg.GROUPS={'A32':['7.248.102.'+str(n) for n in range(53,57)],'B32':['7.248.102.'+str(n) for n in range(65,69)],
 **{'C32-'+('-'.join(h.rsplit('.',1)[1] for h in hosts)):list(hosts) for hosts in itertools.combinations(pool,4)}}
cfg.HOSTS=list(dict.fromkeys(h for hosts in cfg.GROUPS.values() for h in hosts))
cfg.PORTS={h:2222 if h.endswith('.53') else 22 for h in cfg.HOSTS}
cfg.CONTAINERS={h:'deepep_test' if h in pool else 'openeuler-vllm-ascend-26.3.0.B063' if h in cfg.GROUPS['B32'] else 'deepep_test_zzy' for h in cfg.HOSTS}
setup.prepare.TARGET_HOSTS=cfg.HOSTS
setup.prepare.WORK=Path(str(setup.PREVIOUS_WORK)+'-memory-global128')
setup.prepare.DEADLINE_ROOT=setup.PREVIOUS_ROOT
original_files=setup.files
def files():
 result=original_files()
 checker=(Path(__file__).parent.parent/'green_pods/status_payload/scripts/check_npu_status.py').read_text()
 assert "REMOTE_PROBE = r'''set -u\n" in checker
 result['check_global128.py']=checker.replace("REMOTE_PROBE = r'''set -u\n","REMOTE_PROBE = r'''set -u\nexport TMPDIR=/dev/shm\n",1)
 return result
runtime_files.files=files

def main():
 work=setup.prepare.WORK;work.mkdir(parents=True,exist_ok=True)
 memory=json.loads((setup.PREVIOUS_WORK/'global-memory-capacity.json').read_text(encoding='utf-8'))
 assert len(memory['nodes'])==2
 for row in memory['nodes']:
  assert row['container']['cached_artifacts_exist'] and row['container']['cache_entries']==8
  for kind in ['host','container']:
   fs=next(f for f in row[kind]['filesystems'] if f['path']=='/dev/shm')
   assert fs['mount_types']==['tmpfs'] and fs['available_bytes']>512*1024*1024
 assert all(r['host']['filesystems'][-1]['device']==r['container']['filesystems'][-1]['device'] for r in memory['nodes'])
 result=jump(inspect_retry_capacity.source(['7.248.102.58','7.248.102.64']),70)
 (work/'low-disk-cpu-inventory.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 if any(r.get('query_failed') for r in result['nodes']):
  print(json.dumps(dict(stage='low_disk_cpu_inventory_failed',pass_=False,test_started=False,evidence=result)))
  return 1
 chosen={r['host']:r for r in result['nodes']}
 data=json.loads((setup.PREVIOUS_WORK/'environment-inventory.json').read_text(encoding='utf-8'))
 data['nodes']=[r for r in data['nodes'] if r['host'] not in chosen]+list(chosen.values())
 (work/'environment-inventory.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
 (work/'environment-inventory-b32.json').write_bytes((setup.PREVIOUS_WORK/'environment-inventory-b32.json').read_bytes())
 return setup.prepare.main()

if __name__=='__main__':raise SystemExit(main())

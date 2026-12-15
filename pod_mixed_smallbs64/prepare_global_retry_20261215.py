"""Prepare all feasible whole-host placements offline alongside the existing waiter."""
import itertools
import json
from pathlib import Path
import resume_retry_20261215 as previous
import runtime_files
from prepare import jump

cfg=previous.cfg
PREVIOUS_ROOT=cfg.ROOT
PREVIOUS_WORK=previous.WORK
cfg.ROOT=PREVIOUS_ROOT+'-global128'
pool=['7.248.102.'+str(n) for n in [57,59,60,61,62,63]]
cfg.GROUPS={'A32':['7.248.102.'+str(n) for n in range(53,57)],'B32':['7.248.102.'+str(n) for n in range(65,69)],
    **{'C32-'+('-'.join(h.rsplit('.',1)[1] for h in hosts)):list(hosts) for hosts in itertools.combinations(pool,4)}}
cfg.HOSTS=list(dict.fromkeys(h for group in cfg.GROUPS.values() for h in group))
cfg.PORTS={h:2222 if h.endswith('.53') else 22 for h in cfg.HOSTS}
cfg.CONTAINERS={h:'deepep_test' if h in pool else 'openeuler-vllm-ascend-26.3.0.B063' if h in cfg.GROUPS['B32'] else 'deepep_test_zzy' for h in cfg.HOSTS}
prepare=previous.retry.prepare
prepare.WORK=Path(str(PREVIOUS_WORK)+'-global128');prepare.TARGET_HOSTS=cfg.HOSTS
prepare.DEADLINE_ROOT=PREVIOUS_ROOT
original_files=runtime_files.files
def files():
    result=original_files()
    environments=json.loads((Path(__file__).parent.parent/'green_pods/status_payload/all-pods-env-list.json').read_text())['environments']
    result['global_occupancy.py']=(Path(__file__).parent/'global_occupancy.py').read_text().replace('ALL_ENVIRONMENTS_VALUE',repr(environments))
    return result
runtime_files.files=files

def main():
    prepare.WORK.mkdir(parents=True,exist_ok=True)
    for name in ['environment-inventory.json','environment-inventory-b32.json']:
        (prepare.WORK/name).write_bytes((PREVIOUS_WORK/name).read_bytes())
    return prepare.main()

if __name__=='__main__':raise SystemExit(main())

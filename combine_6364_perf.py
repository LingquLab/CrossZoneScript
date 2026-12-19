"""Reuse the validated baseline procedure on the newly prepared .63/.64 pair."""
from pathlib import Path
import json
import sys
import combine_deploy_ep16 as deploy

def main():
    prepared=json.loads(Path('combine-6364-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS'
    assert prepared['revision']=='a0ae998d494ceef96c6bc11d3d936213361f64cf'
    assert prepared['hosts']==['7.248.102.63','7.248.102.64']
    assert all(item['environment_ready'] and item['same_sdk_as_6162'] for item in prepared['metadata'])
    preflight={'ready':True,'hosts':prepared['metadata'],'revision':prepared['revision']}
    Path('combine-6364-perf-preflight.json').write_text(json.dumps(preflight,indent=2),encoding='utf-8')
    deploy.HOSTS=('7.248.102.63','7.248.102.64')
    source=Path(__file__).with_name('combine_ep16_perf.py').read_text(encoding='utf-8')
    replacements={
        '/home/cyj/DeepGEMM-Ascend-combine-30734fba0783':'/home/cyj/DeepGEMM-Ascend-combine-a0ae998d494c',
        '30734fba0783ca100ed870a3d8d99407ce8a6bc3':prepared['revision'],
        '7.248.102.61':'7.248.102.63',
        '29823':'29833',
        '29822':'29832',
        'combine-ep16-perf-preflight.json':'combine-6364-perf-preflight.json',
        'combine-ep16-performance-summary.json':'combine-6364-performance-summary.json',
        'combine-ep16-bs256-perf-':'combine-6364-bs256-perf-',
    }
    for old,new in replacements.items():
        assert old in source,old
        source=source.replace(old,new)
    namespace={'__name__':'combine_6364_baseline','__file__':__file__}
    exec(compile(source,'<validated-pair-baseline>','exec'),namespace)
    return namespace['main']()

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)

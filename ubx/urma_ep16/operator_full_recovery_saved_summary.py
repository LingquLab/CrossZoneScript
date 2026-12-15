"""Read bounded local receipts for the ABI5 SSH recovery; no connection or workload."""
import argparse
import json
from pathlib import Path
import re


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args=={'revision':'d595cca85ba84b5d059a04284f4d56f12d5d2946'}
    prefix=args['revision'][:12];label='operator-full-assist-detail-'+prefix
    result={'read_only':True,'device_run':False,'revision':args['revision'],'journals':[],'logs':[]}
    directories=[Path('.'),Path('operator-full-'+prefix+'-ssh-recovery1')]
    for directory in directories:
        journal=directory/(label+'.green.json')
        if journal.is_file():
            data=json.loads(journal.read_text(encoding='utf-8'))
            item={k:data.get(k) for k in ('phase','passed','attempts_completed','successful_trial','attempts','trace_export','timing')}
            item['directory']=str(directory);result['journals'].append(item)
        paths=[directory/('urma-ep16-stage-79-'+prefix+'.log'),directory/(label+'-build.green.log')]
        if directory!=Path('.'):
            paths.extend(sorted(directory.glob(label+'-trial*.green.log'))[-2:])
        for path in paths:
            if not path.is_file():continue
            lines=path.read_text(encoding='utf-8',errors='replace').splitlines()
            hits=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[-300:] for s in lines if re.search(
                r'Permission denied|Connection|Host key|Could not resolve|error:|fatal:|AssertionError|RuntimeError|failed|FAIL',s,re.I)]
            result['logs'].append({'name':str(path),'bytes':path.stat().st_size,'diagnostics':hits[-5:]})
    probe=Path('operator-full-'+prefix+'-stage-recovery-probe.green.log')
    if probe.is_file():
        raw=probe.read_text(encoding='utf-8',errors='replace')
        try:result['ssh_probe']=json.loads(raw)
        except json.JSONDecodeError:
            result['ssh_probe']={'authentication_failed':'permission denied' in raw.lower(),'bytes':probe.stat().st_size}
    value=json.dumps(result,separators=(',',':'));assert len(value.encode())<17000
    print(value)


if __name__=='__main__':main()

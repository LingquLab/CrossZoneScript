"""Read local follow-up receipts and remote trial51211 evidence; no cleanup or workload."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['revision']=='d595cca85ba84b5d059a04284f4d56f12d5d2946'
    trial=args['trial'];assert trial in ('trial51211','trial51212')
    followup=int(trial[-2:])-10
    folder=Path(__file__).resolve().parent;work=Path('operator-full-d595cca85ba8-followup'+str(followup)).resolve()
    assert work.is_dir();os.chdir(work)
    journal=Path('operator-full-assist-detail-d595cca85ba8.green.json')
    data=json.loads(journal.read_text(encoding='utf-8'))
    local={k:data.get(k) for k in ('phase','passed','attempts','successful_trial','trace_export','timing')}
    local['logs']=[]
    for name in ('operator-full-idle.green.json','operator-full-post-clock-idle.green.json'):
        path=Path(name)
        if path.is_file():
            record=json.loads(path.read_text(encoding='utf-8'))
            local[name]={k:record.get(k) for k in ('status','summary','checked_at')}
    local['gate_cleanup']=[]
    for path in sorted(Path('.').glob('operator-full-d595cca85ba8-'+trial+'-operator-full-*-release.green.log')):
        try:record=json.loads(path.read_text(encoding='utf-8'))
        except json.JSONDecodeError:continue
        local['gate_cleanup'].append({'name':path.name,**{k:record.get(k) for k in ('ready','phase','signals','error')}})
    for name in ('operator-full-clock-calibration.green.log','operator-full-d595cca85ba8-'+trial+'-post-clock-release.green.log',
                 'operator-full-assist-detail-d595cca85ba8-'+trial+'.green.log'):
        path=Path(name)
        if not path.is_file():continue
        text=path.read_text(encoding='utf-8',errors='replace')
        if 'post-clock-release' in name:
            try:
                record=json.loads(text);local['post_clock_cleanup']={k:record.get(k) for k in ('ready','phase','signals','error')}
            except json.JSONDecodeError:pass
        lines=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[-260:] for s in text.splitlines() if re.search(r'Error|failed|deadline|clock_calibrated',s)]
        local['logs'].append({'name':name,'errors':lines[-3:]})
    print(json.dumps({'read_only':True,'local':local},separators=(',',':')),flush=True)
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    invoke(folder/'operator_full_attempt_read.py',args,'followup-read.args.json')


if __name__=='__main__':main()

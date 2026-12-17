"""Resume the paused fresh matrix, retaining completed rows and using new run IDs."""
import argparse
import json
from pathlib import Path
import sys
import time


def build(here):
    import fresh_run
    text=fresh_run.build(here)
    old="assert not (root/'combine-slice-fresh-20261217-full.json').exists(),'SPLIT_ALREADY_STARTED_INSPECT_STATE'"
    assert text.count(old)==1
    text=text.replace(old,"assert (root/'combine-slice-fresh-20261217-full.json').exists()")
    old="report=resumed if resuming else dict(state='STARTING',results=[],completed_keys=[],failed_jobs=[],attempts=[],all_finished_owned_remaining_zero=True)"
    assert text.count(old)==1
    text=text.replace(old,"report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text())\n    report['historical_failed_jobs']=report.get('historical_failed_jobs',[])+report['failed_jobs']\n    report['failed_jobs']=[]")
    text=text.replace("'combine-slice-fresh-20261217-audit'","'combine-slice-fresh-20261217-resume1-audit'")
    text=text.replace("queue=fresh_jobs()","queue=[job for job in fresh_jobs() if job['variants'][0]['group']+'/bs'+str(job['bs']) not in report['completed_keys']]")
    old="post=missing_jobs('main',report['completed_keys']) if resuming else jobs('main')"
    assert text.count(old)==1;text=text.replace(old,"post=missing_jobs('main',report['completed_keys'])")
    text=text.replace("'combine-slice-e5b6781b-20261217-fresh'","'combine-slice-e5b6781b-20261217-fresh-r1'")
    text=text.replace('61200 if resuming else 61000','61400 if resuming else 61300')
    compile(text,'fresh-resumed-runner','exec')
    return text


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args_path=parser.parse_args().args_file
    root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here))
    assert not json.loads(Path(args_path).read_text()).get('resume_split',False)
    execution=root/'runs/combine-slice-fresh-run/1/execution'
    assert json.loads((execution/'script-source.json').read_text())['commit']=='01252901d470db947c3025756e924f6158f4457f'
    assert json.loads((execution/'execution.json').read_text())['status']=='CANCELLED'
    stop=json.loads((root/'combine-slice-fresh-20261217-stop-report.json').read_text())
    assert stop['paused'] and stop['cleanup_confirmed'] and stop['driver_termination_confirmed'] and stop['jump_controllers_remaining']==0
    assert len(stop['nodes'])==8 and all(n['owned_remaining']==0 for n in stop['nodes'])
    report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text())
    assert report['all_finished_owned_remaining_zero']
    assert len(report['completed_keys'])==len(set(report['completed_keys']))
    assert set(report['completed_keys'])=={r['group']+'/bs'+str(r['bs']) for r in report['results']}
    assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 and r['urma_rows_correct'] for r in report['results'])
    archive=root/'combine-slice-fresh-20261217-before-resume1.json'
    assert not archive.exists() and not (root/'combine-slice-fresh-20261217-resume1-audit').exists(),'RESUME_ALREADY_ATTEMPTED'
    archive.write_text(json.dumps(report))
    for name in ['combine-slice-paused.json','combine-slice-split-paused.json','combine-slice-fresh-20261217-paused.json']:
        (root/name).write_text(json.dumps(dict(paused=False,resume_authorized=True,user_requested_resume=True,subject='combine-slice-fresh-run/2',updated_at_epoch=time.time())))
    sys.argv=[str(here/'split_run.py'),'--args-file',args_path]
    exec(compile(build(here),'fresh-resumed-runner','exec'),dict(__name__='__main__',__file__=str(here/'split_run.py')))


if __name__=='__main__':main()

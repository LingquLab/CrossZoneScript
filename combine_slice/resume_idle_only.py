"""Retire the lock-based controller and continue the preserved queue on idle checks alone."""
import argparse
import json
from pathlib import Path
import sys
import time


def build(here):
    import resume_fresh
    text=resume_fresh.build(here)
    text=text.replace('combine-slice-fresh-20261217-resume1-audit','combine-slice-fresh-20261217-idle-only-audit')
    text=text.replace('20261217-fresh-r1','20261217-fresh-idle-only')
    text=text.replace('61400 if resuming else 61300','61800 if resuming else 61700')
    compile(text,'idle-only-runner','exec')
    assert 'locked_launch' not in text and 'LOCK_HOLDER' not in text
    return text


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args_path=parser.parse_args().args_file
    root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here))
    old=root/'runs/combine-slice-fresh-run/3/execution'
    assert json.loads((old/'script-source.json').read_text())['commit']=='33b2a0f45e1d0c9e58c6866e7ee2c330982b8dee'
    deadline=time.monotonic()+35
    while True:
        state=json.loads((old/'execution.json').read_text())
        if state['status'] in ['CANCELLED','EXITED']:break
        assert time.monotonic()<deadline,'OLD_DRIVER_NOT_TERMINAL';time.sleep(1)
    archive=root/'combine-slice-fresh-20261217-before-idle-only.json'
    assert not archive.exists() and not (root/'combine-slice-fresh-20261217-idle-only-audit').exists(),'IDLE_ONLY_ALREADY_ATTEMPTED'
    # The standalone cleanup uses exact run/root tags and leaves the resource lock files alone.
    exec(compile((here/'stop_locked.py').read_text(),'retire-owned-lock-controller','exec'),dict(__name__='cleanup',__file__=str(here/'stop_locked.py')))
    stop=json.loads((root/'combine-slice-fresh-20261217-lock-switch-stop.json').read_text())
    assert stop['cleanup_confirmed'] and stop['driver_termination_confirmed']
    report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text())
    assert report['all_finished_owned_remaining_zero'] and len(report['completed_keys'])==len(set(report['completed_keys']))
    assert set(report['completed_keys'])=={r['group']+'/bs'+str(r['bs']) for r in report['results']}
    assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 and r['urma_rows_correct'] for r in report['results'])
    archive.write_text(json.dumps(report))
    for name in ['combine-slice-paused.json','combine-slice-fresh-20261217-paused.json']:
        (root/name).write_text(json.dumps(dict(paused=False,resume_authorized=True,user_requested_resume=True,resource_locks_required=False,subject='combine-slice-fresh-run/4',updated_at_epoch=time.time())))
    sys.argv=[str(here/'split_run.py'),'--args-file',args_path]
    exec(compile(build(here),'idle-only-runner','exec'),dict(__name__='__main__',__file__=str(here/'split_run.py')))


if __name__=='__main__':main()

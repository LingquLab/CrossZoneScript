"""Resume preserved results while holding /tmp/megamoe-eight-npu.lock on every EP64 host."""
import argparse
import json
from pathlib import Path
import sys
import time


def build(here):
    import resume_fresh
    text=resume_fresh.build(here)
    text=text.replace('combine-slice-fresh-20261217-resume1-audit','combine-slice-fresh-20261217-locked-audit')
    text=text.replace('20261217-fresh-r1','20261217-fresh-locked')
    text=text.replace('61400 if resuming else 61300','61600 if resuming else 61500')
    text=text.replace("runtime=source(here);compile(runtime,'split-controller','exec')","from locked_launch import runtime as lock_runtime, NODE_HOLDER\n    runtime=lock_runtime(source(here));compile(runtime,'locked-split-controller','exec')")
    text=text.replace("'\\nJOB='+repr(job)+'\\n'+runtime","'\\nJOB='+repr(job)+'\\nLOCK_HOLDER='+repr(NODE_HOLDER)+'\\n'+runtime")
    assert 'LOCK_HOLDER='+"'" in text or 'repr(NODE_HOLDER)' in text
    text=text.replace("['FRESH_GATE_NOT_IDLE','WAITING_IDLE_WINDOW_ENDED']","['FRESH_GATE_NOT_IDLE','WAITING_IDLE_WINDOW_ENDED','LOCK_NOT_ACQUIRED']")
    compile(text,'locked-fresh-runner','exec');return text


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args_path=parser.parse_args().args_file
    root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here))
    old=root/'runs/combine-slice-fresh-run/2/execution'
    assert json.loads((old/'script-source.json').read_text())['commit']=='766ff3984d320edf729558d3d8398ff4d9adb38e'
    assert json.loads((old/'execution.json').read_text())['status']=='CANCELLED'
    stop=json.loads((root/'combine-slice-fresh-20261217-stop-report.json').read_text())
    assert stop['cleanup_confirmed'] and stop['driver_termination_confirmed'] and stop['jump_controllers_remaining']==0
    assert len(stop['nodes'])==8 and all(n['owned_remaining']==0 for n in stop['nodes'])
    report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text())
    assert report['all_finished_owned_remaining_zero'] and len(report['completed_keys'])==len(set(report['completed_keys']))
    assert set(report['completed_keys'])=={r['group']+'/bs'+str(r['bs']) for r in report['results']}
    assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 and r['urma_rows_correct'] for r in report['results'])
    archive=root/'combine-slice-fresh-20261217-before-locked.json'
    assert not archive.exists() and not (root/'combine-slice-fresh-20261217-locked-audit').exists(),'LOCKED_RESUME_ALREADY_ATTEMPTED'
    archive.write_text(json.dumps(report))
    for name in ['combine-slice-paused.json','combine-slice-fresh-20261217-paused.json']:
        (root/name).write_text(json.dumps(dict(paused=False,resume_authorized=True,user_requested_resume=True,subject='combine-slice-fresh-run/3',updated_at_epoch=time.time())))
    sys.argv=[str(here/'split_run.py'),'--args-file',args_path]
    exec(compile(build(here),'locked-fresh-runner','exec'),dict(__name__='__main__',__file__=str(here/'split_run.py')))


if __name__=='__main__':main()

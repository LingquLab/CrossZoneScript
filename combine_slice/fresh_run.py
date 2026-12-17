"""Fresh paired measurements using the existing standalone runner and verified binaries."""
import argparse
import json
from pathlib import Path
import sys
import time


def build(here):
    text=(here/'split_run.py').read_text()
    text=text.replace('combine-slice-split-','combine-slice-fresh-20261217-')
    text=text.replace('combine-slice-e5b6781b-20261215-split','combine-slice-e5b6781b-20261217-fresh')
    old="results=previous['results'][:]"
    assert text.count(old)==1;text=text.replace(old,'results=[]')
    old="queue=missing_jobs('candidate',report['completed_keys']) if resuming else jobs('candidate')"
    assert text.count(old)==1
    text=text.replace(old,"queue=fresh_jobs()")
    text=text.replace('deadline=time.monotonic()+3600','deadline=time.monotonic()+5400')
    text=text.replace('60900 if resuming else 60700','61200 if resuming else 61000')
    old="required={(g,bs) for session in ['candidate','main_after'] for g,_,values in matrix(session) for bs in values}"
    assert text.count(old)==1
    text=text.replace(old,old+"|{('G0',bs) for bs in SIZES}")
    point='def main():\n'
    assert text.count(point)==1
    extra="""def fresh_jobs():
    queue=[]
    for job in jobs('candidate'):
        bs=job['bs']
        queue.append(dict(id='G0_bs'+str(bs),kind='main',revision=MAIN,bs=bs,variants=[dict(group='G0',env={})]))
        for variant in job['variants']:
            queue.append(dict(job,id=variant['group']+'_bs'+str(bs),variants=[variant]))
    return queue


"""
    text=text.replace(point,extra+point)
    compile(text,'fresh-paired-runner','exec')
    return text


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args_path=parser.parse_args().args_file
    root=Path.cwd();here=Path(__file__).resolve().parent
    check=json.loads((root/'combine-slice-fresh-20261217-preflight.json').read_text())
    driver=json.loads((root/'runs/combine-slice-fresh-check/1/execution/execution.json').read_text())
    assert driver['status']=='EXITED' and driver['exit_code']==0
    assert check['read_only'] and not check['tests_started'] and check['previous_driver_status']=='EXITED'
    assert len(check['nodes'])==8 and all(n['owned_remaining']==0 and n['root_exists'] and n['main_exists'] and n['candidate_exists'] and n['worker_sha256']=='ce363992d1dbcaaa251fadf8cc60a87a1111c8adf535b47b75300660cade4460' for n in check['nodes'])
    assert not (root/'combine-slice-fresh-20261217-full.json').exists(),'FRESH_RUN_ALREADY_ATTEMPTED'
    assert json.loads(Path(args_path).read_text()).get('resume_split',False) is False
    archived={}
    for name in ['combine-slice-paused.json','combine-slice-split-paused.json']:
        p=root/name
        if p.exists():archived[name]=json.loads(p.read_text())
    (root/'combine-slice-fresh-20261217-before-pause.json').write_text(json.dumps(archived))
    for name in archived:
        (root/name).write_text(json.dumps(dict(paused=False,resume_authorized=True,user_requested_resume=True,updated_at_epoch=time.time(),subject='combine-slice-fresh-run/1')))
    source=build(here)
    (root/'combine-slice-fresh-20261217-plan.json').write_text(json.dumps(dict(revision='7f679f38de4cbb7f2774c2691cf7211c8aa26e98',main='d488218ad678a81497a6422849d03894a1886b1c',reuse_old_measurements=False,execution='one_configuration_one_bs_one_moe_root',paired_main_before_each_bs=True,stable_idle_seconds=5,monitor_after_launch='record_only',operator_code_changes=False)))
    sys.path.insert(0,str(here));sys.argv=[str(here/'split_run.py'),'--args-file',args_path]
    exec(compile(source,'fresh-paired-runner','exec'),dict(__name__='__main__',__file__=str(here/'split_run.py')))


if __name__=='__main__':main()

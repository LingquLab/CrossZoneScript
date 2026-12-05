"""CPU contract checks for observation transparency and failure evidence ordering."""
import copy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).parent/'resources'))
from s2a_clock_observer import install


def namespace_with(original_window, original_validate):
    ns=dict(clock_window=original_window,validate_clock_models=original_validate)
    exec('def worker(): pass',ns)
    return dict(ns)

with tempfile.TemporaryDirectory() as directory:
    calls=[];anchor=dict(l=100,r=200,error_cycles=3);rows=[[1,2,3,4,5,6,7,8]]
    def window(*args,**kwargs):
        calls.append(('window',args,kwargs));return anchor,rows
    models=[dict(rank=2,residual_cycles=91,holdout_limit_cycles=7,residual_validated=False,windows=[dict(l=100,r=200)])]
    before=copy.deepcopy(models);result=object()
    def validate(value,world,phase,rank,replay):
        calls.append(('validate',world,phase,rank,replay))
        saved=list(Path(directory).glob('clock-observation/rank_002/*.models.json'))
        assert saved and json.loads(saved[-1].read_text())['models']==value
        return result
    st=install(namespace_with(window,validate));state=dict(runtime=SimpleNamespace(rank=2));args=SimpleNamespace(run_directory=directory,_clock_alignment_generation=1)
    assert st['clock_window'](state,args,'dispatch',0) is anchor
    returned=st['clock_window'](state,args,'dispatch',1,keep_rows=True)
    assert returned[0] is anchor and returned[1] is rows
    assert st['validate_clock_models'](models,16,'calibration',2,None) is result
    assert models==before and len(list(Path(directory).glob('clock-observation/rank_002/window_*.json')))==2
    assert calls[-1]==('validate',16,'calibration',2,None)
with tempfile.TemporaryDirectory() as directory:
    original=ValueError('rank2 held-out residual fixture')
    def validate(*args):raise original
    st=install(namespace_with(window,validate));args=SimpleNamespace(run_directory=directory)
    st['clock_window'](state,args,'dispatch',0,True)
    try:st['validate_clock_models'](models,16,'calibration',2,0)
    except ValueError as exc:assert exc is original
    else:raise AssertionError('Must retain original rejection')
    files=list(Path(directory).glob('clock-observation/rank_002/*.error.json'))
    assert len(files)==1 and json.loads(files[0].read_text())['error_chain'][0]['message']==str(original)
    assert not list(Path(directory).glob('clock-observation/rank_002/*.pass.json'))
print('Observer CPU PASS: original arguments/return identity and model immutability; raw windows and models saved before admission; original error retained with no retry')

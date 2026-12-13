"""No hardware: exercise namespace translation, ancestry and unmapped/reused identities."""
import ast,json,tempfile
from pathlib import Path
from ownership_guard import inspect_ownership
from measurement_finished import finished


def main():
    here=Path(__file__).parent
    for file in here.glob('*.py'):ast.parse(file.read_text(),filename=str(file))
    with tempfile.TemporaryDirectory() as tmp:
        proc=Path(tmp);ns='pid:[test-ns]';root=Path('/task');run='run-unique'
        def add(host_pid,container_pid,parent,argv,start=900,namespace=ns):
            p=proc/str(host_pid);(p/'ns').mkdir(parents=True,exist_ok=True)
            tail=['S',str(parent),str(5000),str(5000)]+['0']*15+[str(start)]+['0']*5
            (p/'stat').write_text(str(host_pid)+' (python3) '+' '.join(tail))
            (p/'status').write_text('NSpid:\t'+str(host_pid)+'\t'+str(container_pid)+'\n')
            (p/'cmdline').write_bytes(('\0'.join(argv)+'\0').encode())
            (p/'ns/pid').unlink(missing_ok=True);(p/'ns/pid').symlink_to(namespace)
        argv=['python3','-m','torch.distributed.run','/task/worker.py',run]
        add(5000,20,1,argv);add(5011,21,5000,['python3','-c','spawn_main'])
        # Same numeric PID from another namespace must never match.
        add(20,20,1,argv,namespace='pid:[other]')
        record=dict(pid=20,argv=argv,run_id=run)
        status=dict(devices=[dict(pids=[5011])])
        result=inspect_ownership(status,record,ns,root,run,proc)
        assert result['own_pids']==[5011] and result['unknown_pids']==[]
        assert result['supervisor_host_identity']['pid']==5000
        cached=result['supervisor_host_identity']
        assert inspect_ownership(status,record,ns,root,run,proc,cached)['own_pids']==[5011]
        add(6001,31,1,['python3','-c','spawn_main'])
        assert inspect_ownership(dict(devices=[dict(pids=[6001])]),record,ns,root,run,proc)['unknown_pids']==[6001]
        assert inspect_ownership(dict(devices=[dict(pids=[7777])]),record,ns,root,run,proc)['unknown_pids']==[7777]
        wrong=dict(record,run_id='other-run')
        assert inspect_ownership(status,wrong,ns,root,run,proc)['unknown_pids']==[5011]
        add(5002,20,1,argv)
        assert inspect_ownership(status,record,ns,root,run,proc)['unknown_pids']==[5011]
        # Reused host PID with changed start ticks cannot satisfy cached identity.
        (proc/'5002/ns/pid').unlink();add(5000,20,1,argv,start=999)
        assert inspect_ownership(status,record,ns,root,run,proc,cached)['unknown_pids']==[5011]
    assert not finished([],0,'dataflag',256)
    print(json.dumps(dict(pass_=True,npu_initialized=False,checks=['syntax','host/container numeric mismatch','mapped spawn child ancestry','independent spawn unknown','missing PID unknown','wrong run unknown','ambiguous mapping unknown','PID reuse unknown','empty measurement rejected'])))
if __name__=='__main__':main()

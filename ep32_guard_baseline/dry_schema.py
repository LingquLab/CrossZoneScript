"""Exercise real coordinator call shape with fake pipes; never SSH or release launch."""
import io,json
from unittest.mock import patch

def check(co,hosts,agent_paths,configs,archive):
    assert set(agent_paths)==set(hosts)
    assert all(isinstance(p,str) and p.startswith('/') for p in agent_paths.values())
    class FakeProcess:
        calls=[]
        def __init__(self,argv,**kwargs):
            assert all(isinstance(v,str) for v in argv)
            self.calls.append(list(argv))
            self.stdin=io.StringIO()
            self.stdout=io.StringIO(json.dumps({'event':'finished','result':{'status':'DRY_CONTROL_ONLY','samples_acceptable':False,'launcher_started':False,'cleanup_confirmed':True}})+'\n')
        def wait(self,timeout=None):return 0
    with patch.object(co['subprocess'],'Popen',FakeProcess):
        result=co['run_attempt'](['DRY_ONLY'],hosts,agent_paths,configs,archive,timeout=2)
    assert result['status']=='NOT_LAUNCHED_WAIT' and len(FakeProcess.calls)==2
    assert result['started_hosts']==[] and not result['launch_released']
    return {'schema':'host -> absolute string path','mock_peers':2,'SSH_executed':False,'launch_released':False}

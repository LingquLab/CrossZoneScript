import pathlib,tempfile,unittest
from admission import make_probe
class AdmissionTests(unittest.TestCase):
    def check_probe(self,owner,available=True,port_error=False):
        calls=[]
        def ports():
            calls.append('ports')
            if port_error:raise RuntimeError('busy')
        def topology():calls.append('topology')
        with tempfile.TemporaryDirectory() as d:
            f=make_probe(lambda **kw:dict(available=available,reason='original'),d,'unused',ports,topology)
            value=f(owner)
            self.assertTrue(pathlib.Path(d,'monitor.json').is_file())
        return value,calls
    def test_prelaunch_ports_checked_despite_tuple_truthiness(self):
        value,calls=self.check_probe(None,port_error=True)
        self.assertFalse(value['available']);self.assertEqual(calls,['topology','ports'])
    def test_running_own_ports_not_rechecked(self):
        owner=type('Owner',(),{'active':lambda self:([{'pid':1}],[])})()
        value,calls=self.check_probe(owner,port_error=True)
        self.assertTrue(value['available']);self.assertEqual(calls,[])
    def test_exiting_owner_with_no_active_pids_does_not_recheck_own_ports(self):
        owner=type('Owner',(),{'active':lambda self:([],[])})()
        value,calls=self.check_probe(owner,port_error=True)
        self.assertTrue(value['available']);self.assertEqual(calls,[])
    def test_unknown_and_failed_snapshot_stay_blocked(self):
        owner=type('Owner',(),{'active':lambda self:([],[{'pid':9}])})()
        value,_=self.check_probe(owner);self.assertFalse(value['available'])
        owner=type('Owner',(),{'active':lambda self:([],[])})()
        value,_=self.check_probe(owner,available=False);self.assertFalse(value['available'])

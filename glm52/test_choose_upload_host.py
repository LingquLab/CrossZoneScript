# Copyright (c) 2026 TileXR Project.
import subprocess
import unittest
from choose_upload_host import select_upload_host

class UploadHostTests(unittest.TestCase):
    def test_timeout_on_first_host_uses_other_verified_host(self):
        def probe(port):
            if port==31815:raise subprocess.TimeoutExpired('ssh',30)
            return {'returncode':0,'catalog':['verified-file']}
        events=[]
        port,value=select_upload_host(probe,attempts=1,on_result=events.append)
        self.assertEqual(port,31414)
        self.assertEqual(value['catalog'],['verified-file'])
        self.assertEqual(events[0]['error_class'],'TimeoutExpired')
    def test_all_failed_catalogs_do_not_select_a_host(self):
        with self.assertRaises(RuntimeError):
            select_upload_host(lambda port:{'returncode':1},attempts=2,backoff_seconds=0)
    def test_transient_connect_failure_can_recover_before_any_mutation(self):
        calls={31815:0,31414:0}
        def probe(port):
            calls[port]+=1
            return {'returncode':0 if calls[port]>1 else 255}
        port,value=select_upload_host(probe,attempts=2,backoff_seconds=0)
        self.assertEqual(port,31815)
        self.assertEqual(value['returncode'],0)

if __name__=='__main__':unittest.main()

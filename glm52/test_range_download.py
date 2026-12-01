# Copyright (c) 2026 TileXR Project.
# Exercise actual HTTP range truncation, out-of-order resume and cache corruption recovery.
import hashlib
import http.server
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from download_routes import DownloadRoutes
from range_download import RangeError, resume_file, resume_with_retries, retryable

class RangeTests(unittest.TestCase):
    def setUp(self):
        self.data = bytes(range(251)) * 17
        self.requests = []
        self.truncate_once = True
        self.bad_range = False
        test = self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                match = re.fullmatch(r'bytes=(\d+)-(\d+)', self.headers['Range'])
                start,end = map(int,match.groups())
                test.requests.append((start,end))
                body = test.data[start:end+1]
                self.send_response(206)
                self.send_header('Content-Length', str(len(body)))
                offset = start + 1 if test.bad_range else start
                self.send_header('Content-Range',f'bytes {offset}-{end}/{len(test.data)}')
                self.end_headers()
                if test.truncate_once and start == 512:
                    test.truncate_once = False
                    self.wfile.write(body[:20])
                    self.close_connection = True
                else:self.wfile.write(body)
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/weights'
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'weights.partial'
        self.record = Path(self.temp.name)/'record.json'
        self.entry = {'Path':'weights','Revision':'a'*40,'Size':len(self.data),
                      'Sha256':hashlib.sha256(self.data).hexdigest()}
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
        self.temp.cleanup()
    def run_download(self):
        return resume_file(self.url,self.entry,self.path,self.record,threading.Event(),
                           time.monotonic()+20,workers=3,chunk_bytes=256,request_timeout=2)
    def test_adopt_prefix_and_retry_truncated_range(self):
        self.path.write_bytes(self.data[:300])
        result = self.run_download()
        self.assertTrue(result['verified'])
        self.assertEqual(self.path.read_bytes(),self.data)
        self.assertEqual(result['adopted_prefix_bytes'],300)
        self.assertNotIn((0,255),self.requests)
        self.assertEqual(self.requests.count((512,767)),2)
    def test_recheck_a_corrupt_completed_chunk(self):
        self.run_download()
        with self.path.open('r+b') as handle:handle.seek(1024);handle.write(b'wrong')
        self.requests.clear()
        self.run_download()
        self.assertEqual(self.requests,[(1024,1279)])
        self.assertEqual(self.path.read_bytes(),self.data)
    def test_reject_wrong_content_range_without_publishing(self):
        self.bad_range = True
        self.truncate_once = False
        with self.assertRaises(RangeError) as caught:self.run_download()
        self.assertEqual(caught.exception.category,'content_range_mismatch')
        self.assertEqual(json.loads(self.record.read_text())['chunks'],{})
    def test_network_failure_after_checkpoint_resumes_missing_chunks(self):
        original=resume_file
        calls=[]
        def interrupted(*args,**kwargs):
            calls.append(1)
            if len(calls)==1:
                self.path.write_bytes(self.data[:512])
                raise RangeError('URLError',details={'reason_class':'TimeoutError'})
            return original(*args,**kwargs)
        events=[]
        with patch('range_download.resume_file',side_effect=interrupted):
            result=resume_with_retries(self.url,self.entry,self.path,self.record,threading.Event(),
                                      time.monotonic()+20,retry_progress=events.append,
                                      backoff_seconds=0,workers=2,chunk_bytes=256,request_timeout=2)
        self.assertTrue(result['verified'])
        self.assertEqual(len(events),1)
        self.assertNotIn((0,255),self.requests)
        self.assertNotIn((256,511),self.requests)
    def test_integrity_and_authentication_failures_are_not_retried(self):
        for error in [RangeError('full_manifest_hash_mismatch'),RangeError('content_range_mismatch',http_status=206),
                      RangeError('URLError',details={'tunnel_status':407}),RangeError('HTTPError',http_status=403)]:
            self.assertFalse(retryable(error))
        self.assertTrue(retryable(RangeError('HTTPError',http_status=503)))
    def test_full_manifest_mismatch_preserves_cache_and_fails(self):
        self.entry['Sha256']='0'*64
        with self.assertRaises(RangeError) as caught:self.run_download()
        self.assertEqual(caught.exception.category,'full_manifest_hash_mismatch')
        self.assertEqual(self.path.read_bytes(),self.data)
        self.assertTrue(self.record.is_file())
    def test_proxy_407_switches_to_direct_and_still_checks_file_hash(self):
        class RejectedProxy:
            def open(self,*args,**kwargs):
                raise urllib.error.URLError(OSError('Tunnel connection failed: 407 Proxy Authentication Required'))
        routes=DownloadRoutes(factories={'configured_proxy':RejectedProxy,
            'direct':lambda:urllib.request.build_opener(urllib.request.ProxyHandler({}))})
        result=resume_file(self.url,self.entry,self.path,self.record,threading.Event(),
                           time.monotonic()+20,workers=3,chunk_bytes=256,request_timeout=2,
                           open_url=routes.open)
        self.assertTrue(result['verified'])
        self.assertEqual(routes.snapshot()['selected'],'direct')
        self.assertGreater(routes.snapshot()['failures']['configured_proxy'],0)
        self.assertGreater(routes.snapshot()['successes']['direct'],0)
        self.assertEqual(self.path.read_bytes(),self.data)
    def test_all_routes_unavailable_is_retryable_and_contains_only_error_types(self):
        class RejectedRoute:
            def open(self,*args,**kwargs):raise urllib.error.URLError(TimeoutError())
        routes=DownloadRoutes(factories={'configured_proxy':RejectedRoute,'direct':RejectedRoute})
        with self.assertRaises(RangeError) as caught:
            routes.open(urllib.request.Request(self.url),timeout=1)
        self.assertTrue(retryable(caught.exception))
        self.assertEqual(len(caught.exception.details['routes']),2)

if __name__=='__main__':unittest.main()

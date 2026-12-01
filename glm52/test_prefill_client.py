# Copyright (c) 2026 TileXR Project.
# Verify streamed token counts and explicit server failures at the HTTP boundary.
import http.server
import json
from pathlib import Path
import tempfile
import threading
import unittest
from prefill_client import one_request,run

class PrefillClientTests(unittest.TestCase):
    def setUp(self):
        self.bad_usage=False
        self.server_error=False
        self.calls=0
        test=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert len(request['prompt'])==8192 and request['max_tokens']==1 and request['stream']
                test.calls+=1
                items=([{'error':{'message':'synthetic error'}}] if test.server_error else
                       [{'choices':[{'text':'x'}]},
                        {'choices':[],'usage':{'prompt_tokens':8191 if test.bad_usage else 8192,
                                              'completion_tokens':1,'total_tokens':8193}}])
                body=(''.join('data: '+json.dumps(item)+'\n\n' for item in items)+'data: [DONE]\n\n').encode()
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url='http://127.0.0.1:'+str(self.server.server_port)+'/v1/completions'
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
    def test_warmups_are_excluded_from_measured_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            result=run(self.url,Path(directory)/'report.json')
        self.assertEqual(result['status'],'PASS')
        self.assertEqual(self.calls,7)
        self.assertEqual(sum(item['phase']=='measured' for item in result['requests']),5)
        self.assertGreater(result['ttft_ms']['median'],0)
    def test_incorrect_prompt_token_count_fails(self):
        self.bad_usage=True
        with self.assertRaises(AssertionError):one_request(self.url)
    def test_streamed_error_is_not_success(self):
        self.server_error=True
        with self.assertRaises(AssertionError):one_request(self.url)

if __name__=='__main__':unittest.main()

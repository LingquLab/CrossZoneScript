# Copyright (c) 2026 TileXR Project.
# Verify disjoint assignments, standalone execution and real HTTP publication.
import contextlib
import hashlib
import http.server
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.request
from build_share_download import make_plan,render,split_three
from download_routes import DownloadRoutes
import share_downloader

def manifest():
    return {'Data':{'Files':[{'Path':f'quant_model_weights-{n:05d}-of-00099.safetensors',
        'Type':'blob','Size':n+1,'Revision':'4f470ee4c91fc9ea2318501a051e6015995e295d',
        'Sha256':hashlib.sha256(str(n).encode()).hexdigest()} for n in range(1,100)]}}

class ShareDownloadTests(unittest.TestCase):
    def test_every_remaining_file_is_assigned_once_with_balanced_counts(self):
        for count in range(100):
            numbers=list(range(100-count,100))
            groups=split_three(numbers)
            joined=[n for group in groups.values() for n in group]
            self.assertEqual(joined,numbers)
            self.assertEqual(len(set(joined)),count)
            sizes=[len(group) for group in groups.values()]
            self.assertLessEqual(max(sizes)-min(sizes),1)
    def test_generated_script_lists_group_without_local_modules_or_network(self):
        plan=make_plan(manifest(),range(1,44),snapshot_unix=1)
        self.assertEqual(plan['groups']['2'],list(range(63,82)))
        with tempfile.TemporaryDirectory() as directory:
            script=Path(directory)/'download_glm52_parts.py'
            script.write_text(render(plan))
            result=subprocess.run([sys.executable,'-I','-B',str(script),'--part','2','--list'],
                                  capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('19 files',result.stdout)
        self.assertIn('63, 64',result.stdout)
        self.assertIn('80, 81',result.stdout)
    def test_real_range_download_verifies_and_existing_file_is_reused(self):
        data=bytes(range(251))*3
        calls=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                calls.append(self.headers['Range'])
                self.send_response(206)
                self.send_header('Content-Range',f'bytes 0-{len(data)-1}/{len(data)}')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers();self.wfile.write(data)
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        class Rewriter:
            def open(self,request,**kwargs):
                rewritten=urllib.request.Request('http://127.0.0.1:'+str(server.server_port)+'/',headers=dict(request.headers))
                return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(rewritten,**kwargs)
        routes=DownloadRoutes(factories={'configured_proxy':Rewriter,'direct':Rewriter})
        entry={'Path':'quant_model_weights-00063-of-00099.safetensors','Size':len(data),
               'Revision':'4f470ee4c91fc9ea2318501a051e6015995e295d','Sha256':hashlib.sha256(data).hexdigest()}
        plan={'groups':{'1':[],'2':[63],'3':[]},'shards':{'63':entry}}
        plan['plan_id']=hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        try:
            with tempfile.TemporaryDirectory() as directory,patch.object(share_downloader,'PLAN',plan),patch.object(share_downloader,'build_routes',return_value=routes),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(share_downloader.main(['--part','2','--output',directory]),0)
                self.assertEqual((Path(directory)/entry['Path']).read_bytes(),data)
                self.assertEqual(share_downloader.main(['--part','2','--output',directory]),0)
                self.assertEqual(len(calls),1)
                self.assertFalse(list(Path(directory).glob('*.partial')))
        finally:server.shutdown();server.server_close();thread.join()
    def test_publication_preserves_a_different_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            partial=Path(directory)/'source.partial';partial.write_bytes(b'new')
            target=Path(directory)/'target';target.write_bytes(b'keep')
            with self.assertRaises(RuntimeError):
                share_downloader.publish_file(partial,target,hashlib.sha256(b'new').hexdigest())
            self.assertEqual(target.read_bytes(),b'keep')
            self.assertTrue(partial.exists())

if __name__=='__main__':unittest.main()

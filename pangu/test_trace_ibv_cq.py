"""用本地假 provider 验证 CQ 记录层原样转发与保留 errno；不代表真实 RDMA 验证。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('cc'), 'Requires Linux C compiler')
class TraceTests(unittest.TestCase):
    def test_forwarding_errno_and_cqe_capture(self):
        with tempfile.TemporaryDirectory(prefix='allreduce-cq-trace-') as directory:
            root = Path(directory)
            source = Path(__file__).with_name('trace_ibv_cq.c')
            provider = root / 'provider.c'
            provider.write_text('''#include <errno.h>
void *ibv_create_cq(void *c,int n,void *q,void *h,int v) {
 (void)q;(void)h;(void)v;
 if(n==65536){errno=1;return 0;} errno=11;return c;
}
''')
            caller = root / 'caller.c'
            caller.write_text('''#define _GNU_SOURCE
#include <errno.h>
#include <assert.h>
#include <stddef.h>
#include <dlfcn.h>
int main(int argc,char **argv){
 (void)argc;
 void *library=dlopen(argv[1],RTLD_NOW|RTLD_DEEPBIND);assert(library);
 void *(*create)(void*,int,void*,void*,int)=dlsym(library,"ibv_create_cq");assert(create);
 int context=1;
 void *p=create(&context,16,NULL,&context,0);
 assert(p==&context && errno==11);
 p=create(&context,65536,NULL,&context,0);
 assert(p==NULL && errno==1);return 0;
}
''')
            common = ['cc', '-Wall', '-Wextra', '-Werror', '-O2']
            subprocess.run(common + ['-shared', '-fPIC', str(provider), '-o', str(root / 'libfakecq.so')], check=True)
            subprocess.run(common + ['-shared', '-fPIC', '-pthread', '-DTRACE_DIR="' + str(root) + '"',
                                    str(source), '-o', str(root / 'trace.so'), '-ldl'], check=True)
            subprocess.run(common + [str(caller), '-ldl',
                                    '-o', str(root / 'caller')], check=True)
            env = dict(os.environ, LD_AUDIT=str(root / 'trace.so'))
            run = subprocess.run([str(root / 'caller'), str(root / 'libfakecq.so')], env=env, check=True, capture_output=True)
            self.assertEqual(run.stdout, b'')
            self.assertEqual(run.stderr, b'')
            traces = [json.loads(line) for file in root.glob('verbs-trace-*.jsonl') for line in file.read_text().splitlines()]
            self.assertEqual(traces[0], {'event': 'trace_loaded', 'method': 'glibc_audit'})
            first, second = traces[1:]
            self.assertEqual((first['cqe'], first['created'], first['errno'], first['forwarded']), (16, True, 0, True))
            self.assertEqual((second['cqe'], second['created'], second['errno'], second['forwarded']), (65536, False, 1, True))
            self.assertTrue(second['errno_known'])


if __name__ == '__main__':
    unittest.main()

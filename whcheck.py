import whjetty as w
from pathlib import Path
import re,ast
log=(Path.cwd()/'runs/whcl5-order/1/execution/stdout.log').read_text(errors='replace')
for tag in re.findall(r'^order (host-[0-9a-f]{8})$',log,re.M):
    for f in (w.r.parent/tag).glob('failure*'):
        s=f.read_text(errors='replace')
        print('headers',re.findall(r'([\w./-]+\.h):\d+[:,]',s)[-9:])
        print('includes',[p for p in re.findall(r'-I(\S+)',s) if 'Ascend' in p][:18])
p=w.r/'huabei3-32p-tilexr-perf/1/execution/script.py'
s=p.read_text(encoding='utf8')
a=s.index('def prepare(host):')
b=s.index('with ',a)
src=s[a:b]
print('prepare steps',[(l.strip().split('=')[0][:18],re.findall(r'(\w+)\(',l)[:4]) for l in src.splitlines() if '=' in l])
cmd='cd /home/ma-user/work/tilexr-opt/whcl5/host-cache-55c9329a && { grep -oE "[^ ]+/base.h" build-off/src/comm/CMakeFiles/tile-comm.dir/tilexr_comm.cpp.o.d 2>/dev/null || true; find -L /usr/local/Ascend/cann-9.2.2 -name base.h -print 2>/dev/null | head -20; }'
print([l for l in w.call(0,cmd).decode(errors='ignore').splitlines() if l.endswith('/base.h')])

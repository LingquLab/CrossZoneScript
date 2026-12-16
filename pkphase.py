from pkmap import prepare,p
import re,concurrent.futures
d=p.Path.cwd()/'runs/pktf2-owned/2/execution'
end=p.time.monotonic()+200
while True:
    raw=(d/'stdout.log').read_text(errors='replace')
    state=p.json.loads((d/'execution.json').read_text(encoding='utf-8-sig'))
    if state.get('status')=='EXITED' or 'validated 32' in raw or p.time.monotonic()>end:break
    p.time.sleep(5)
print('status',state.get('status'),state.get('exit_code'),'passed launches',raw.count('validated 32'),re.findall(r'extra_rebuilt_\d+|build_s [0-9.]+|remote_failed',raw)[:5])
print('compile',re.findall(r'(?:fatal )?error: [^\n]{1,120}',raw)[:4])
with p.tempfile.TemporaryDirectory() as tmp:
    prepare(p.Path(tmp))
    p.sys.path.insert(0,tmp)
    import whjetty as w
    code=r"""import re
from pathlib import Path
from collections import Counter
errors=Counter()
files=0
for f in Path('tilexr-9a272dx3/ranks').rglob('*.log'):
    if not re.search(r'rank[-_]?0*[0-9]+[./_-]',str(f)):continue
    files+=1
    t=f.read_text(errors='ignore')[-64000:]
    for l in t.splitlines():
        if not re.search('fail|error|errno|returned -4',l,re.I):continue
        markers=re.findall(r'(?:[a-zA-Z_]+\.(?:cpp|h):\d+|Send failed after [0-9/]+|Recv failed after [0-9/]+|[Bb]ad file descriptor|[Bb]roken pipe|[Nn]ot a socket|[Cc]onnection reset|[Ss]ocket operation on non-socket|[Cc]onnection refused|[Cc]onnection timed out|[Ii]nvalid argument|[Rr]ecv reached EOF|[Ss]end buffer failed|[Rr]ecv buffer failed|[Ee]rror code -?[0-9]+)',l)
        for marker in markers:errors[marker]+=1
print(files,errors.most_common(10))
"""
    def read(i):
        data=w.fetch(i,'cd '+w.root+' && python3 -c '+w.shlex.quote(code))
        print('node',i,data.decode()[:400])
    with concurrent.futures.ThreadPoolExecutor(4) as pool:list(pool.map(read,range(4)))

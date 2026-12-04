import pathlib,subprocess,json,datetime,resource,re,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'BS32';o={'read_only':True,'no_replay':True}
for name,args in [('kernel-window',['journalctl','-k','--since','2026-12-04 17:52:30','--until','2026-12-04 17:53:00','--no-pager','-n','80']),('dmesg',['dmesg','--ctime']),('memory',['free','-m'])]:
 p=subprocess.run(args,capture_output=True,text=True,timeout=20);(D/(name+'.stdout')).write_text(p.stdout);(D/(name+'.stderr')).write_text(p.stderr)
 if name=='dmesg':o['kernel_relevant']=[x[:300] for x in p.stdout.splitlines() if re.search(r'oom|killed process|out of memory|segfault',x,re.I)][-8:]
 elif name=='kernel-window':o[name]={'exit':p.returncode,'tail':p.stdout[-1600:]}
 else:o[name]={'exit':p.returncode,'text':p.stdout[:500]}
cgroup={}
for name in ['memory.max','memory.current','memory.events','pids.max','pids.current','pids.events']:
 p=pathlib.Path('/sys/fs/cgroup')/name
 if p.exists():cgroup[name]=p.read_text().strip()
o['cgroup']=cgroup;o['process_cgroup']=pathlib.Path('/proc/self/cgroup').read_text();o['limits']={'NOFILE':resource.getrlimit(resource.RLIMIT_NOFILE),'NPROC':resource.getrlimit(resource.RLIMIT_NPROC),'AS':resource.getrlimit(resource.RLIMIT_AS)}
# Record inherited runtime controls relevant to an early import/init exit only.
o['inherited_controls']={k:v for k,v in os.environ.items() if k in ['TORCH_DEVICE_BACKEND_AUTOLOAD','ASCEND_GLOBAL_LOG_LEVEL','ASCEND_PROCESS_LOG_PATH','ASCEND_SLOG_PRINT_TO_STDOUT']}
(D/'startup-system-evidence.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)

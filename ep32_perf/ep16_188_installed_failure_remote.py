import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');s=json.loads((R/'dispatch-installed-state.json').read_text());r=s['runs'][-1];D=R/('installed-BS'+str(r['B']));o={'host':'90.90.93.188','revision':s['revision'],'status':s['status'],'run':{k:v for k,v in r.items() if k!='command'},'log_paths':{'stdout':str(D/'process.stdout'),'stderr':str(D/'process.stderr')},'dirty':(D/'source-status.txt').read_text()[:700]};text=(D/'process.stderr').read_text(errors='replace');lines=text.splitlines();o['first_error_context']=[]
for i,x in enumerate(lines):
 if re.search(r'Error:|error:|AssertionError|RuntimeError|ModuleNotFound|ImportError',x):o['first_error_context']=lines[max(0,i-1):i+4];break
o['stdout_tail']=(D/'process.stdout').read_text(errors='replace')[-500:];o['stderr_tail']=text[-650:];o['no_replay']=True
# Bound nested failure field; full logs remain green.
o['run']['first_errors']=o['run'].get('first_errors',[])[:1];o['first_error_context']=[x[:280] for x in o['first_error_context'][:4]];t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)

"""One fresh screening after a full minute of idle snapshots; unchanged timing gates."""
from pathlib import Path
HERE=Path(__file__).resolve().parent
s=(HERE/'run_host84_immediate32_clean_screen.py').read_text()
s=s.replace('measurements-p4a-immediate32-clean-v2','measurements-p4a-immediate32-quiet-v3')
needle="compile(source,'immediate32-clean-screen','exec')"
guard='''save()
for admission_sample in range(7):
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3)
 view=json.loads(q.stdout)['environments'][0]
 state['quiet_admission']=dict(samples=admission_sample+1,status=view['status']);save()
 if view['status']!='idle':
  state['status']='WAITING_FOR_IDLE';save();print(json.dumps(state,separators=(',',':')));raise SystemExit(1)
 if admission_sample<6:time.sleep(10)
case_specs='''
insert="source=source.replace('save()\\ncase_specs=',"+repr(guard)+")\n"+needle
insert=insert.replace(chr(92),chr(92)*2)
assert s.count(needle)==1;s=s.replace(needle,insert)
exec(s,dict(__file__=str(HERE/'run_host84_immediate32_clean_screen.py'),__name__='__main__'))

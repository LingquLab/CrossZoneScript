import concurrent.futures,contextlib,hashlib,json,logging,runpy,tempfile,warnings
from pathlib import Path
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
REMOTE='import hashlib,json,re,subprocess\nfrom pathlib import Path\nbase=Path(\'/usr/local/Ascend/cann-9.2.0/tools/hccl_test\')\nfiles=[(\'common/src/hccl_test_common.cc\',[(\'AICPU TS option\',\'aicpu_ts\',7),(\'engine assignment\',\'hcclOpExpansionMode\',7),(\'timing option\',\'case \\\'t\\\'\',7)]),(\'common/src/hccl_test_common.h\',[(\'accelerator enum\',\'AICPU_TS\',7)]),(\'opbase_test/hccl_alltoall_rootinfo_test.cc\',[(\'collective count\',\'HcclAlltoAll(\',8),(\'bandwidth\',\'CalcAlgBw\',8),(\'data size\',\'dataCount\',7)])]\nrows=[]\nfor name,patterns in files:\n path=base/name;text=path.read_text(errors=\'replace\');lines=text.splitlines();row={\'path\':str(path),\'sha256\':hashlib.sha256(path.read_bytes()).hexdigest(),\'selected_excerpts\':[]}\n if node==0:\n  for label,needle,count in patterns:\n   found=next((i for i,line in enumerate(lines) if needle.lower() in line.lower()),None)\n   if found is not None:row[\'selected_excerpts\'].append({\'subject\':label,\'lines\':[{\'line\':i+1,\'text\':lines[i][:350]} for i in range(max(0,found-1),min(len(lines),found-1+count))]})\n rows.append(row)\nbinary=base/\'bin/alltoall_test\'\nsetup=\'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1\\nexport LD_LIBRARY_PATH=/usr/local/mpich-4.1.3/lib:/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}\\nexec ldd "$1"\'\np=subprocess.run([\'/bin/bash\',\'--noprofile\',\'--norc\',\'-c\',setup,\'bash\',str(binary)],capture_output=True,text=True,timeout=15)\nlinks=[line.strip()[:350] for line in p.stdout.splitlines() if re.search(r\'mpi|hccl|ascend|not found\',line,re.I)][:15]\nresult={\'read_only\':True,\'kernel_launch\':False,\'node\':node,\'binary\':{\'path\':str(binary),\'sha256\':hashlib.sha256(binary.read_bytes()).hexdigest(),\'bytes\':binary.stat().st_size,\'ldd_exit\':p.returncode,\'selected_dependencies\':links,\'missing_library\':any(\'not found\' in line for line in links)},\'source_contracts\':rows}\nprint(json.dumps(result))\n'
with (STATE/'hccl-alltoall-contract-1.stderr').open('w',encoding='utf-8') as err,contextlib.redirect_stderr(err):
 warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
 access=STATE/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd'
 helpers=runpy.run_path(str(access))
 def inspect(item):
  node,host=item;return helpers['execute'](host,'node='+repr(node)+chr(10)+REMOTE,'hccl-alltoall-contract-1',45)
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:hosts=list(pool.map(inspect,enumerate(helpers['TARGETS'])))
result={'read_only':True,'kernel_launch':False,'hosts':hosts}
active=STATE/'alltoall-goal-active.json'
if active.is_file():
 info=json.loads(active.read_text(encoding='utf-8'));p=Path(info['campaign'])/'goal.json'
 if p.is_file():
  goal=json.loads(p.read_text(encoding='utf-8'));result['stage1_snapshot']={key:goal.get(key) for key in ('status','phase','next_check_unix','consecutive_below','stop_reason','error_class','error_message')}
  result['stage1_snapshot']['trials']=[{key:trial.get(key) for key in ('index','bandwidth_per_rank_GBps','internal_ms_per_round','result_directory','visualization')} for trial in goal.get('trials',[])]
  result['stage1_snapshot']['campaign']=info['campaign']
(STATE/'hccl-alltoall-contract-1.json').write_text(json.dumps(result))
text=json.dumps(result);assert len(text.encode())<20000;print(text)

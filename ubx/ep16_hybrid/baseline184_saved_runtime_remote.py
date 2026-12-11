"""Inspect scoped worker plog and existing clock machine code; do not execute a kernel."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path('/root/ubx-ep16-urma-ccfe74629aad')
CASE=ROOT/'bs512-full-rdma31.5-2'
assert (CASE/'task-launch-audit-summary.json').is_file()
plogs=[]
for rank in (0,1):
    audit=[json.loads(line) for line in (CASE/f'rank{rank}/task-launches.jsonl').read_text().splitlines()]
    pid=audit[0]['pid'];paths=[]
    for directory in (Path('/root/ascend/log/run/plog'),Path('/root/ascend/log/debug/plog')):
        paths.extend(directory.glob('plog-'+str(pid)+'_*.log'))
    for path in sorted(paths,key=lambda item:item.stat().st_mtime,reverse=True)[:4]:
        lines=path.read_bytes()[-2*1024*1024:].decode(errors='replace').splitlines()
        hits=[line[:650] for line in lines if re.search(r'Stream synchronize timeout|current task|PrintStreamTimeoutSnapshotInfo|sqHead|sq_head|pcStart|current_pc|kernelName|kernel_name|first_error',line,re.I)]
        if hits:plogs.append({'rank':rank,'pid':pid,'file':path.name,'evidence':hits[:8]})
tool_roots=[Path('/usr/local/Ascend/cann-9.3.0')/path for path in ('tools/bisheng_compiler/bin','compiler/ccec_compiler/bin',
            'x86_64-linux/compiler/ccec_compiler/bin','x86_64-linux/tools/bisheng_compiler/bin')]
tools=[]
for directory in tool_roots:
    if directory.is_dir():
        tools.extend(path for path in directory.glob('*objdump*') if path.is_file() and os.access(path,os.X_OK))
tools=sorted({path.resolve() for path in tools},key=str)
binary=ROOT/'dispatch-build/ubx_clock_wait.o';disassembly=[]
for tool in tools[:3]:
    result=subprocess.run([str(tool),'-d',str(binary)],capture_output=True,text=True,timeout=25)
    saved=CASE/('clock-wait-'+tool.name+'.disassembly.txt');saved.write_text(result.stdout+result.stderr)
    item={'tool':str(tool),'exit_code':result.returncode,'saved':str(saved)}
    if result.returncode:item['error']=result.stderr.strip()[:300]
    else:
        lines=result.stdout.splitlines();symbols=[(index,line) for index,line in enumerate(lines) if re.search(r'<[^>]*TileXRClockSleepAt[^>]*>:',line)]
        item['sleep_symbols']=[line[:180] for _,line in symbols][:4]
        if symbols:
            start=symbols[0][0]+1;body=[]
            for line in lines[start:]:
                if re.search(r'^[0-9a-fA-F]+\s+<[^>]+>:',line):break
                if line.strip():body.append(line)
            item['sleep_instruction_lines']=len(body);item['sleep_loop_excerpt']=body[-18:-9]
            item['clock_counter_instruction_count']=sum(bool(re.search(r'SYS.?CNT|CNTVCT|CNT[P]?CT|SYSTEM.?CYCLE',line,re.I)) for line in body)
    disassembly.append(item)
    if result.returncode==0 and item.get('sleep_symbols'):break
print(json.dumps({'saved_only':True,'npu_work_launched':False,'plogs':plogs,'objdump_tools':[str(path) for path in tools],
                  'clock_binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'disassembly':disassembly},separators=(',',':')))

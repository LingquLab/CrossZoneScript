"""Inspect the NIC's loaded modules and timeout-related module parameters; never write settings."""
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess

related=re.compile(r'rto|ack|retry|resend|timeout|roce',re.I)
stack=re.compile(r'hrdma|roce|hinic|hisdk|hns|hw_ub',re.I)
nics=[];owners=set()
for nic in sorted(Path('/sys/class/infiniband').iterdir()):
    module=nic/'device/driver/module'
    name=module.resolve().name if module.exists() else None
    if name:owners.add(name)
    nics.append({'name':nic.name,'pci':(nic/'device').resolve().name,'owner_module':name})
modules=[]
for module in sorted(Path('/sys/module').iterdir()):
    if module.name not in owners and not stack.search(module.name):continue
    assert len(modules)<32
    parameters={};unreadable=[]
    for field in sorted((module/'parameters').glob('*')):
        if not related.search(field.name):continue
        try:parameters[field.name]=field.read_text().strip()[:160]
        except OSError:unreadable.append(field.name)
    descriptions=[]
    executable=shutil.which('modinfo')
    if executable:
        result=subprocess.run([executable,'-p',module.name],capture_output=True,text=True,timeout=8)
        descriptions=[line[:240] for line in result.stdout.splitlines() if related.search(line)][:12]
    version=module/'version'
    modules.append({'module':module.name,'version':version.read_text().strip() if version.is_file() else None,
                    'parameters':parameters,'unreadable':unreadable,'parameter_descriptions':descriptions})
providers=[]
for path in sorted(Path('/etc/libibverbs.d').glob('*.driver')):
    if path.stat().st_size>16384:continue
    for line in path.read_text(errors='replace').splitlines():
        match=re.fullmatch(r'\s*driver\s+([\w.-]+)\s*',line)
        if match and stack.search(match[1]):providers.append({'file':path.name,'driver':match[1]})
driver=Path('/usr/local/Ascend/driver/version.info')
versions=[line.strip() for line in driver.read_text(errors='replace').splitlines()
          if re.match(r'^(Version|ascendhal_version|Innerversion)=',line)] if driver.is_file() else []
print(json.dumps({'hostname':socket.gethostname(),'nics':nics,'modules':modules,'provider_configs':providers,
                  'driver_version':versions},separators=(',',':')))

"""Read NIC/NPU PCI ancestry and version metadata; no device workloads or mutations."""
import json
from pathlib import Path
import re
import socket
import subprocess
import sys


def small(path):
    try:return path.read_text(errors='replace').strip()
    except OSError:return None


def pci_chain(path):
    return [part for part in path.resolve().parts if re.fullmatch(r'[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]',part)]


def main():
    nics=[]
    for nic in sorted(Path('/sys/class/infiniband').iterdir()):
        device=(nic/'device').resolve();driver=device/'driver'
        ports=[]
        for port in sorted((nic/'ports').iterdir()):
            ports.append({'port':port.name,'state':small(port/'state'),'link':small(port/'phys_state'),
                          'rate':small(port/'rate'),'link_layer':small(port/'link_layer')})
        nics.append({'name':nic.name,'pci':device.name,'driver':driver.resolve().name if driver.exists() else None,
                     'vendor':small(device/'vendor'),'device':small(device/'device'),'numa':small(device/'numa_node'),
                     'pci_chain':pci_chain(device),'ports':ports})
    assert len(nics)<=16
    mapping=[];query={'exit_code':None}
    try:
        result=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=25)
        query['exit_code']=result.returncode
        # The wrapper saves this bounded raw capture locally and exports only selected fields.
        sys.stderr.write(result.stdout[:65536])
        current=None
        for line in result.stdout.splitlines():
            match=re.search(r'^\|\s*(\d+)\s+(?:Ascend|910|950)',line)
            if match:current=int(match.group(1))
            addresses=re.findall(r'\b[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]\b',line)
            if addresses and current is not None:
                mapping.append({'device':current,'pci':addresses[0].lower()});current=None
        assert len(mapping)<=32
    except (OSError,subprocess.TimeoutExpired) as exc:query['error']=type(exc).__name__
    # Missing table mappings remain explicit. Sysfs still exposes the physical PCI devices.
    if not mapping:
        devices=[]
        for p in sorted(Path('/sys/bus/pci/devices').iterdir()):
            driver=p/'driver';name=driver.resolve().name if driver.exists() else ''
            if 'devdrv' in name or name in ('drv_pcie_host','ascend'):
                devices.append({'device':None,'pci':p.name.lower(),'driver':name})
        mapping=devices[:32]
    for npu in mapping:
        path=Path('/sys/bus/pci/devices')/npu['pci'];chain=pci_chain(path);npu['pci_chain']=chain
        scored=[]
        for nic in nics:
            other=nic['pci_chain'];shared=0
            for a,b in zip(chain,other):
                if a.lower()!=b.lower():break
                shared+=1
            if shared:scored.append((len(chain)+len(other)-2*shared,nic['name'],chain[shared-1]))
        if scored:
            distance=min(v[0] for v in scored)
            npu['nearest_nics_by_pci_ancestry']=[{'name':name,'shared_bridge':bridge,'pci_hops':hops}
                                               for hops,name,bridge in scored if hops==distance]
        else:npu['nearest_nics_by_pci_ancestry']=[]
    verbs={}
    if nics:
        try:
            r=subprocess.run(['ibv_devinfo','-d',nics[0]['name']],capture_output=True,text=True,timeout=15)
            verbs={'nic':nics[0]['name'],'exit_code':r.returncode,'fields':[l.strip() for l in r.stdout.splitlines()
                   if re.match(r'\s*(fw_ver|vendor_id|vendor_part_id|active_mtu|transport):',l)][:8]}
        except (OSError,subprocess.TimeoutExpired) as exc:verbs={'error':type(exc).__name__}
    version=small(Path('/usr/local/Ascend/driver/version.info')) or ''
    versions=[line for line in version.splitlines() if re.match(r'(Version|ascendhal_version|Innerversion)=',line)]
    row={'hostname':socket.gethostname(),'nics':nics,'npu_query':query,'npu_mapping':mapping,
         'verbs_sample':verbs,'driver_version':versions,'scope':'PCI ancestry and link state; does not establish UB fabric switch routing'}
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()

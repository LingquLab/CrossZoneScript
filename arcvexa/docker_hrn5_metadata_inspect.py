"""只读核对hrn5 provider依赖、配置及设备关联，不加载provider或运行设备任务。"""
import docker_hccp_metadata_inspect as inspector

inspector.REMOTE = r'''
import json,re,subprocess
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
receipt=json.loads((root/'.arcvexa/docker-validation'/runtime/'urma-tid-probe.json').read_text())
assert receipt['owned_container_stopped'] and receipt['devices_passed']==[0,1]
provider=Path('/usr/lib64/libhrn5-rdmav34.so')
configuration=Path('/etc/libibverbs.d/hrn5.driver')
assert provider.is_file() and configuration.is_file()
def command(argv):
    p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    assert p.returncode==0
    return p.stdout.decode(errors='replace')
dynamic=command(['readelf','-d',str(provider.resolve())])
symbols=command(['readelf','--version-info',str(provider.resolve())])
linked=command(['ldd',str(provider.resolve())])
package=command(['rpm','-qf',str(provider.resolve())]).strip()
entries=[]
for node in sorted(Path('/sys/class/infiniband_verbs').glob('uverbs*'))[:16]:
    device=node/'ibdev'
    entries.append(dict(node=node.name,ibdev=device.read_text().strip() if device.is_file() else None,
                        sysfs_target=str(node.resolve())))
config=configuration.read_text()
assert len(config)<4096
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,
    provider=str(provider.resolve()),provider_package=package,configuration_path=str(configuration),
    configuration=config.strip(),needed=re.findall(r'\(NEEDED\).*?\[([^\]]+)\]',dynamic),
    linked_libraries=linked.splitlines()[:24],required_versions=sorted(set(re.findall(r'Name: ([A-Z][A-Za-z0-9_.]+)',symbols)))[:32],
    uverbs_mapping=entries,previous_post_test_occupancy=receipt['post_test_occupancy']),ensure_ascii=True))
'''


if __name__ == '__main__':
    inspector.main(prefix='green-docker-hrn5-metadata')

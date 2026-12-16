# Copyright (c) 2026 TileXR Project.
# 返回混合地址的类型标签与端口数，供开发准确修复解析边界。
from remote_preflight import ns
import json,shlex
code="""import json
j=json.load(open('/etc/hccl_rootinfo.json'));r=j['rank_list'][0];rows=[]
for level in r['level_list']:
 for a in level['rank_addr_list']:
  rows.append({'type':a.get('addr_type'),'ports':a.get('ports'),'addr_length':len(a['addr'])})
print(json.dumps(rows))
"""
p=ns['cloud'](0,'python3 -c '+shlex.quote(code),capture_output=True,timeout=30)
assert p.returncode==0
print(p.stdout.decode(errors='replace').splitlines()[-1])

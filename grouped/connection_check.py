# Copyright (c) 2026 TileXR Project.
# 对失败的只读 SSH 查询保留有界错误，确认连接助手的运行目录。
from remote_preflight import ns,root,p
import json
r=ns['cloud'](0,'hostname',capture_output=True,timeout=40)
print(json.dumps({'cwd':str(root),'helper_exists':p.exists(),'code':r.returncode,'out':r.stdout.decode(errors='replace')[:150],'error':r.stderr.decode(errors='replace')[-1600:]}))
raise SystemExit(0 if r.returncode==0 else 2)

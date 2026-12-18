# Copyright (c) 2026 TileXR Project.
# 固定64P独立SDK分析工具，保持原始Host/kernel构建不变。
from connection import root,evidence
from pathlib import Path
import subprocess,json,sys
revision='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216';source=evidence/'sdk';source.mkdir(exist_ok=True);log=evidence/'sdk-stage.log'
def run(cmd):
 with log.open('ab') as f:p=subprocess.run(cmd,cwd=source,stdout=f,stderr=f,timeout=180)
 assert p.returncode==0,'SDK source stage failed'
if not (source/'.git').exists():run(['git','init']);run(['git','remote','add','origin','https://github.com/LingquLab/TileXR.git'])
run(['git','fetch','--depth=1','origin',revision]);run(['git','checkout','--detach',revision]);assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip()==revision
sys.path.insert(0,str(source/'tools/profiling/python'))
from tilexr_profiling.manifest import mapping_fingerprint
mapping=source/'src/collectives/kernels/tilexr_alltoall_a5.mapping.json'
print(json.dumps({'revision':revision,'mapping_fingerprint':mapping_fingerprint(mapping),'sdk_ready':True}))

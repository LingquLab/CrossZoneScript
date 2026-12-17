"""先发现运行中的兼容容器，再复用已验证产物准备跨 pod 用例，全程不启动 NPU。"""
import contextlib
import io
from pathlib import Path
import runpy
import sys
folder=Path(__file__).resolve().parent
sys.path.insert(0,str(folder))
from plan import BASE
output=io.StringIO()
with contextlib.redirect_stdout(output):
    runpy.run_path(str(folder/'inventory_green.py'),run_name='__main__')
(Path(BASE)/'inventory-stdout.log').write_text(output.getvalue(),encoding='utf-8')
runpy.run_path(str(folder/'prepare_green.py'),run_name='__main__')

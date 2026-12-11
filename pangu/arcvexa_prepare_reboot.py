"""先离线修复 Bridge 文件，再准备 ArcVexa、监控节点恢复并上传；不重启 Bridge、不运行算子。"""
from pathlib import Path
import runpy

root = Path(__file__).resolve().parents[1]
runpy.run_path(str(root / 'bridge/update_git_bash_transport_offline.py'), run_name='__main__')
runpy.run_path(str(root / 'pangu/arcvexa_reboot_stage.py'), run_name='__main__')

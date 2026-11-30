"""Read the first saved rank failures and current non-owning host occupancy; do not launch kernels."""
import json
import pathlib
import re

root=pathlib.Path.home()/'work/tilexr_moonep_validation/ma-2/24db130f6d8e22595d6a71eb0455e1943e793be0/dispatch-single-20261130-170932'
logs=[]
for path in sorted((root/'output').glob('launcher_rank_*.log')):
 lines=path.read_text(errors='replace').splitlines()
 selected=[s[:1000] for s in lines if re.search(r'Traceback|Error|failed|exception|not found|not support|RaInit',s,re.I)]
 if selected: logs.append({'rank_log':path.name,'errors':selected[:12]})
print(json.dumps({'read_only':True,'run_directory':str(root),'rank_errors':logs}))

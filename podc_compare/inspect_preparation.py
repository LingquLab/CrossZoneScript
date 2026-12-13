"""Read saved preparation records; never repeat transfer or compilation."""
from datetime import datetime,timezone
import json
from pathlib import Path
from transport import WORK,ROOT,inside

def main():
 p=WORK/'prepare-state.json'
 r=dict(stage='saved_offline_preparation_diagnostics',read_only=True,npu_operator_launched=False,observed_at_utc=datetime.now(timezone.utc).isoformat())
 assert p.is_file(),'No saved preparation state'
 state=json.loads(p.read_text(encoding='utf-8'));r['saved_state']=state
 r['pc_artifacts']=[dict(name=f.name,bytes=f.stat().st_size) for f in WORK.glob('*-source.tar.gz')]
 if state['stage'] in ('offline_build','offline_failed','offline_ready'):
  source='import pathlib,json\nroot=pathlib.Path('+repr(ROOT)+')\nrows=[]\nfor name in ["prepare-result.json","m256/prepare-result.json","m128/prepare-result.json"]:\n p=root/name\n if p.is_file():rows.append(dict(path=str(p),record=json.loads(p.read_text())))\nprint(json.dumps(dict(records=rows)))\n'
  try:r['server_records']=inside('7.248.102.57',source,25)
  except Exception as e:r['server_record_error']=str(e)[-1000:]
 print(json.dumps(r))

if __name__=='__main__':main()

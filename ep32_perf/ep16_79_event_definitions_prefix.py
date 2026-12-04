"""Save exact event capacity/index definitions before the authorized BS32 launch."""
import pathlib,json,re,time
EVENT_DIR=pathlib.Path('/root/deepep-build-validation/ep16-event-api-28d037d-host79-v1');ASC=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0/x86_64-linux/asc');event_definitions=[];begin=time.monotonic()
for path in ASC.rglob('*.h'):
 if time.monotonic()-begin>30:break
 if path.stat().st_size>1000000:continue
 lines=path.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if ('QUE_MAX_EVENT' in line and re.search(r'constexpr|const |#define',line)) or ('EventToIndex(' in line and not re.search(r'\+|return |assert|ASSERT',line)) or ('enum' in line and 'HardEvent' in line):
   event_definitions.append({'path':str(path),'line':i+1,'lines':lines[max(0,i-1):i+7]})
(EVENT_DIR/'capacity-and-index-definitions.json').write_text(json.dumps(event_definitions,indent=2))

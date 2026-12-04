"""Read exact target event-pool implementation before the independent P4 CPU build."""
import pathlib,json,re
EVENT_ROOT=pathlib.Path('/root/deepep-build-validation/ep16-event-api-28d037d-host79-v1')
EVENT_MATCHES=json.loads((EVENT_ROOT/'all-matches.json').read_text());EVENT_EVIDENCE=[]
for entry in EVENT_MATCHES:
 path=pathlib.Path(entry['path']);lines=path.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if re.search(r'EventToIndex\(|eventPool_\[|eventPool_ =|eventPool_\{|MAX_EVENT|EVENT_NUM|EVENT_ID_MAX|MAX_EVENT_ID|MAX_EVENT_NUM|eventPool_ \+|eventPool\[',line):
   EVENT_EVIDENCE.append({'path':str(path),'line':i+1,'excerpt':lines[max(0,i-2):i+7]})
(EVENT_ROOT/'capacity-excerpts.json').write_text(json.dumps(EVENT_EVIDENCE,indent=2))
EVENT_BRIEF=[]
for item in EVENT_EVIDENCE:
 if len(EVENT_BRIEF)<8 and ('EventToIndex' in '\n'.join(item['excerpt']) or 'MAX_EVENT' in '\n'.join(item['excerpt']) or 'EVENT_NUM' in '\n'.join(item['excerpt'])):
  EVENT_BRIEF.append({'path':item['path'],'line':item['line'],'text':' '.join(x.strip() for x in item['excerpt'])[:500]})

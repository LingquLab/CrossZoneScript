"""Read saved allocator evidence and exact direction/index/capacity definitions; no device call."""
import pathlib,json,re
D=pathlib.Path('/root/deepep-build-validation/ep16-event-api-28d037d-host79-v1');allmatches=json.loads((D/'all-matches.json').read_text());records=[]
for entry in allmatches:
 path=pathlib.Path(entry['path']);lines=path.read_text(errors='replace').splitlines()
 if 'tpipe' not in path.name and 'struct' not in path.name and 'common' not in path.name and 'utils' not in path.name:continue
 for i,line in enumerate(lines):
  if re.search(r'(inline.*EventToIndex|constexpr.*EVENT|constexpr.*Event|eventPool_\[|eventPool_.*=|MAX_EVENT|EVENT_NUM|MAX_EVENT_ID|HardEvent::MTE2_MTE3|HardEvent::MTE3_MTE2|MTE2_MTE3\s*=|MTE3_MTE2\s*=)',line):
   records.append({'path':str(path),'line':i+1,'lines':lines[max(0,i-1):i+7]})
# Prioritize the definition/limits over repeated uses; keep full bounded evidence local.
def priority(item):
 text=' '.join(item['lines'])
 patterns=[r'inline.*EventToIndex',r'(?:constexpr|const|define).*MAX_EVENT',r'(?:constexpr|const|define).*EVENT_NUM',r'eventPool_\[',r'MTE2_MTE3\s*=',r'MTE3_MTE2\s*=']
 return next((i for i,p in enumerate(patterns) if re.search(p,text)),len(patterns))
records.sort(key=lambda x:(priority(x),x['path'],x['line']))
(D/'capacity-selected.json').write_text(json.dumps(records,indent=2));selected=records[:16]
r={'status':'READ_ONLY_EVENT_CAPACITY_EVIDENCE','records':selected,'total_records':len(records),'evidence':str(D/'capacity-selected.json'),'no_device_launch':True};t=json.dumps(r,separators=(',',':'));assert len(t.encode())<20000;print(t)

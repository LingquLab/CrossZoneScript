"""Read existing build/JIT logs for resource diagnostics; no compile/device action."""
import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-216bf0c2e961-host79-v1');s=json.loads((R/'dispatch-state.json').read_text());assert s['status']=='PASSED_32'
records=[];scanned=0;totalbytes=0
for p in [R/'native-wheel.log',R/'BS32/process.stderr',R/'BS32/process.stdout',*list((R/'prompt-jit-cache').rglob('*.log'))]:
 if not p.is_file() or p.stat().st_size>15000000:continue
 scanned+=1;totalbytes+=p.stat().st_size
 for i,line in enumerate(p.read_text(errors='replace').splitlines()):
  if re.search(r'\bspill(?:ed|s)?\b|stack\s*(?:size|frame|usage|bytes)|register\s*(?:usage|count|size)|resource\s*(?:usage|report)|local\s+memory',line,re.I):records.append({'path':str(p),'line':i+1,'text':line[:260]})
r={'status':'READ_SAVED_COMPILER_RESOURCES','revision':s['revision'],'scanned_logs':scanned,'log_bytes':totalbytes,'matches':records[:12],'match_count':len(records),'resource_stack_spill':'not reported in inspected logs' if not records else 'raw diagnostic matches; kernel identity/units require interpretation','no_compile_or_device_launch':True,'evidence':str(R/'saved-resource-log-summary.json')};(R/'saved-resource-log-summary.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))

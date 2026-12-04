"""Read the already saved cast index with a smaller bounded summary."""
import pathlib,json
p=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1/cast-count-body-index.json');r=json.loads(p.read_text())
brief={'status':'SAVED_CAST_COUNT_BODY_INDEX','excerpts':r['excerpts'],'indices':[{'path':x['path'],'line_count':x['line_count'],'hits':x['hits'][:24]} for x in r['indices']],'evidence':str(p),'no_scan_compile_or_device_call':True}
t=json.dumps(brief,separators=(',',':'));assert len(t.encode())<18000;print(t)

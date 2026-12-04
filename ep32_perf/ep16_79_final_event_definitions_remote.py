"""Return only already saved target event definitions; no device or compile action."""
import pathlib,json
D=pathlib.Path('/root/deepep-build-validation/ep16-event-api-28d037d-host79-v1');p=D/'capacity-and-index-definitions.json';rows=json.loads(p.read_text());r={'status':'SAVED_EXACT_EVENT_DEFINITIONS','records':rows[:12],'total_records':len(rows),'evidence':str(p),'read_only':True,'no_device_launch':True};t=json.dumps(r,separators=(',',':'));assert len(t.encode())<14000;print(t)

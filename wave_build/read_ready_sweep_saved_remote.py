import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-p3-ready-replica-sweep-8c9e19e-v1')
out=dict(read_only=True,device_launch=False,test_reexecuted=False,root_exists=root.exists(),builds=[],cases=[])
for label in ('replicas4-plain-build','replicas16-plain-build','replicas16-timeline-build'):
 receipt=root/label/'prepare-receipt.json'
 if receipt.exists():
  p=json.loads(receipt.read_text());out['builds'].append(dict(variant=label,status=p.get('status'),phase=p.get('phase'),error_type=p.get('error_type'),checks=p.get('checks')))
receipt=root/'screen-receipt.json'
if receipt.exists():
 p=json.loads(receipt.read_text());out.update(status=p.get('status'),completed=p.get('completed'),planned=p.get('planned'),error_type=p.get('error_type'),error=p.get('error'))
 active=p.get('active');out['active']=dict(active,process_exists=(Path('/proc')/str(active['pid'])).exists()) if active else None
 for case in p.get('cases',[]):
  fields=('bs','variant','probe','status','mean_us','med_us','p99_us','clock_quality','exit_code','first_errors')
  row={k:case[k] for k in fields if k in case}
  if 'initial_probe_medians' in case:row['ready_probe_medians']=case['initial_probe_medians']
  if 'tail_medians' in case:row['tail_medians']=case['tail_medians']
  out['cases'].append(row)
text=json.dumps(out,separators=(',',':'));assert len(text.encode())<=3500;print(text)

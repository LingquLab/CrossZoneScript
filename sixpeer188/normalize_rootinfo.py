"""Keep the current aggregate EID and FM EIDs; remove covered singleton entries for the old parser."""
import hashlib,json,pathlib
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
p=root/'rootinfo-current.json';original=p.read_bytes()
receipt=json.loads((root/'rootinfo-current.receipt.json').read_text())
assert hashlib.sha256(original).hexdigest()==receipt['sha256']
data=json.loads(original)
def objects(value,key):
 if isinstance(value,dict):
  if key in value:yield value
  for child in value.values():yield from objects(child,key)
 elif isinstance(value,list):
  for child in value:yield from objects(child,key)
def prune(value,ids):
 if isinstance(value,dict):
  for child in value.values():prune(child,ids)
 elif isinstance(value,list):
  value[:]=[child for child in value if id(child) not in ids]
  for child in value:prune(child,ids)
ranks=list(objects(data,'device_id'));assert len(ranks)==16
for rank in ranks:
 entries=list(objects(rank,'addr'));assert len(entries)==8
 aggregate,=[entry for entry in entries if len(entry['ports'])==4]
 covered=set(aggregate['ports']);assert covered=={'1/4','1/7','1/6','1/5'}
 remove=[entry for entry in entries if len(entry['ports'])==1 and entry['ports'][0] in covered]
 assert len(remove)==4
 kept=[entry for entry in entries if entry not in remove]
 assert {entry['ports'][0] for entry in kept if len(entry['ports'])==1}=={'1/0','1/1','1/2'}
 before={(entry['addr'],tuple(entry['ports'])) for entry in kept}
 prune(rank,{id(entry) for entry in remove})
 after=list(objects(rank,'addr'))
 assert {(entry['addr'],tuple(entry['ports'])) for entry in after}==before
 ports=[port for entry in after for port in entry['ports']]
 assert len(ports)==len(set(ports))
raw=(json.dumps(data,indent=2)+'\n').encode();out=root/'rootinfo-compatible.json'
with out.open('xb') as f:f.write(raw)
result={'source_sha256':receipt['sha256'],'path':str(out),'sha256':hashlib.sha256(raw).hexdigest(),'rank_count':16,'kept_eids_per_rank':4,'aggregate_ports':['1/4','1/7','1/6','1/5'],'changed_addresses':0}
(root/'rootinfo-compatible.receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

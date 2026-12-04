"""Count saved receiver events and compare same-core boundaries; no device launch."""
import pathlib,json,struct,collections,statistics,csv
R=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1');O=R/'full-stage/output';assert json.loads((R/'full-stage/state.json').read_text())['status']=='TILEXR_FULL_STAGE_CORRECT'
def group(core):return 'core40' if core==40 else 'receiver_lower' if core<40 else 'receiver_upper'
def stats(v):return {'n':len(v),'mean':statistics.mean(v),'min':min(v),'max':max(v)} if v else None
rows=[]
for rank in range(16):
 d=O/f'rank{rank}';rounds=[json.loads(x) for x in (d/'rounds.jsonl').read_text().splitlines()]
 with (d/'events.bin').open('rb') as f:
  for sample,item in enumerate(rounds[10:]):
   for core in range(24,56):
    offset,count=item['event_ranges'][core];f.seek(offset);events=list(struct.iter_unpack('<QQ',f.read(count*16)));by=collections.defaultdict(list)
    for packed,tick in events:by[packed&65535].append((tick,(packed>>16)&65535,(packed>>32)&255,(packed>>40)&255))
    assert len(by[13])==len(by[1142])==len(by[1004])==len(by[1005])==1
    tasks=by[13][0][1];issued=by[1142][0][1];loads=len(by[1141]);chunks=[x[2] for x in by[64]]
    assert tasks==issued==loads==sum(chunks) and len(by[64])==len(by[65]) and all(1<=n<=4 for n in chunks)
    begin=by[1004][0][0];end=by[1142][0][0];assert end<=by[1005][0][0]
    ready=by[1140][0][0] if by[1140] else None;assert len(by[1140])==(1 if tasks else 0)
    rows.append(dict(rank=rank,sample=sample,core=core,group=group(core),tasks=tasks,issued=issued,load_events=loads,issue_chunks=len(chunks),chunk_n=chunks,receive_to_first_ready_ticks=None if ready is None else ready-begin,first_ready_to_payload_issued_ticks=None if ready is None else end-ready,watchend_minus_payload_ticks=by[1005][0][0]-end,reuse_begin_events=len(by[1002]),reuse_end_events=len(by[1003])))
G=[]
for g in ['receiver_lower','receiver_upper','core40']:
 a=[x for x in rows if x['group']==g];G.append({'group':g,'records':len(a),'tasks':stats([x['tasks'] for x in a]),'load_events_total':sum(x['load_events'] for x in a),'issue_chunks_total':sum(x['issue_chunks'] for x in a),'chunk_n_histogram':dict(sorted(collections.Counter(n for x in a for n in x['chunk_n']).items())),'first_ready_to_payload_issued_us':stats([x['first_ready_to_payload_issued_ticks']/1000 for x in a if x['first_ready_to_payload_issued_ticks'] is not None]),'watchend_minus_payload_ticks':stats([x['watchend_minus_payload_ticks'] for x in a]),'reuse_events_total':sum(x['reuse_begin_events'] for x in a)})
P=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e18443d79073-host79-v1');files=list((P/'outputs').glob('ep16-P0-e18443d-BS32-*/case_00000/normal/ll_reference_profile/dispatch/rank_*/sample_*.json'));assert len(files)==48
pointrows=[]
for file in files:
 item=json.loads(file.read_text())
 for core in item['cores']:
  if core['core']<24:continue
  p=core['points'];ready=p.get('first_data_ready',0)
  if ready:pointrows.append({'group':group(core['core']),'ticks':p['payloads_issued']-ready})
DG=[{'group':g,'first_ready_to_watchend_us':stats([x['ticks']/1000 for x in pointrows if x['group']==g])} for g in ['receiver_lower','receiver_upper','core40']]
(R/'full-stage/receiver-event-counts-per-core.json').write_text(json.dumps(rows,indent=2))
r={'status':'SAVED_EVENTS_COUNTED','tilexr':G,'tilexr_total_tasks':sum(x['tasks'] for x in rows),'tilexr_total_LoadIssued':sum(x['load_events'] for x in rows),'count_consistency':'PlanEnd.tasks == PayloadsIssued.issued == count(LoadIssued) == sum(LocalIssueBegin.n), every receiver capture','deepep':DG,'missing':['DeepEP task/ready-batch/LoadIssued counts: StageTrace discards event arguments and per-token events','actual readyCount per sampled flag batch: TileXR only logs issue chunks <=4','receiver per-slot Acquire/WaitLoad/Record begin/end: no dedicated trace sites'],'limits':'DeepEP payloads_issued point is WatchEnd, TileXR end is ReceiverPayloadsIssued immediately before WatchEnd; output count1 inferred from exact fixed source, not separately recorded OutputDense argument; 1GHz assumed; no device launch','evidence':str(R/'full-stage/receiver-event-counts-per-core.json')}
(R/'full-stage/receiver-event-counts-summary.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))

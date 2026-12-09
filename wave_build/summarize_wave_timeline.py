"""Within-rank epochs only; group completion observations are upper bounds."""
import statistics

def summarize_profiles(profiles):
 assert len(profiles)==16
 waves=[[] for _ in range(8)];mem=[];groups={}
 for p in profiles:
  assert p['schema']==4 and p['cycles_per_second']==1000000000 and len(p['records'])==224
  for r in p['records']:groups.setdefault((r[1],r[0]),[]).append(r)
 def maximum(rows,w,f):return max((r[16+w*20+f] for r in rows),default=0)
 def med(values):return round(statistics.median(values),3) if values else None
 for rows in groups.values():
  assert len(rows)==56
  start=min(r[4] for r in rows);ns=rows[0][6];fm=3*rows[0][7]
  sender=[r for r in rows if r[2]<fm];clos=[r for r in rows if fm<=r[2]<ns];reducers=[r for r in rows if r[2]>ns];agg=next(r for r in rows if r[2]==ns)
  c0=next(r for r in rows if r[2]==0)
  mem.append([x/1000 for x in c0[8:11]]+[c0[11]])
  for w in range(8):
   for r in reducers:
    assert all(not r[16+w*20+10+g] or r[16+w*20+13+g]>=r[16+w*20+10+g] for g in range(3))
   issue=[maximum(reducers,w,10+g) for g in range(3)];complete=[maximum(reducers,w,13+g) for g in range(3)]
   # Every issue must have a subsequent existing synchronization observation.
   assert all(not a or b>=a for a,b in zip(issue,complete))
   values=[maximum(sender,w,1),agg[16+w*20+7],maximum(reducers,w,4),maximum(reducers,w,5),agg[16+w*20+9],min((r[16+w*20+2] for r in clos if r[16+w*20+2]),default=0),maximum(clos,w,3),agg[16+w*20+8],maximum(reducers,w,6)]
   relative=[(v-start)/1000 if v else None for v in values]
   relative += [(max(issue)-min(issue))/1000 if all(issue) else None,(max(complete)-min(complete))/1000 if all(complete) else None]
   waves[w].append(relative)
 return dict(ranks=16,retained_epochs=4,columns=['fm_send_return','incoming0_observed','partial_issue_end','partial_marker_done_upper','join_observed','clos_send_begin','clos_send_return','incoming1_observed','final_issue_end','group_issue_spread','group_completion_observation_spread'],wave_medians=[[med([row[i] for row in values if row[i] is not None]) for i in range(11)] for values in waves],mem_core0_publish_medians=dict(zip(['payload_wait_us','marker_submit_us','marker_wait_us','calls'],[med([row[i] for row in mem]) for i in range(4)])),completion_semantics='Group output completion timestamps are upper bounds observed at existing slot-reuse waits or PartialDone marker completion. Their spread is not exact hardware completion spread. Send return is submission/publication return, not remote arrival. Times share a within-rank origin; ranks are never subtracted.')

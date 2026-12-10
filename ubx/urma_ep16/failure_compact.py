"""Read saved failure and current occupancy; retain full evidence locally and export a compact summary."""
import collections,contextlib,io,json
from pathlib import Path
import failure,occupancy,runtime_failure


def capture(module):
 output=io.StringIO()
 with contextlib.redirect_stdout(output):module.main()
 return json.loads(output.getvalue())


def main():
 evidence=capture(failure);status=capture(occupancy)
 Path('urma-failure-compact-full.json').write_text(json.dumps(dict(evidence=evidence,occupancy=status)),encoding='utf-8')
 remote=evidence['remote'];rows=remote['validation_failures']
 patterns=collections.Counter()
 for row in rows.values():patterns.update(row.get('nda_cq_snapshot_patterns',{}))
 output=dict(phase=remote['phase'],green_errors=evidence['green_errors'][-2:],
  worker_error_patterns=list(dict.fromkeys(message for messages in remote['worker_errors'].values() for message in messages))[:4],
  ranks_columns=['rank','output_matches','invalid_cores','urma_pending','urma_cqe_errors','nda_timeouts'],
  ranks=[[int(name[4:]),r['output_matches'],r['invalid_core_count'],r.get('urma_queues',{}).get('pending'),
    r.get('urma_cqe_error_count'),r.get('nda_cq_timeout_count')] for name,r in sorted(rows.items(),key=lambda item:int(item[0][4:]))],
  nda_snapshots=dict(patterns),controller=remote['controller'][-2:],clock_error_ranks=len(remote['clock_errors']),clock_error_patterns=list(dict.fromkeys(m for rows in remote['clock_errors'].values() for m in rows))[:3],
  summary=remote['summary'],trace=remote['trace'],active=remote['active'],clock_models=remote['clock_models'],rank_logs=remote['rank_logs'],
  occupancy=[dict(busy=[d['device'] for d in status[k]['devices'] if d['state']=='busy'],
   unknown=[d['device'] for d in status[k]['devices'] if d['state']=='unknown']) for k in ('first','second')],
  cleanup=status.get('retained_cleanup'))
 field_rows=[dict(rank=int(name[4:]),**r['output_fields']) for name,r in sorted(rows.items()) if 'output_fields' in r]
 if field_rows:
  output['output_field_totals']={k:sum(r[k] for r in field_rows) for k in ('rows','hidden_bad_rows','weights_bad_rows','identity_bad_rows')}
  output['first_rank_output_fields']=field_rows[0]
 if any('507046' in message for message in output['worker_error_patterns']):
  runtime=capture(runtime_failure)
  output['runtime']={'matching_worker_plogs':runtime['matching_worker_plogs'],
   'plogs':[dict(file=row['file'],errors=row['errors'][:6]) for row in runtime['plogs'][:1]]}
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<6500
 print(text)


if __name__=='__main__':main()

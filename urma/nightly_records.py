"""为逐例和批量调度写入相同格式的JSON检查点与CSV；不运行设备代码。"""
import csv
import json
import time


def atomic(path,value):
    temp=path.with_suffix(".tmp");temp.write_text(json.dumps(value,indent=2));temp.replace(path)


def save_records(work,report,expected):
    records=report['cases']
    passed=[name for name,row in records.items() if row['status']=='PASS']
    failed=[name for name,row in records.items() if row['status']=='FAIL']
    report.update(passed_cases=passed,failed_cases=failed,cases_passed=len(passed),cases_failed=len(failed),
                  cases_pending=expected-len(passed)-len(failed),updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
    report['cases_carried']=sum(records[name].get('measured_deployment_id',report.get('deployment_id'))!=report.get('deployment_id') for name in passed)
    atomic(work/'summary.json',report)
    atomic(work/'failures.json',[dict(name=name,**row) for name,row in records.items() if row['status'] in ('FAIL','BLOCKED')])
    with (work/'results-csv.tmp').open('w',newline='',encoding='utf-8') as f:
        writer=csv.writer(f)
        writer.writerow(['case','phase','world','bs','row_bytes','jetty','group_mode','transport','target_mte_pct',
                         'actual_mte_pct','hidden','pack','pause_us','warmup','samples','mean_us','status','attempts','p50_us','clos_gb_s_per_card','fullmesh_gb_s_per_card',
                         'total_gb_s_per_card','burst_mean_total_gb_s_per_card','burst_active_total_gb_s_per_card','burst_tail_us','burst_doorbells_per_rank','payload_bytes','urma_bytes','mte_bytes','wall_seconds','reason','measured_deployment_id','measured_run_id'])
        for name,row in records.items():
            metrics=row.get('metrics',{});bw=metrics.get('bandwidth_gb_s_per_rank',{});config=row.get('config',{})
            path=config.get('mesh_transport','');target=0 if path=='all_urma' else 100 if path=='all_mem' else int(path[9:]) if path.startswith('all_mixed') else None
            payload=metrics.get('payload_bytes',{}).get('total')
            mem=sum(metrics.get(key,{}).get('mem',0) for key in ('clos_transport_bytes','mesh_transport_bytes'))
            urma=sum(metrics.get(key,{}).get('urma',0) for key in ('clos_transport_bytes','mesh_transport_bytes'))
            writer.writerow([name,row['phase'],row['nodes']*8,config.get('bs'),config.get('row_bytes'),row['qps'],
                             config.get('group_mode'),path,target,100*mem/payload if payload else None,
                             config.get('hidden'),config.get('pack'),config.get('pause_us',0),config.get('warmup',5),config.get('samples',5),metrics.get('mean_us'),row['status'],row['attempts'],metrics.get('p50_us'),
                             *[bw.get(plane,{}).get('p50') for plane in ('clos','fullmesh','total')],
                             *[metrics.get('stage_summary',{}).get(key) for key in ('eff_total_bw_gbs','active_total_bw_gbs','tail_us','doorbells_per_rank')],
                             payload,urma,mem,row.get('wall_seconds'),row.get('reason'),row.get('measured_deployment_id'),row.get('measured_run_id')])
    (work/'results-csv.tmp').replace(work/'results.csv')

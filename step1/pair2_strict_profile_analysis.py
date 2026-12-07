"""Schema1 pair2_strict scalar-observed intervals. Issue spans are not DMA completions."""
import csv
from pathlib import Path
import statistics as st

COUNTS={'metadata_reads':6,'selected_rows':7,'partial_tasks':21,'final_tasks':27,
        'member_packets':36,'direct_packets':37,'metadata_rows':38,'local_reads':39,'remote_reads':40,'weight_tasks':41,'control_frames':56,'control_poll_calls':59,'control_body_reads':61,'forward_tasks':63}
TICKS={'metadata':5,'pipe_init':8,'send_drain':12,'member_issue':9,'local_issue':10,'clos_issue':11,
       'recv_init':14,'partial_metadata':15,'owner_prefetch':16,'partial_probe':18,'partial_empty_probe':19,
       'partial_reduce':20,'final_probe':24,'final_empty_probe':25,'final_reduce':26,'finish':29,'state':30,
       'load_issue':49,'vector_issue':50,'pack_issue':51,'output_issue':52,'clear_issue':53,'control_poll':57,'control_empty':58,'control_body':60,'forward':62}

def triple(values):return [round(f(values),4) for f in (min,st.median,max)]

def pipes(path):
    for p in sorted(Path(path).rglob('kernel_details.csv')):
        with p.open(encoding='utf-8-sig',newline='') as f:
            rows=[r for r in csv.DictReader(f) if any('combine_ep16_pair2_strict_jit' in str(v) for v in r.values())]
        if not rows:continue
        assert len(rows)==50
        out={}
        for key in rows[0]:
            if not any(word in key.lower() for word in ('vec','scalar','mte','stall')):continue
            try:out[key]=round(st.mean(float(r[key].strip().rstrip('%')) for r in rows[40:50]),5)
            except (ValueError,AttributeError):pass
        return out
    return {}


def record(cube,rank,bs,durations,hz,fm_cores=16):
    assert len(cube)==64 and len(durations)==50 and fm_cores==16 and hz>0
    valid=[r for bank in cube for r in bank if r[0]==1]
    assert valid,'No complete profile rows'
    end=max(r[45] for r in valid)
    for gen in range(end-49,end+1):
        rows=cube[gen&63]
        assert len(rows)==56
        for c,r in enumerate(rows):
            assert len(r)==64 and r[0]==1 and r[42:47]==[rank,c,bs,gen,fm_cores],(rank,c,gen,r[42:47])
    scale=hz/1_000_000
    per_core=[{} for _ in range(56)];envelopes=[];role_ends=[];critical=[]
    for gen in range(end-9,end+1):
        rows=cube[gen&63];origin=min(r[1] for r in rows)
        envelopes.append((max(r[31] for r in rows)-origin)/scale)
        critical.append(max(range(56),key=lambda c:rows[c][31]))
        ends=[max(r[13] for r in rows[:fm_cores]),max(r[13] for r in rows[fm_cores:28]),
              max(r[22] for r in rows[28:]),max(r[28] for r in rows[fm_cores:])]
        role_ends.append([(t-origin)/scale for t in ends])
        for c,r in enumerate(rows):
            assert r[1]<=r[2]<=r[3]<=r[31]
            values=dict(control_publish=(r[55]-r[54])/scale,init=(r[2]-r[1])/scale,credit=(r[3]-r[2])/scale,
                        end_rel=(r[31]-origin)/scale,finish=r[29]/scale,state=r[30]/scale)
            if c<28:
                assert r[4]<=r[13]
                values['send']=(r[13]-r[4])/scale
            if c>=28:
                assert r[17]<=r[22]
                values['partial_total']=(r[22]-r[17])/scale
                values['partial_end_minus_last_send']=(r[22]-max(ends[:2]))/scale
            if c>=fm_cores:
                assert r[23]<=r[28]
                values['final_total']=(r[28]-r[23])/scale
                values['final_end_minus_last_send']=(r[28]-max(ends[:2]))/scale
                values['final_end_minus_last_partial']=(r[28]-ends[2])/scale
            for key,i in TICKS.items():values[key]=r[i]/scale
            for key,i in COUNTS.items():values[key]=r[i]
            for key,i in [('first_member_ready_rel',32),('last_member_ready_rel',33),('first_final_ready_rel',34),('last_final_ready_rel',35)]:
                if r[i]:values[key]=(r[i]-origin)/scale
            for key,v in values.items():per_core[c].setdefault(key,[]).append(v)
    # Per-role min/median/max are taken after averaging each core's tail10 values.
    roles={}
    for role,indices in [('publishers',range(6)),('fm',range(fm_cores)),('clos',range(fm_cores,28)),('partial',range(28,56)),('final',range(fm_cores,56))]:
        keys=set().union(*(set(per_core[c]) for c in indices))
        roles[role]={key:triple([st.mean(per_core[c][key]) for c in indices if key in per_core[c]]) for key in sorted(keys)}
    return dict(rank=rank,iterations=[40,49],generations=[end-9,end],tick_hz=hz,kernel10_us=st.mean(durations[40:50]),
                envelope_us=st.mean(envelopes),roles=roles,critical_cores=critical,
                role_end_order=['fm_send','clos_send','partial','final'],role_end_rel_us=[st.mean(x[i] for x in role_ends) for i in range(4)],
                critical_core=max(range(56),key=lambda c:st.mean(per_core[c]['end_rel'])),
                core_end_rel_us=[st.mean(per_core[c]['end_rel']) for c in range(56)],
                note='Issue counters include submission/backpressure; overlapping spans cannot be added as exclusive pipe time')

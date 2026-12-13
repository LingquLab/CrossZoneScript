# 由固定E384诊断只读入口缩进注入main；仅同一run的worker日志和计时失败文件清单。
worker_log=root/'worker.log'
excerpt=[]
if worker_log.is_file():
    with worker_log.open('rb') as stream:
        beginning=stream.read(65536)
        stream.seek(max(0,worker_log.stat().st_size-16384));ending=stream.read(16384)
    for region,chunk,limit in [('begin',beginning,6),('end',ending,10)]:
        candidates=[]
        for line in chunk.decode('utf-8',errors='replace').splitlines():
            if line.lstrip().startswith('{'):
                try:
                    value=json.loads(line)
                    selected={k:value[k] for k in ('event','status','case','timer','rank','ranks','error','reason') if k in value}
                    if selected:candidates.append(safe(json.dumps(selected),300))
                except ValueError:continue
            elif re.search(r'(?i)JIT|compil|warmup|clock|HCCL|URMA|Error|timeout|Launch|Running|warning|File ["\x27].*, line',line):
                candidates.append(safe(line,300))
        chosen=candidates[:limit] if region=='begin' else candidates[-limit:]
        excerpt.extend(dict(region=region,text=line) for line in chosen)
r['worker_boundary_excerpt']=excerpt
r['diagnostic_file_inventory']=[dict(name=p.name,bytes=p.stat().st_size) for p in sorted((root/'samples').glob('combine-timer-invalid-rank*.json'))[:8]]

"""为本任务选择不与Linux客户端临时端口范围相交的bootstrap服务端口。"""


def allocation_code(case_count):
    assert type(case_count) is int and 1<=case_count<=32
    return f"""ephemeral_low,ephemeral_high=map(int,pathlib.Path('/proc/sys/net/ipv4/ip_local_port_range').read_text().split())
assert 0<ephemeral_low<=ephemeral_high<65536
port_span={case_count*2+123}
ranges=[(10000,min(32000,ephemeral_low-port_span-1)),(max(20000,ephemeral_high+1),65535-port_span)]
seed=int(uuid.uuid4().hex[:8],16);found=False
for low,high in ranges:
    if high<low:continue
    for attempt in range(128):
        port=low+(seed+attempt*257)%(high-low+1)
        try:
            for offset in [x for i in range({case_count}) for x in (i*2,i*2+123)]:
                assert not ephemeral_low<=port+offset<=ephemeral_high
                with socket.socket() as check:check.bind((HOST,port+offset))
            found=True;break
        except OSError:continue
    if found:break
if not found:raise RuntimeError('no bootstrap service block outside client ephemeral range')"""


def adapt_controller(controller,case_count):
    start="for _ in range(32):"
    end="else:raise RuntimeError('no bootstrap port range available')"
    assert controller.count(start)==controller.count(end)==1
    first=controller.index(start);last=controller.index(end)+len(end)
    controller=controller[:first]+allocation_code(case_count)+controller[last:]
    old="print(json.dumps(dict(run_id=run_id,control=str(control),bootstrap_port=port)))"
    assert controller.count(old)==1
    controller=controller.replace(old,"print(json.dumps(dict(run_id=run_id,control=str(control),bootstrap_port=port,bootstrap_port_policy='outside-client-ephemeral-range',client_ephemeral_range=[ephemeral_low,ephemeral_high])))")
    old="config={k:initialized[k] for k in ('run_id','control','bootstrap_port')}"
    assert controller.count(old)==1
    return controller.replace(old,"config={k:initialized[k] for k in ('run_id','control','bootstrap_port','bootstrap_port_policy','client_ephemeral_range')}")

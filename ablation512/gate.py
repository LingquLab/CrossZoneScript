"""Proven all-card inventory parser shared with rr32."""
import re

def inventory(text, rc):
    """只从同次完整快照识别明确空闲；缺失设备、错误返回或未知格式均不放行。"""
    detected = set()
    processes = {i: [] for i in range(8)}
    memory = {i: None for i in range(8)}
    active = None
    for line in text.splitlines():
        if 'Process id' in line:
            active = None
        device = re.match(r'^\|\s*(\d+)\s*\|\s*Ascend', line)
        if device:
            active = int(device.group(1))
            detected.add(active)
        if active in memory and line.startswith('|'):
            pairs = re.findall(r'(\d+)\s*/\s*(\d+)', line)
            if pairs and int(pairs[-1][1]) > 0:
                memory[active] = dict(used_MB=int(pairs[-1][0]), total_MB=int(pairs[-1][1]))
        proc = re.match(r'^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+)\|\s*([0-9.]+)\s*\|', line)
        if proc and int(proc.group(1)) in processes:
            processes[int(proc.group(1))].append(dict(pid=int(proc.group(2)),
                name=proc.group(3).strip(), memory_MB=float(proc.group(4))))
    explicit = {int(m.group(1)) for m in re.finditer(r'No running processes found in NPU\s+(\d+)\s', text)}
    cards = []
    for i in range(8):
        known = rc == 0 and i in detected and 'Process id' in text
        state = 'busy' if known and processes[i] else (
                'idle' if known and i in explicit else 'indeterminate')
        cards.append(dict(device=i, state=state, processes=processes[i],
            process_memory_total_MB=sum(x['memory_MB'] for x in processes[i]), hbm=memory[i],
            explicit_no_running_processes=i in explicit))
    return dict(cards=cards, idle_devices=[x['device'] for x in cards if x['state'] == 'idle'],
                indeterminate_devices=[x['device'] for x in cards if x['state'] == 'indeterminate'],
                selected_device=1, selected_state=cards[1]['state'])

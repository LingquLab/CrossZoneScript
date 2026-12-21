#!/usr/bin/env bash
# 只读检查 128P 各 Pod 空闲卡数与整机空闲情况（经跳板机执行 /home/hzy/check-npu-status.sh）
set -u
export LC_ALL=C

JUMP_HOST="${JUMP_HOST:-root@7.221.134.132}"
JUMP_PORT="${JUMP_PORT:-8120}"
SSH_OPTS=(-o BatchMode=yes -o UpdateHostKeys=no -o ConnectTimeout=8)

ssh "${SSH_OPTS[@]}" -p "$JUMP_PORT" "$JUMP_HOST" 'bash -s' <<'REMOTE_EOF' 2>/dev/null
set -u
out=$(timeout 45 /home/hzy/check-npu-status.sh 2>/dev/null || true)
printf '%s' "$out" | python3 -c '
import json, sys
d = json.load(sys.stdin)
s = d.get("summary", {})
print("checked_at={} total_idle={}/{} unknown={}".format(
    d.get("checked_at"), s.get("idle"), s.get("devices"), s.get("unknown")
))
for pod, info in d.get("pod_summary", {}).items():
    hosts = info.get("idle_hosts", [])
    total_p = info.get("hosts", 0) * 8
    print("{}: idle={}/{}P idle_hosts={}/{} {}".format(
        pod, info.get("idle"), total_p, len(hosts), info.get("hosts", 0), hosts
    ))
'
REMOTE_EOF

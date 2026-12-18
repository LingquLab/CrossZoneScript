#!/usr/bin/env bash
# Jump-53 8-host controller for Pod-C (7.248.102.57-64) lingqulab NPU whitelist guard.
# Usage: /home/hzy/lingqulab-podc-guard.sh {start|stop|status|logs [N]}
set -euo pipefail

ACTION="${1:-status}"
LINES="${2:-20}"
DRY_RUN="${DRY_RUN:-0}"
POLL_INTERVAL="${POLL_INTERVAL:-3}"
GRACE_HITS="${GRACE_HITS:-2}"
IDLE_AUTO_STOP_SECONDS="${IDLE_AUTO_STOP_SECONDS:-1800}"
REMOTE_SCRIPT="/usr/local/sbin/lingqulab-npu-guard.sh"
HOSTS=(7.248.102.57 7.248.102.58 7.248.102.59 7.248.102.60 7.248.102.61 7.248.102.62 7.248.102.63 7.248.102.64)
SSH_OPTS=(-q -T -o BatchMode=yes -o UpdateHostKeys=no -o ConnectTimeout=8)

case "$ACTION" in
  start|stop|status|logs) ;;
  *)
    echo "Usage: $0 {start|stop|status|logs [N]}" >&2
    exit 2
    ;;
esac

tmpdir=$(mktemp -d /dev/shm/lingqulab-guard-ctl.XXXXXX)
trap 'rm -rf "$tmpdir"' EXIT

for h in "${HOSTS[@]}"; do
  (
    if [[ "$ACTION" == "start" ]]; then
      out=$(ssh "${SSH_OPTS[@]}" "root@${h}" "DRY_RUN=${DRY_RUN} POLL_INTERVAL=${POLL_INTERVAL} GRACE_HITS=${GRACE_HITS} IDLE_AUTO_STOP_SECONDS=${IDLE_AUTO_STOP_SECONDS} ${REMOTE_SCRIPT} start" 2>&1 || true)
    elif [[ "$ACTION" == "logs" ]]; then
      out=$(ssh "${SSH_OPTS[@]}" "root@${h}" "${REMOTE_SCRIPT} logs ${LINES}" 2>&1 || true)
    else
      out=$(ssh "${SSH_OPTS[@]}" "root@${h}" "${REMOTE_SCRIPT} ${ACTION}" 2>&1 || true)
    fi
    printf '%s\n' "$out" > "$tmpdir/${h}.out"
  ) &
done
wait

for h in "${HOSTS[@]}"; do
  if [[ "$ACTION" == "logs" ]]; then
    echo "=== ${h} ==="
    cat "$tmpdir/${h}.out"
  else
    line=$(tail -n 1 "$tmpdir/${h}.out" 2>/dev/null || echo "NO_OUTPUT")
    printf '[%s] %s\n' "$h" "$line"
  fi
done

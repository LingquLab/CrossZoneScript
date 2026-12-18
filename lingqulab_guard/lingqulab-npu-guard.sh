#!/usr/bin/env bash
# Pod-C host NPU whitelist guard (process-level LINGQULAB_TAG=lingquLab).
# Usage: /usr/local/sbin/lingqulab-npu-guard.sh {start|stop|status|run|logs [N]}
set -euo pipefail

TAG_KEY="${LINGQULAB_TAG_KEY:-LINGQULAB_TAG}"
TAG_VAL="${LINGQULAB_TAG_VAL:-lingquLab}"
POLL_INTERVAL="${POLL_INTERVAL:-3}"
GRACE_HITS="${GRACE_HITS:-2}"
SIGTERM_WAIT="${SIGTERM_WAIT:-3}"
IDLE_AUTO_STOP_SECONDS="${IDLE_AUTO_STOP_SECONDS:-1800}"
DRY_RUN="${DRY_RUN:-0}"

LOCK_FILE="/run/lingqulab-npu-guard.lock"
PID_FILE="/run/lingqulab-npu-guard.pid"
LOG_FILE="/dev/shm/lingqulab-npu-guard.log"
MAX_LOG_BYTES=$((5 * 1024 * 1024))

run_guard() {
  exec python3 -B - "$TAG_KEY" "$TAG_VAL" "$POLL_INTERVAL" "$GRACE_HITS" "$SIGTERM_WAIT" "$DRY_RUN" "$LOCK_FILE" "$PID_FILE" "$LOG_FILE" "$MAX_LOG_BYTES" "$IDLE_AUTO_STOP_SECONDS" <<'PY'
import datetime
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time

TAG_KEY, TAG_VAL = sys.argv[1], sys.argv[2]
POLL_INTERVAL = max(1.0, float(sys.argv[3]))
GRACE_HITS = max(1, int(sys.argv[4]))
SIGTERM_WAIT = max(0.5, float(sys.argv[5]))
DRY_RUN = sys.argv[6] == "1"
LOCK_FILE, PID_FILE, LOG_FILE = sys.argv[7], sys.argv[8], sys.argv[9]
MAX_LOG_BYTES = int(sys.argv[10])
IDLE_AUTO_STOP_SECONDS = max(0.0, float(sys.argv[11]))

EXPECTED_ENV = (TAG_KEY + "=" + TAG_VAL).encode("utf-8")
HOSTNAME = socket.gethostname()
EXEMPT_COMMS = {
    "dmp_daemon", "slogd", "hdcd", "ada", "aicpu_scheduler",
    "tsdaemon", "npu-smi", "ascend-dmi", "device_manager", "systemd",
}
EXEMPT_EXE_PREFIXES = ("/usr/local/Ascend/driver/", "/var/dmp_daemon")

running = True


def handle_stop(signum, _frame):
    global running
    running = False


signal.signal(signal.SIGTERM, handle_stop)
signal.signal(signal.SIGINT, handle_stop)


def log_event(event, **kwargs):
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) >= MAX_LOG_BYTES:
            os.replace(LOG_FILE, LOG_FILE + ".1")
        rec = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "host": HOSTNAME,
            "event": event,
        }
        rec.update(kwargs)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def proc_stat_fields(pid):
    try:
        raw = open("/proc/{}/stat".format(pid), "r", encoding="utf-8", errors="replace").read()
        rest = raw.rsplit(")", 1)[1].split()
        ppid = int(rest[1])
        start_time = rest[19]
        return ppid, start_time
    except Exception:
        return 0, ""


def proc_cmdline(pid):
    try:
        raw = open("/proc/{}/cmdline".format(pid), "rb").read()
        return " ".join(x.decode("utf-8", "replace") for x in raw.split(bytes([0])) if x)[:240]
    except Exception:
        return ""


def is_system_exempt(pid):
    if pid <= 1 or pid == os.getpid():
        return True
    try:
        comm = open("/proc/{}/comm".format(pid), "r", encoding="utf-8", errors="replace").read().strip()
        if comm in EXEMPT_COMMS:
            return True
    except Exception:
        pass
    try:
        exe = os.readlink("/proc/{}/exe".format(pid))
        if any(exe.startswith(pref) for pref in EXEMPT_EXE_PREFIXES):
            return True
    except Exception:
        pass
    return False


def has_tag_in_environ(pid):
    try:
        raw = open("/proc/{}/environ".format(pid), "rb").read()
        return EXPECTED_ENV in raw.split(bytes([0]))
    except Exception:
        return False


def has_whitelisted_tag(pid):
    cur = pid
    for _ in range(6):
        if has_tag_in_environ(cur):
            return True
        ppid, _ = proc_stat_fields(cur)
        if ppid <= 1 or ppid == cur:
            break
        cur = ppid
    return False


def is_whitelisted(pid):
    if is_system_exempt(pid):
        return True
    return has_whitelisted_tag(pid)


def list_npu_processes():
    try:
        p = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15)
        if p.returncode != 0:
            return {}
    except Exception:
        return {}
    found = {}
    in_proc = False
    for ln in p.stdout.splitlines():
        if "Process id" in ln and "Process name" in ln:
            in_proc = True
            continue
        if in_proc and ln.startswith("|") and "No running processes" not in ln:
            cols = [c.strip() for c in ln.strip().strip("|").split("|")]
            if len(cols) >= 3 and cols[1].isdigit():
                pid = int(cols[1])
                npu = cols[0]
                name = cols[2]
                mem = cols[3] if len(cols) >= 4 else ""
                if pid not in found:
                    found[pid] = {"npus": [npu], "name": name, "mem_mb": mem}
                elif npu not in found[pid]["npus"]:
                    found[pid]["npus"].append(npu)
    return found


def kill_npu_pid(pid, expected_start, info):
    _, cur_start = proc_stat_fields(pid)
    if not cur_start or cur_start != expected_start:
        return "gone_before_kill"
    if is_whitelisted(pid):
        return "whitelisted_on_recheck"
    cmd = proc_cmdline(pid)
    if DRY_RUN:
        log_event("dry_run_would_kill", pid=pid, npus=info["npus"], name=info["name"], mem_mb=info["mem_mb"], cmd=cmd)
        return "dry_run"
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return "exited"
    except PermissionError:
        log_event("kill_permission_denied", pid=pid, cmd=cmd)
        return "permission_denied"
    deadline = time.monotonic() + SIGTERM_WAIT
    while time.monotonic() < deadline:
        _, st = proc_stat_fields(pid)
        if st != expected_start:
            log_event("killed_sigterm", pid=pid, npus=info["npus"], name=info["name"], mem_mb=info["mem_mb"], cmd=cmd)
            return "killed_sigterm"
        time.sleep(0.2)
    _, st = proc_stat_fields(pid)
    if st == expected_start:
        try:
            os.kill(pid, signal.SIGKILL)
            log_event("killed_sigkill", pid=pid, npus=info["npus"], name=info["name"], mem_mb=info["mem_mb"], cmd=cmd)
            return "killed_sigkill"
        except ProcessLookupError:
            log_event("killed_sigterm", pid=pid, npus=info["npus"], name=info["name"], mem_mb=info["mem_mb"], cmd=cmd)
            return "killed_sigterm"
    return "exited"


lock_fd = open(LOCK_FILE, "a+")
try:
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.stderr.write("lingqulab-npu-guard is already running\n")
    raise SystemExit(1)

with open(PID_FILE, "w", encoding="utf-8") as f:
    f.write(str(os.getpid()) + "\n")

log_event(
    "guard_started",
    pid=os.getpid(),
    tag="{}={}".format(TAG_KEY, TAG_VAL),
    poll_interval=POLL_INTERVAL,
    grace_hits=GRACE_HITS,
    idle_auto_stop_seconds=IDLE_AUTO_STOP_SECONDS,
    dry_run=DRY_RUN,
)

strikes = {}
last_whitelisted_seen = time.monotonic()
try:
    while running:
        procs = list_npu_processes()
        active_keys = set()
        seen_whitelisted_job = False
        for pid, info in procs.items():
            _, start_time = proc_stat_fields(pid)
            if not start_time:
                continue
            if is_system_exempt(pid):
                continue
            if has_whitelisted_tag(pid):
                seen_whitelisted_job = True
                continue
            key = (pid, start_time)
            active_keys.add(key)
            strikes[key] = strikes.get(key, 0) + 1
            if strikes[key] >= GRACE_HITS:
                kill_npu_pid(pid, start_time, info)
                strikes.pop(key, None)
        for k in list(strikes.keys()):
            if k not in active_keys:
                strikes.pop(k, None)
        now_mono = time.monotonic()
        if seen_whitelisted_job:
            last_whitelisted_seen = now_mono
        elif IDLE_AUTO_STOP_SECONDS > 0 and (now_mono - last_whitelisted_seen) >= IDLE_AUTO_STOP_SECONDS:
            log_event(
                "guard_auto_stopped_idle",
                pid=os.getpid(),
                idle_seconds=round(now_mono - last_whitelisted_seen, 1),
                limit_seconds=IDLE_AUTO_STOP_SECONDS,
            )
            break
        end_sleep = time.monotonic() + POLL_INTERVAL
        while running and time.monotonic() < end_sleep:
            time.sleep(min(0.5, max(0.05, end_sleep - time.monotonic())))
finally:
    log_event("guard_stopped", pid=os.getpid())
    try:
        if os.path.isfile(PID_FILE) and open(PID_FILE).read().strip() == str(os.getpid()):
            os.remove(PID_FILE)
    except Exception:
        pass
PY
}

is_running() {
  if [[ -f "$PID_FILE" ]]; then
    local pid
    pid=$(cat "$PID_FILE" 2>/dev/null || true)
    if [[ -n "$pid" && "$pid" =~ ^[0-9]+$ && -d "/proc/$pid" ]]; then
      if tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "lingqulab-npu-guard"; then
        echo "$pid"
        return 0
      fi
    fi
  fi
  return 1
}

cmd="${1:-status}"
case "$cmd" in
  start)
    if pid=$(is_running); then
      echo "ALREADY_RUNNING pid=$pid"
      exit 0
    fi
    nohup "$0" run >/dev/null 2>&1 </dev/null &
    sleep 0.6
    if pid=$(is_running); then
      echo "STARTED pid=$pid tag=${TAG_KEY}=${TAG_VAL} idle_auto_stop=${IDLE_AUTO_STOP_SECONDS}s dry_run=${DRY_RUN} log=${LOG_FILE}"
      exit 0
    fi
    echo "START_FAILED" >&2
    exit 1
    ;;
  stop)
    if pid=$(is_running); then
      kill -TERM "$pid" 2>/dev/null || true
      for _ in $(seq 1 20); do
        [[ ! -d "/proc/$pid" ]] && break
        sleep 0.2
      done
      if [[ -d "/proc/$pid" ]]; then
        kill -KILL "$pid" 2>/dev/null || true
      fi
      rm -f "$PID_FILE"
      echo "STOPPED pid=$pid"
    else
      rm -f "$PID_FILE"
      echo "ALREADY_STOPPED"
    fi
    ;;
  status)
    if pid=$(is_running); then
      echo "RUNNING pid=$pid log=${LOG_FILE}"
    else
      echo "STOPPED"
    fi
    ;;
  run)
    run_guard
    ;;
  logs)
    lines="${2:-30}"
    if [[ -f "$LOG_FILE" ]]; then
      tail -n "$lines" "$LOG_FILE"
    else
      echo "(no log yet: $LOG_FILE)"
    fi
    ;;
  *)
    echo "Usage: $0 {start|stop|status|run|logs [N]}" >&2
    exit 2
    ;;
esac

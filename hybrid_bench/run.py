"""Run one bounded, supervised EP64 comparison batch after a fresh idle gate."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

NPU_SOURCE='#!/usr/bin/env python3\n"""Read-only, JSON-driven Ascend NPU process occupancy check."""\n\nfrom __future__ import annotations\n\nimport argparse\nimport concurrent.futures\nimport dataclasses\nimport datetime as dt\nimport json\nimport math\nimport os\nimport pathlib\nimport re\nimport shutil\nimport subprocess\nimport sys\nimport time\nimport urllib.parse\nfrom typing import Any\n\n\nSCHEMA_VERSION = 1\nMAX_INPUT_BYTES = 1_048_576\nMAX_TARGETS = 256\nMAX_DEVICES_PER_TARGET = 64\nMAX_TOTAL_DEVICES = 1024\nMAX_ERROR_CHARS = 1000\nDEFAULT_MAX_WORKERS = 16\nDEFAULT_CONNECT_TIMEOUT = 3\nDEFAULT_PROBE_TIMEOUT = 10.0\n\nREMOTE_PROBE = r\'\'\'set -u\n\nprobe_dir=$(mktemp -d "${TMPDIR:-/tmp}/ascend-npu-status.XXXXXX") || exit 70\ncleanup_probe() {\n    rm -f -- "${probe_dir}"/* 2>/dev/null || true\n    rmdir -- "${probe_dir}" 2>/dev/null || true\n}\ntrap cleanup_probe EXIT\ntrap \'exit 129\' HUP\ntrap \'exit 130\' INT\ntrap \'exit 143\' TERM\n\nif ! command -v npu-smi >/dev/null 2>&1; then\n    printf \'__probe_error__\\tnpu_smi_not_found\\n\'\n    for device in "$@"; do\n        printf \'%s\\t?\\n\' "${device}"\n    done\n    exit 0\nfi\nif ! command -v timeout >/dev/null 2>&1; then\n    printf \'__probe_error__\\ttimeout_not_found\\n\'\n    for device in "$@"; do\n        printf \'%s\\t?\\n\' "${device}"\n    done\n    exit 0\nfi\n\npids=()\nfor device in "$@"; do\n    LC_ALL=C timeout 5 npu-smi info -t proc-mem -i "${device}" \\\n        >"${probe_dir}/${device}.out" 2>/dev/null &\n    pids[device]=$!\ndone\n\nfor device in "$@"; do\n    state=\'?\'\n    if wait "${pids[device]}"; then\n        if grep -q \'Process id[[:space:]]*:\' "${probe_dir}/${device}.out"; then\n            state=\'1\'\n        elif grep -Eq "NPU ID[[:space:]]*:[[:space:]]*${device}([[:space:]]|$)" \\\n                "${probe_dir}/${device}.out"; then\n            state=\'0\'\n        fi\n    fi\n    printf \'%s\\t%s\\n\' "${device}" "${state}"\ndone\n\'\'\'\n\n\nclass ConfigError(ValueError):\n    """Raised when the input JSON does not satisfy the v1 schema."""\n\n\n@dataclasses.dataclass(frozen=True)\nclass Target:\n    name: str\n    host: str | None\n    user: str | None\n    port: int | None\n    devices: tuple[int, ...]\n    connect_timeout: int\n    probe_timeout: float\n\n    @property\n    def is_local(self) -> bool:\n        return self.host is None\n\n    @property\n    def endpoint(self) -> str:\n        if self.is_local:\n            return "local"\n        host = f"[{self.host}]" if ":" in self.host else self.host\n        authority = f"{self.user}@" if self.user else ""\n        return f"ssh://{authority}{host}:{self.port}"\n\n\ndef _require_object(value: Any, path: str) -> dict[str, Any]:\n    if not isinstance(value, dict):\n        raise ConfigError(f"{path} must be an object")\n    return value\n\n\ndef _reject_unknown_keys(value: dict[str, Any], allowed: set[str], path: str) -> None:\n    unknown = sorted(set(value) - allowed)\n    if unknown:\n        raise ConfigError(f"{path} contains unknown field(s): {\', \'.join(unknown)}")\n\n\ndef _integer(value: Any, path: str, minimum: int, maximum: int) -> int:\n    if isinstance(value, bool) or not isinstance(value, int):\n        raise ConfigError(f"{path} must be an integer")\n    if not minimum <= value <= maximum:\n        raise ConfigError(f"{path} must be between {minimum} and {maximum}")\n    return value\n\n\ndef _number(value: Any, path: str, minimum: float, maximum: float) -> float:\n    if isinstance(value, bool) or not isinstance(value, (int, float)):\n        raise ConfigError(f"{path} must be a number")\n    result = float(value)\n    if not math.isfinite(result) or not minimum <= result <= maximum:\n        raise ConfigError(f"{path} must be between {minimum:g} and {maximum:g}")\n    return result\n\n\ndef _devices(value: Any, path: str) -> tuple[int, ...]:\n    if not isinstance(value, list) or not value:\n        raise ConfigError(f"{path} must be a non-empty array")\n    if len(value) > MAX_DEVICES_PER_TARGET:\n        raise ConfigError(f"{path} exceeds {MAX_DEVICES_PER_TARGET} devices")\n    devices = tuple(\n        _integer(device, f"{path}[{index}]", 0, 255)\n        for index, device in enumerate(value)\n    )\n    if len(set(devices)) != len(devices):\n        raise ConfigError(f"{path} contains duplicate device IDs")\n    return devices\n\n\ndef _user(value: Any, path: str) -> str:\n    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", value):\n        raise ConfigError(f"{path} is not a valid SSH user")\n    return value\n\n\ndef _host(value: Any, path: str) -> str:\n    if (\n        not isinstance(value, str)\n        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", value)\n        or value.endswith(":")\n    ):\n        raise ConfigError(f"{path} is not a valid host name or address")\n    return value\n\n\ndef _name(value: Any, path: str) -> str:\n    if (\n        not isinstance(value, str)\n        or not value.strip()\n        or len(value) > 128\n        or any(ord(character) < 32 for character in value)\n    ):\n        raise ConfigError(f"{path} must be a non-empty label of at most 128 characters")\n    return value\n\n\ndef _parse_ssh_uri(value: Any, path: str) -> tuple[str | None, str | None, int | None]:\n    if value == "local":\n        return None, None, None\n    if not isinstance(value, str):\n        raise ConfigError(f"{path} must be \'local\' or an ssh:// URI")\n    try:\n        parsed = urllib.parse.urlsplit(value)\n        hostname = parsed.hostname\n        username = parsed.username\n        password = parsed.password\n        port = parsed.port\n    except ValueError as error:\n        raise ConfigError(f"{path} is not a valid SSH URI") from error\n    if (\n        parsed.scheme != "ssh"\n        or not hostname\n        or parsed.path\n        or parsed.query\n        or parsed.fragment\n        or password is not None\n    ):\n        raise ConfigError(f"{path} must be an ssh://[user@]host[:port] URI without a password")\n    return (\n        _host(hostname, f"{path} host"),\n        _user(username, f"{path} user") if username else None,\n        _integer(port, f"{path} port", 1, 65535) if port is not None else None,\n    )\n\n\ndef parse_config_data(data: Any) -> list[Target]:\n    root = _require_object(data, "input")\n    _reject_unknown_keys(root, {"version", "defaults", "environments", "targets"}, "input")\n    _integer(root.get("version"), "input.version", SCHEMA_VERSION, SCHEMA_VERSION)\n\n    defaults = _require_object(root.get("defaults", {}), "input.defaults")\n    _reject_unknown_keys(\n        defaults,\n        {"user", "port", "devices", "connect_timeout_seconds", "probe_timeout_seconds"},\n        "input.defaults",\n    )\n    default_user = _user(defaults["user"], "input.defaults.user") if "user" in defaults else None\n    default_port = _integer(defaults.get("port", 22), "input.defaults.port", 1, 65535)\n    default_devices = (\n        _devices(defaults["devices"], "input.defaults.devices")\n        if "devices" in defaults\n        else None\n    )\n    default_connect_timeout = _integer(\n        defaults.get("connect_timeout_seconds", DEFAULT_CONNECT_TIMEOUT),\n        "input.defaults.connect_timeout_seconds",\n        1,\n        60,\n    )\n    default_probe_timeout = _number(\n        defaults.get("probe_timeout_seconds", DEFAULT_PROBE_TIMEOUT),\n        "input.defaults.probe_timeout_seconds",\n        1,\n        120,\n    )\n\n    collection_names = [name for name in ("environments", "targets") if name in root]\n    if len(collection_names) != 1:\n        raise ConfigError("input must contain exactly one of environments or targets")\n    collection_name = collection_names[0]\n    target_values = root[collection_name]\n    if not isinstance(target_values, list) or not target_values:\n        raise ConfigError(f"input.{collection_name} must be a non-empty array")\n    if len(target_values) > MAX_TARGETS:\n        raise ConfigError(f"input.{collection_name} exceeds {MAX_TARGETS} environments")\n\n    targets: list[Target] = []\n    seen_names: set[str] = set()\n    allowed = {\n        "name",\n        "ssh",\n        "host",\n        "user",\n        "port",\n        "devices",\n        "connect_timeout_seconds",\n        "probe_timeout_seconds",\n    }\n    for index, raw_target in enumerate(target_values):\n        path = f"input.{collection_name}[{index}]"\n        target = _require_object(raw_target, path)\n        _reject_unknown_keys(target, allowed, path)\n        if ("ssh" in target) == ("host" in target):\n            raise ConfigError(f"{path} must contain exactly one of ssh or host")\n\n        if "ssh" in target:\n            host, uri_user, uri_port = _parse_ssh_uri(target["ssh"], f"{path}.ssh")\n            if host is None and any(key in target for key in ("user", "port")):\n                raise ConfigError(f"{path} cannot set user or port for a local target")\n            if host is not None and "user" in target and uri_user is not None:\n                raise ConfigError(f"{path} cannot set user both in ssh and as a field")\n            if host is not None and "port" in target and uri_port is not None:\n                raise ConfigError(f"{path} cannot set port both in ssh and as a field")\n            if host is None:\n                user = None\n                port = None\n            else:\n                user = (\n                    _user(target["user"], f"{path}.user")\n                    if "user" in target\n                    else uri_user or default_user\n                )\n                port = (\n                    _integer(target["port"], f"{path}.port", 1, 65535)\n                    if "port" in target\n                    else uri_port or default_port\n                )\n        else:\n            host = _host(target["host"], f"{path}.host")\n            user = _user(target["user"], f"{path}.user") if "user" in target else default_user\n            port = (\n                _integer(target["port"], f"{path}.port", 1, 65535)\n                if "port" in target\n                else default_port\n            )\n\n        devices = (\n            _devices(target["devices"], f"{path}.devices")\n            if "devices" in target\n            else default_devices\n        )\n        if devices is None:\n            raise ConfigError(f"{path}.devices is required when input.defaults.devices is absent")\n        label_default = "local" if host is None else host\n        name = _name(target.get("name", label_default), f"{path}.name")\n        if name in seen_names:\n            raise ConfigError(f"{path}.name duplicates another target: {name}")\n        seen_names.add(name)\n\n        targets.append(\n            Target(\n                name=name,\n                host=host,\n                user=user,\n                port=port,\n                devices=devices,\n                connect_timeout=_integer(\n                    target.get("connect_timeout_seconds", default_connect_timeout),\n                    f"{path}.connect_timeout_seconds",\n                    1,\n                    60,\n                ),\n                probe_timeout=_number(\n                    target.get("probe_timeout_seconds", default_probe_timeout),\n                    f"{path}.probe_timeout_seconds",\n                    1,\n                    120,\n                ),\n            )\n        )\n    total_devices = sum(len(target.devices) for target in targets)\n    if total_devices > MAX_TOTAL_DEVICES:\n        raise ConfigError(f"input requests {total_devices} devices; maximum is {MAX_TOTAL_DEVICES}")\n    return targets\n\n\ndef load_config(source: str) -> list[Target]:\n    try:\n        if source == "-":\n            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)\n        else:\n            path = pathlib.Path(source)\n            if not path.is_file():\n                raise ConfigError(f"input file is missing or not a regular file: {source}")\n            if path.stat().st_size > MAX_INPUT_BYTES:\n                raise ConfigError(f"input exceeds {MAX_INPUT_BYTES} bytes")\n            raw = path.read_bytes()\n    except OSError as error:\n        raise ConfigError(f"cannot read input: {error}") from error\n    if len(raw) > MAX_INPUT_BYTES:\n        raise ConfigError(f"input exceeds {MAX_INPUT_BYTES} bytes")\n    try:\n        return parse_config_data(json.loads(raw.decode("utf-8")))\n    except (UnicodeDecodeError, json.JSONDecodeError) as error:\n        raise ConfigError(f"input is not valid UTF-8 JSON: {error}") from error\n\n\ndef _one_line(value: str) -> str:\n    return " ".join(value.split())[:MAX_ERROR_CHARS]\n\n\ndef _resolve_ssh_path() -> str:\n    if sys.platform == "win32":\n        system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")\n        if system_root:\n            system_ssh = pathlib.Path(system_root) / "System32" / "OpenSSH" / "ssh.exe"\n            if system_ssh.is_file():\n                return str(system_ssh)\n    return shutil.which("ssh") or "ssh"\n\n\ndef _unknown_devices(\n    target: Target, reason: str = "target_probe_failed"\n) -> list[dict[str, Any]]:\n    return [\n        {"id": device, "state": "unknown", "reason": reason}\n        for device in target.devices\n    ]\n\n\ndef _parse_probe_output(\n    output: str, target: Target\n) -> tuple[list[dict[str, Any]], dict[str, str] | None]:\n    states: dict[int, str] = {}\n    protocol_error: dict[str, str] | None = None\n    requested = set(target.devices)\n    for line in output.splitlines():\n        fields = line.split("\\t")\n        if len(fields) != 2:\n            protocol_error = {"code": "invalid_probe_output", "message": "malformed probe line"}\n            continue\n        identifier, state = fields\n        if identifier == "__probe_error__":\n            protocol_error = {"code": state, "message": "remote probe prerequisite failed"}\n            continue\n        if not identifier.isdigit() or int(identifier) not in requested or state not in {"0", "1", "?"}:\n            protocol_error = {"code": "invalid_probe_output", "message": "unexpected probe value"}\n            continue\n        device = int(identifier)\n        if device in states:\n            protocol_error = {"code": "invalid_probe_output", "message": "duplicate device result"}\n            continue\n        states[device] = state\n\n    if protocol_error:\n        return _unknown_devices(target, protocol_error["code"]), protocol_error\n\n    devices: list[dict[str, Any]] = []\n    for device in target.devices:\n        state = states.get(device, "?")\n        item: dict[str, Any] = {\n            "id": device,\n            "state": {"0": "idle", "1": "busy", "?": "unknown"}[state],\n        }\n        if state == "?":\n            item["reason"] = (\n                protocol_error["code"] if protocol_error else "npu_smi_failed_or_unrecognized"\n            )\n        devices.append(item)\n    if any(device["state"] == "unknown" for device in devices) and protocol_error is None:\n        protocol_error = {\n            "code": "device_probe_failed",\n            "message": "one or more npu-smi results failed or were unrecognized",\n        }\n    return devices, protocol_error\n\n\ndef _target_status(devices: list[dict[str, Any]]) -> str:\n    states = {device["state"] for device in devices}\n    if "unknown" in states:\n        return "indeterminate"\n    if "busy" in states:\n        return "busy"\n    return "idle"\n\n\ndef probe_target(target: Target, timeout_limit: float | None = None) -> dict[str, Any]:\n    started = time.perf_counter()\n\n    def finish(result: dict[str, Any]) -> dict[str, Any]:\n        result["elapsed_seconds"] = round(time.perf_counter() - started, 3)\n        return result\n\n    if timeout_limit is not None and timeout_limit <= 0:\n        return finish({\n            "name": target.name,\n            "endpoint": target.endpoint,\n            "status": "indeterminate",\n            "devices": _unknown_devices(target, "wait_deadline_expired"),\n            "error": {\n                "code": "wait_deadline_expired",\n                "message": "wait deadline expired before target probe started",\n            },\n        })\n    device_arguments = [str(device) for device in target.devices]\n    if target.is_local:\n        command = [shutil.which("bash") or "bash", "-s", "--", *device_arguments]\n    else:\n        host = f"[{target.host}]" if ":" in target.host else target.host\n        destination = f"{target.user}@{host}" if target.user else host\n        command = [\n            _resolve_ssh_path(),\n            "-T",\n            "-o",\n            "BatchMode=yes",\n            "-o",\n            f"ConnectTimeout={target.connect_timeout}",\n            "-o",\n            "ConnectionAttempts=1",\n            "-o",\n            "StrictHostKeyChecking=accept-new",\n            "-o",\n            "UpdateHostKeys=no",\n            "-o",\n            "LogLevel=ERROR",\n            "-p",\n            str(target.port),\n            destination,\n            "bash",\n            "-s",\n            "--",\n            *device_arguments,\n        ]\n    probe_timeout = target.probe_timeout\n    if timeout_limit is not None:\n        probe_timeout = min(probe_timeout, timeout_limit)\n    try:\n        completed = subprocess.run(\n            command,\n            input=REMOTE_PROBE.encode("utf-8"),\n            capture_output=True,\n            check=False,\n            timeout=probe_timeout,\n        )\n    except subprocess.TimeoutExpired:\n        return finish({\n            "name": target.name,\n            "endpoint": target.endpoint,\n            "status": "indeterminate",\n            "devices": _unknown_devices(target),\n            "error": {"code": "probe_timeout", "message": "target probe timed out"},\n        })\n    except OSError as error:\n        return finish({\n            "name": target.name,\n            "endpoint": target.endpoint,\n            "status": "indeterminate",\n            "devices": _unknown_devices(target),\n            "error": {"code": "probe_start_failed", "message": _one_line(str(error))},\n        })\n\n    if completed.returncode != 0:\n        code = "local_probe_failed" if target.is_local else "ssh_probe_failed"\n        stderr = completed.stderr.decode("utf-8", errors="replace")\n        message = _one_line(stderr) or f"probe exited with status {completed.returncode}"\n        return finish({\n            "name": target.name,\n            "endpoint": target.endpoint,\n            "status": "indeterminate",\n            "devices": _unknown_devices(target),\n            "error": {"code": code, "message": message},\n        })\n\n    stdout = completed.stdout.decode("utf-8", errors="replace")\n    devices, error = _parse_probe_output(stdout, target)\n    result: dict[str, Any] = {\n        "name": target.name,\n        "endpoint": target.endpoint,\n        "status": _target_status(devices),\n        "devices": devices,\n    }\n    if error:\n        result["error"] = error\n    return finish(result)\n\n\ndef check_targets(\n    targets: list[Target], max_workers: int, timeout_limit: float | None = None\n) -> dict[str, Any]:\n    workers = min(max_workers, len(targets))\n    deadline = time.monotonic() + timeout_limit if timeout_limit is not None else None\n\n    def probe_with_deadline(target: Target) -> dict[str, Any]:\n        remaining = None if deadline is None else deadline - time.monotonic()\n        return probe_target(target, remaining)\n\n    ordered_results: list[dict[str, Any] | None] = [None] * len(targets)\n    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:\n        pending = {\n            executor.submit(probe_with_deadline, target): index\n            for index, target in enumerate(targets)\n        }\n        for future in concurrent.futures.as_completed(pending):\n            ordered_results[pending[future]] = future.result()\n    results = [result for result in ordered_results if result is not None]\n    counts = {"idle": 0, "busy": 0, "unknown": 0}\n    for target in results:\n        for device in target["devices"]:\n            counts[device["state"]] += 1\n    if counts["unknown"]:\n        status = "indeterminate"\n    elif counts["busy"]:\n        status = "busy"\n    else:\n        status = "idle"\n    return {\n        "schema_version": SCHEMA_VERSION,\n        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),\n        "status": status,\n        "safe_to_use": status == "idle",\n        "summary": {\n            "environments": len(results),\n            "devices": sum(counts.values()),\n            **counts,\n        },\n        "environments": results,\n    }\n\n\ndef _cli_number(value: str, name: str, minimum: float, maximum: float) -> float:\n    try:\n        result = float(value)\n    except ValueError as error:\n        raise argparse.ArgumentTypeError(f"{name} must be a number") from error\n    if not math.isfinite(result) or not minimum <= result <= maximum:\n        raise argparse.ArgumentTypeError(f"{name} must be between {minimum:g} and {maximum:g}")\n    return result\n\n\ndef _cli_integer(value: str, name: str, minimum: int, maximum: int) -> int:\n    if not re.fullmatch(r"[0-9]+", value):\n        raise argparse.ArgumentTypeError(f"{name} must be an integer")\n    result = int(value)\n    if not minimum <= result <= maximum:\n        raise argparse.ArgumentTypeError(f"{name} must be between {minimum} and {maximum}")\n    return result\n\n\ndef build_parser() -> argparse.ArgumentParser:\n    parser = argparse.ArgumentParser(\n        description="Check JSON-selected Ascend NPUs for active processes."\n    )\n    parser.add_argument("env_list_json", help="v1 env_list.json file, or - for stdin")\n    parser.add_argument(\n        "--wait-timeout",\n        type=lambda value: _cli_number(value, "wait timeout", 0, 3600),\n        default=0.0,\n        metavar="SECONDS",\n        help="retry busy results until this deadline (default: one shot)",\n    )\n    parser.add_argument(\n        "--interval",\n        type=lambda value: _cli_number(value, "interval", 0.1, 60),\n        default=5.0,\n        metavar="SECONDS",\n        help="delay between busy-result retries (default: 5)",\n    )\n    parser.add_argument(\n        "--max-workers",\n        type=lambda value: _cli_integer(value, "max workers", 1, 64),\n        default=DEFAULT_MAX_WORKERS,\n        metavar="COUNT",\n        help="maximum concurrent target probes (default: 16)",\n    )\n    parser.add_argument("--pretty", action="store_true", help="indent JSON output")\n    return parser\n\n\ndef main(arguments: list[str] | None = None) -> int:\n    args = build_parser().parse_args(arguments)\n    try:\n        targets = load_config(args.env_list_json)\n    except ConfigError as error:\n        print(\n            json.dumps(\n                {\n                    "schema_version": SCHEMA_VERSION,\n                    "status": "invalid_input",\n                    "safe_to_use": False,\n                    "error": {"code": "invalid_input", "message": str(error)},\n                },\n                indent=2 if args.pretty else None,\n            )\n        )\n        return 2\n\n    started = time.monotonic()\n    deadline = started + args.wait_timeout if args.wait_timeout > 0 else None\n    attempts = 0\n    while True:\n        remaining = None if deadline is None else deadline - time.monotonic()\n        if remaining is not None and remaining <= 0 and attempts:\n            break\n        attempts += 1\n        result = check_targets(targets, args.max_workers, remaining)\n        elapsed = time.monotonic() - started\n        if result["status"] != "busy" or deadline is None:\n            break\n        remaining = deadline - time.monotonic()\n        if remaining <= 0:\n            break\n        time.sleep(min(args.interval, remaining))\n\n    elapsed = time.monotonic() - started\n    result["wait"] = {\n        "enabled": args.wait_timeout > 0,\n        "attempts": attempts,\n        "elapsed_seconds": round(elapsed, 3),\n        "timeout_seconds": args.wait_timeout,\n        "timed_out": (\n            result["status"] == "busy"\n            and args.wait_timeout > 0\n            and elapsed >= args.wait_timeout\n        ),\n    }\n    print(json.dumps(result, indent=2 if args.pretty else None))\n    return {"idle": 0, "busy": 1, "indeterminate": 3}[result["status"]]\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'

SUPERVISOR = r'''
import json,os,pathlib,signal,subprocess,time
root=pathlib.Path(CFG['root']);data=pathlib.Path(CFG['data']);data.mkdir(parents=True,exist_ok=True)
out=data/CFG['label'];out.mkdir(exist_ok=True)
config=out/'config.json';config.write_text(json.dumps(CFG))
def owned():
 rows=[]
 for p in pathlib.Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0')
   if ('MEGAMOE_TEST_RUN_ID='+CFG['run_id']).encode() in env and ('MEGAMOE_TEST_ROOT='+str(root)).encode() in env:
    fields=(p/'stat').read_text().rsplit(')',1)[1].split();rows.append((int(p.name),fields[19]))
  except (OSError,ValueError,IndexError):pass
 return rows
def cleanup():
 for sig in [signal.SIGTERM,signal.SIGKILL]:
  for pid,start in owned():
   if (pid,start) in owned():
    try:os.kill(pid,sig)
    except ProcessLookupError:pass
  time.sleep(1)
env=dict(os.environ)
for key in list(env):
 if key.startswith(('DG_','DEEP_GEMM_')):env.pop(key)
env.update(WORLD_SIZE='8',RANK=str(CFG['node']),MASTER_ADDR='7.248.102.57',MASTER_PORT=str(CFG['port']),OMP_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1',PYTHONPATH=CFG['source'],DG_JIT_CACHE_DIR=str(root/'jit'/CFG['label']),HCCL_NPU_SOCKET_PORT_RANGE='auto',MEGAMOE_TEST_RUN_ID=CFG['run_id'],MEGAMOE_TEST_ROOT=str(root))
env.update(CFG.get('experiment_env',{}))
with (out/'worker.log').open('x') as log:
 proc=subprocess.Popen(['/usr/local/python3.12.13/bin/python3','-B',str(root/'worker.py'),str(config)],cwd=CFG['source'],env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 start=pathlib.Path('/proc',str(proc.pid),'stat').read_text().rsplit(')',1)[1].split()[19]
 (out/'owned.json').write_text(json.dumps({'pid':proc.pid,'start_time':start,'run_id':CFG['run_id'],'root':str(root)}))
 try:rc=proc.wait(timeout=CFG['timeout'])
 except subprocess.TimeoutExpired:rc=124;cleanup();proc.wait(timeout=10)
 time.sleep(1)
 if owned():cleanup()
 print(json.dumps({'node':CFG['node'],'rc':rc,'owned_remaining':len(owned()),'log':str(out/'worker.log')}))
'''

HOST = r'''
import concurrent.futures,json,os,pathlib,re,subprocess,time
def external():
 def check(i):
  try:
   p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=8)
   if p.returncode:return 'unknown'
   ids=re.findall(r'(?im)Process id\s*:\s*(\d+)',p.stdout)
   if not ids:
    return 'idle' if ('No process in device.' in p.stdout or re.search(r'NPU ID\s*:\s*'+str(i)+r'\b',p.stdout)) else 'unknown'
   for pid in ids:
    proc=pathlib.Path('/proc')/pid
    try:
     env=(proc/'environ').read_bytes().split(b'\0')
     if ('MEGAMOE_TEST_RUN_ID='+CFG['run_id']).encode() not in env or ('MEGAMOE_TEST_ROOT='+CFG['root']).encode() not in env:return 'external'
    except FileNotFoundError:continue
    except OSError:return 'unknown'
   return 'owned'
  except Exception:return 'unknown'
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(check,range(8)))
code='CFG='+repr(CFG)+'\n'+SUPERVISOR
shell='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; python3 -'
log=pathlib.Path('/tmp')/(CFG['run_id']+'-'+str(CFG['node'])+'-'+CFG['label']+'.json')
with log.open('w') as output:
 proc=subprocess.Popen(['docker','exec','-i','deepep_test','bash','-lc',shell],stdin=subprocess.PIPE,stdout=output,stderr=subprocess.DEVNULL,text=True)
 proc.stdin.write(code);proc.stdin.close()
 observed=[];end=time.monotonic()+CFG['timeout']+25;next_check=time.monotonic()+8
 while proc.poll() is None and time.monotonic()<end:
  if time.monotonic()>=next_check:
   states=external();observed=states
   if any(x in ['external','unknown'] for x in states):
    # Ask the in-container supervisor's own deadline to clean the tagged workers.
    stop='CFG='+repr(CFG)+'\n'+SUPERVISOR.split('env=dict(os.environ)')[0]+'\ncleanup()\n'
    subprocess.run(['docker','exec','-i','deepep_test','python3','-'],input=stop,text=True,capture_output=True,timeout=15)
    break
   next_check=time.monotonic()+10
  time.sleep(.5)
 try:proc.wait(timeout=20)
 except subprocess.TimeoutExpired:proc.terminate();proc.wait(timeout=10)
try:r=json.loads(log.read_text().strip().splitlines()[-1])
except Exception:r={'node':CFG['node'],'rc':proc.returncode,'owned_remaining':None,'report_missing':True}
if any(x in ['external','unknown'] for x in observed):r['interference']=observed
print(json.dumps(r))
'''

COLLECT = r'''
import json,pathlib
base=pathlib.Path(DATA)/LABEL
rows=[]
for rank in range(INDEX*8,INDEX*8+8):
 p=base/f'rank{rank:04d}.json'
 assert p.is_file(),'MISSING_RANK_RESULT'
 rows.append(json.loads(p.read_text()))
print(json.dumps(rows,separators=(',',':')))
'''

JUMP = r'''
import concurrent.futures,importlib.util,json,math,pathlib,shlex,statistics,subprocess,time
HOSTS=['7.248.102.'+str(57+i) for i in range(8)]
BASE='/workspace/hybrid-e5b6781b-node'
cache=pathlib.Path('/tmp/hybrid-e5b6781b-run');cache.mkdir(exist_ok=True)
checker=cache/'check_npu_status.py';checker.write_text(NPU_SOURCE)
inventory={'version':1,'defaults':{'user':'root','port':22,'devices':list(range(8)),'connect_timeout_seconds':5,'probe_timeout_seconds':12},'environments':[{'name':'pod-'+str(i),'host':h} for i,h in enumerate(HOSTS)]}
inv=cache/'env_list.json';inv.write_text(json.dumps(inventory))
spec=importlib.util.spec_from_file_location('npu_status',checker);npu=importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name]=npu;spec.loader.exec_module(npu)
targets=npu.load_config(str(inv))
def occupancy():return npu.check_targets(targets,max_workers=8)
def remote(i,code,timeout=40,container=False):
 command=shlex.join(['docker','exec','-i','deepep_test','python3','-']) if container else 'python3 -'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+HOSTS[i],command],input=code,capture_output=True,text=True,timeout=timeout)
 assert p.returncode==0,'REMOTE_DIAGNOSTIC_FAILED_NODE_'+str(i)
 return json.loads(p.stdout.strip().splitlines()[-1])

report={'batch':BATCH,'run_id':RUN_ID,'started_npu':False,'results':[],'idle_wait_budget_seconds':3600}
wait_started=time.monotonic();deadline=wait_started+3600;stable=0;polls=0
while time.monotonic()<deadline:
 poll_started=time.monotonic()
 snapshot=occupancy()
 polls+=1
 if snapshot.get('safe_to_use'):stable+=1
 else:stable=0
 if stable>=2:break
 time.sleep(min(max(0,5-(time.monotonic()-poll_started)),max(0,deadline-time.monotonic())))
report['idle_polls']=polls
report['idle_wait_seconds']=round(time.monotonic()-wait_started,2)
report['occupancy_checked_at']=snapshot.get('checked_at')
if stable<2:
 report['state']='WAITING_IDLE_WINDOW_ENDED'
 report['occupancy']={row['name']:row['status'] for row in snapshot.get('environments',snapshot.get('targets',[]))}
 report['nonidle_devices']={row['name']:[{'id':d['id'],'state':d['state']} for d in row['devices'] if d['state']!='idle'] for row in snapshot.get('environments',[]) if row['status']!='idle'}
else:
 fresh=occupancy()
 if not fresh.get('safe_to_use'):report['state']='FRESH_GATE_NOT_IDLE'
 else:
  report['started_npu']=True;window_end=time.monotonic()+570
  matrix={1:[('main','main','d488218ad678a81497a6422849d03894a1886b1c',{}),('parent','parent','f53d8bb78fed6342c6140e6429ed0a716cc37f33',{})],2:[('candidate_off','candidate','fa9e97627875957c17720740470b12a8804819b6',{'DG_SMALL_BS_HYBRID':'0'}),('candidate_local','candidate','fa9e97627875957c17720740470b12a8804819b6',{'DG_SMALL_BS_HYBRID':'1','DG_SMALL_BS_CROSS_MEM_N19':'0'})],3:[('candidate_default','candidate','fa9e97627875957c17720740470b12a8804819b6',{}),('main_anchor','main','d488218ad678a81497a6422849d03894a1886b1c',{})]}
  for number,(label,kind,sha,experiment) in enumerate(matrix[BATCH]):
   remaining=int(window_end-time.monotonic())-20
   if remaining<40:report['state']='WINDOW_BUDGET_ENDED';break
   def launch(i):
    root=BASE+str(i);cfg={'node':i,'root':root,'source':root+'/'+kind+'-'+sha[:7]+'/src','data':'/dev/shm/'+RUN_ID+'-node'+str(i),'label':label,'revision':sha,'run_id':RUN_ID,'sizes':[32,64,128,256,512],'experiment_env':experiment,'port':45900+BATCH*10+number,'timeout':min(260,remaining)}
    code='CFG='+repr(cfg)+'\nSUPERVISOR='+repr(SUPERVISOR)+'\n'+HOST
    try:return remote(i,code,timeout=cfg['timeout']+65)
    except Exception as e:return {'node':i,'error_type':type(e).__name__,'owned_remaining':None}
   with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:states=list(pool.map(launch,range(8)))
   report.setdefault('workers',[]).append({'label':label,'nodes':states})
   if any(s.get('rc')!=0 or s.get('owned_remaining')!=0 or s.get('interference') for s in states):report['state']='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED';break
   def collect(i):return remote(i,'DATA='+repr('/dev/shm/'+RUN_ID+'-node'+str(i))+'\nLABEL='+repr(label)+'\nINDEX='+str(i)+'\n'+COLLECT,container=True)
   with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:all_ranks=sum(list(pool.map(collect,range(8))),[])
   assert sorted(r['rank'] for r in all_ranks)==list(range(64))
   for j,bs in enumerate([32,64,128,256,512]):
    cases=[r['cases'][j] for r in all_ranks]
    assert all(c['bs']==bs and c['correctness'] and len(c['samples_us'])==30 and c['references']==cases[0]['references'] for c in cases)
    maxima=[max(c['samples_us'][k] for c in cases) for k in range(30)]
    ordered=sorted(maxima);q=.95*(len(ordered)-1)
    report['results'].append({'label':label,'revision':sha,'bs':bs,'ranks':64,'samples':30,'p50_us':statistics.median(maxima),'p95_us':ordered[int(q)]+(q-int(q))*(ordered[math.ceil(q)]-ordered[int(q)]),'correctness':True,'max_diff':max(c['max_diff'] for c in cases)})
   report['state']='BATCH_COMPLETE'
   (cache/(RUN_ID+'-batch'+str(BATCH)+'.json')).write_text(json.dumps(report))
  report['npu_window_seconds']=round(570-(window_end-time.monotonic()),2)
  if report.get('state')=='BATCH_COMPLETE':
   # Release first; the cooldown is part of sharing policy, outside the measured window.
   time.sleep(60)
(cache/(RUN_ID+'-batch'+str(BATCH)+'.json')).write_text(json.dumps(report))
print(json.dumps(report,separators=(',',':')))
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    batch=args.pop('batch');run_id=args.pop('run_id')
    assert batch in (1,2,3)
    code='BATCH='+str(batch)+'\nRUN_ID='+repr(run_id)+'\nNPU_SOURCE='+repr(NPU_SOURCE)+'\nSUPERVISOR='+repr(SUPERVISOR)+'\nHOST='+repr(HOST)+'\nCOLLECT='+repr(COLLECT)+'\n'+JUMP
    with tempfile.TemporaryFile() as stream:
        stream.write(code.encode());stream.seek(0)
        result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=4500))
    (Path.cwd()/('hybrid-run-batch'+str(batch)+'.json')).write_text(json.dumps(result))
    print(json.dumps(result,separators=(',',':')))
    if result.get('state') not in ('BATCH_COMPLETE','WAITING_IDLE_WINDOW_ENDED','FRESH_GATE_NOT_IDLE'):raise SystemExit(1)

if __name__=='__main__':main()

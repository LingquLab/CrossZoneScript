"""Select and test two known public_fp8 hosts for the pinned EP16 smoke."""
from itertools import combinations
import json
from pathlib import Path
import shlex
from statistics import median
import subprocess
import sys
import time

from source_bundle import prepare

REVISION = "57848da6ff1f2e6e1b7034ce9ba8fd0d7020abe1"
BRANCH = "codex/combine-ht-multi-jetty"
HERE = Path(__file__).resolve().parent
DEVICES = list(range(8))
TIMED_OBJECT_SHA = "401eaf2270919592f0a7b846ea7964e1963dec3f06e8c6ea3f3638a9de1d2c9e"

# Keep the sibling inspect.py out of the standard library's import path.
original_path = sys.path[:]
try:
    sys.path[:] = [entry for entry in original_path if Path(entry).resolve() != HERE]
    from concurrent.futures import ThreadPoolExecutor
finally:
    sys.path[:] = original_path


def run(profiles, connection, temp, resume=None, workspace_base=False):
    compare = workspace_base == "timing-bs64-profile-check"
    profiled = compare or workspace_base == "timing-bs64-profile"
    timed = profiled or workspace_base in ("timing", "timing-bs64")
    code = (HERE / "ep16_remote.py").read_bytes()
    tokens = 64 if profiled or workspace_base == "timing-bs64" else 4
    result = {"revision": REVISION, "config": f"EP16 BS{tokens} H128 BF16 16:16 8+8+8+8 AIV"}
    targets = {}
    for index, profile in enumerate(profiles, 1):
        try:
            targets[index] = connection(profile, temp)[:-2]
        except (OSError, StopIteration, ValueError):
            continue

    def raw(host, action, *args, timeout=24):
        command = shlex.join(["python3", "-", action, *map(str, args)])
        return subprocess.run(targets[host] + [command], input=code, capture_output=True, timeout=timeout)

    def query(host, action, *args, timeout=24):
        try:
            proc = raw(host, action, *args, timeout=timeout)
            if proc.returncode != 0:
                error = proc.stderr.decode(errors="replace").lower()
                reason = next((value for value in ("connection timed out", "connection reset", "connection refused",
                              "connection closed", "permission denied", "host key verification failed",
                              "could not resolve", "no route to host") if value in error), None)
                return {"ssh_exit": proc.returncode, "ssh_reason": reason}
            return json.loads(proc.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            return {"error": type(error).__name__}

    def probe():
        with ThreadPoolExecutor(max_workers=max(1, len(targets))) as pool:
            return dict(zip(targets, pool.map(lambda host: query(host, "probe"), targets)))

    def tcp(primary, secondary, addresses):
        with subprocess.Popen(targets[primary] + ["python3 - listen"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as server:
            try:
                server.stdin.write(code)
                server.stdin.close()
                port = int(server.stdout.readline())
                reply = raw(secondary, "connect", port, *addresses, timeout=19)
                address = reply.stdout.decode().strip()
                if reply.returncode == 0 and address in addresses:
                    return f"{address}:{port}"
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            finally:
                if server.poll() is None:
                    server.terminate()

    def summarized(inventory):
        return {host: {key: row[key] for key in ("exit", "cards", "idle", "eids", "cann", "ssh_exit", "ssh_reason", "error")
                       if key in row} for host, row in inventory.items()}

    if workspace_base == "diagnose":
        return {"revision": REVISION, "diagnosis": query(1, "diagnose", resume[0] + "/retry-workspace-base")}
    if workspace_base == "profile-envelope":
        with ThreadPoolExecutor(2) as pool:
            origins = list(pool.map(lambda item: query(item[0], "profile_envelopes", item[1], item[2]),
                                    zip((1, 3), resume, range(2))))
        if not all(isinstance(origin, list) and len(origin) == 5 for origin in origins):
            return {"revision": REVISION, "hosts": origins, "stage": "read_profile"}
        rows = [max(round_, key=lambda row: row["acl_us"]) for round_ in zip(*origins)]
        return {"revision": REVISION, "slowest_ranks": rows}
    inventory = probe()
    result["preflight"] = summarized(inventory)
    if compare and resume and all(inventory.get(host, {}).get("exit") == 0 for host in (1, 3)):
        with ThreadPoolExecutor(2) as pool:
            origins = list(pool.map(lambda item: query(item[0], "profile_envelopes", item[1], item[2]),
                                    zip((1, 3), resume, range(2))))
        if all(isinstance(origin, list) and len(origin) == 5 for origin in origins):
            result["historical_slowest_ranks"] = [max(round_, key=lambda row: row["acl_us"]) for round_ in zip(*origins)]
    if resume and not timed:
        previous_logs = resume[0] + ("/retry-workspace-base" if workspace_base == "kernel" else
                                    "/retry-fresh-port" if workspace_base else "")
        result["previous_rank0"] = query(1, "diagnose", str(previous_logs).replace("\\", "/"))
        marker = "workspace" if workspace_base else "socket_bind"
        if workspace_base == "kernel":
            diag = result["previous_rank0"]
            if diag.get("pipeline_codes") != [-1] or "object_missing" not in dict(diag.get("diagnostics", [])):
                return dict(result, stage="previous_launch_diagnosis")
        elif marker not in result["previous_rank0"].get("markers", []):
            return dict(result, stage="previous_launch_diagnosis")
    available = [host for host, row in inventory.items() if row.get("exit") == 0 and row.get("cann")
                 and row.get("cards") == 8 and row.get("eids", 0) >= 8 and row.get("addresses")]
    pairs = [(a, b) for a, b in combinations(available, 2) if inventory[a]["boot"] != inventory[b]["boot"]
             and inventory[a]["eid_digest"] != inventory[b]["eid_digest"]]
    if resume:
        pairs = [pair for pair in pairs if pair == (1, 3)]
    pairs.sort(key=lambda pair: sum(len(inventory[host]["idle"]) for host in pair), reverse=True)
    reachable = []
    for a, b in pairs:
        if tcp(a, b, inventory[a]["addresses"]):
            reachable.append((a, b))
        elif not resume and tcp(b, a, inventory[b]["addresses"]):
            reachable.append((b, a))
    result["tcp_pairs"] = reachable
    if not reachable:
        return dict(result, stage="control_path_unavailable" if pairs else "two_distinct_hosts_unavailable")

    if workspace_base == "kernel" or timed:
        with ThreadPoolExecutor(2) as pool:
            result["objects"] = list(pool.map(lambda item: query(item[0], "stage_object", item[1]),
                                              zip((1, 3), resume)))
        if any(row.get("stage") not in ("object_staged", "already_staged") for row in result["objects"]):
            return dict(result, stage="pipeline_object")
        if timed and any(row.get("sha256") != TIMED_OBJECT_SHA for row in result["objects"]):
            return dict(result, stage="timing_object_mismatch")

    def pick(fresh):
        return next((pair for pair in reachable if all(fresh.get(host, {}).get("exit") == 0 and
                     fresh[host].get("idle") == DEVICES for host in pair)), None)

    deadline = time.monotonic() + 105
    while True:
        inventory = probe()
        pair = pick(inventory)
        if pair or time.monotonic() >= deadline:
            break
        time.sleep(12)
    result["occupancy"] = summarized(inventory)
    if not pair:
        return dict(result, stage="devices_busy")
    result["hosts"] = pair

    def stage_and_build(host):
        staging = 'umask 077; d=$(mktemp -d "$HOME/tilexr-validation/ht-ep16-57848da6.XXXXXXXX") && tar -xzf - -C "$d" && printf "%s\\n" "$d"'
        try:
            proc = subprocess.run(targets[host] + [staging], input=bundle, capture_output=True, timeout=60)
            path = proc.stdout.decode().strip()
            if proc.returncode or not path.startswith("/") or "\n" in path:
                return {"stage": "source_transfer", "exit": proc.returncode}
            return query(host, "build", path, timeout=495)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            return {"stage": "source_transfer", "error": type(error).__name__}

    if resume:
        builds = [{"stage": "built", "log_dir": path} for path in resume]
    else:
        bundle, detail = prepare(HERE / "remote.py", temp, revision=REVISION, branch=BRANCH)
        if bundle is None:
            return dict(result, source=detail, stage="source_preparation")
        with ThreadPoolExecutor(2) as pool:
            builds = list(pool.map(stage_and_build, pair))
    result["builds"] = builds
    if any(row.get("stage") != "built" for row in builds):
        return dict(result, stage="build")
    if workspace_base and workspace_base != "kernel":
        fixture_options = (["timing", "profile", "compare"] if compare else ["timing", "profile"] if profiled
                           else ["timing"] if timed else [])
        with ThreadPoolExecutor(2) as pool:
            result["fixture_builds"] = list(pool.map(lambda item: query(item[0], "rebuild_fixture",
                                                         item[1]["log_dir"], *fixture_options,
                                                         timeout=495 if profiled else 145), zip(pair, builds)))
        valid_builds = ("object_staged", "already_staged") if profiled else ("fixture_built",)
        if any(row.get("stage") not in valid_builds for row in result["fixture_builds"]):
            return dict(result, stage="fixture_build")
        if profiled and len({row["sha256"] for row in result["fixture_builds"]}) != 1:
            return dict(result, stage="profile_object_mismatch")

    inventory = probe()
    result["before_launch"] = summarized(inventory)
    if not all(inventory[host].get("exit") == 0 and inventory[host].get("idle") == DEVICES for host in pair):
        return dict(result, stage="devices_became_busy")
    verified = tcp(*pair, inventory[pair[0]]["addresses"])
    if not verified:
        return dict(result, stage="control_path_lost")
    address, _ = verified.split(":", 1)
    port = query(pair[0], "port", address).get("port")
    if not port:
        return dict(result, stage="control_port_unavailable")
    endpoint = f"{address}:{port}"
    with ThreadPoolExecutor(2) as pool:
        attempt = (workspace_base if timed else "retry-object" if workspace_base == "kernel" else "retry-workspace-base" if workspace_base
                   else "retry-fresh-port" if resume else "first")
        pending = [pool.submit(query, host, "launch", row["log_dir"], node, endpoint, attempt, timeout=125)
                   for node, (host, row) in enumerate(zip(pair, builds))]
        result["runs"] = [future.result() for future in pending]
    ranks = [rank for row in result["runs"] for rank in row.get("ranks", [])]
    result["rank_pass"] = sum(rank["passed"] for rank in ranks)
    if compare and result["rank_pass"] == 16:
        comparison = {"off": [], "on": []}
        for round_ in range(4, 12):
            slowest = max(ranks, key=lambda rank: rank["us"][round_])
            index, active, prepare, kernel, fence = slowest["segments"][round_]
            total = slowest["us"][round_]
            assert int(index) == round_ and abs(total - prepare - kernel - fence) < 0.2
            assert all(rank["segments"][round_][:2] == [index, active] for rank in ranks)
            comparison["on" if active else "off"].append([round_, slowest["rank"], total, prepare, kernel, fence])
        result["comparison"] = comparison
        for run in result["runs"]:
            run.pop("ranks")
        return dict(result, stage="complete")
    if timed and result["rank_pass"] == 16:
        samples = [rank["us"][1:] for rank in ranks]
        slowest = [max(values) for values in zip(*samples)]
        result["timing"] = {"samples": sum(map(len, samples)), "warmup_round_slowest_us": max(rank["us"][0] for rank in ranks),
                            "round_slowest_us": slowest, "round_slowest_median_us": median(slowest),
                            "rank_median_us": median(value for rank in samples for value in rank)}
        if profiled:
            left, right = (run["profile"] for run in result["runs"])
            result["profile_max_ticks_by_round"] = {
                stage: [max(a, b) for a, b in zip(values, right[stage])] for stage, values in left.items()}
            for run in result["runs"]:
                run.pop("profile")
                run.pop("ranks")
    return dict(result, stage="complete" if result["rank_pass"] == 16 else "pipeline")

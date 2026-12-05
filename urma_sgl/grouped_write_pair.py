"""复用扩展 Host，连续执行 hidden=5120 和 2560 的 WRITE 矩阵。"""

from pathlib import Path
import time

import grouped_write_expanded as expanded
import grouped_write_sweep as base


HIDDEN_SIZES = (5120, 2560)
PIN = "b45b9367eed49b9e8c645f425d1ab89719d9836a"
JOB = expanded.JOB + "-5round"
STAGE = Path.cwd() / "urma-64clos-write-pair-5round"


def run_pair(pool, hosts, secret, state, deadline):
    runner = base.runner
    remaining = [hidden for hidden in HIDDEN_SIZES if str(hidden) not in state["finished"]]
    if not remaining:
        return "finished"

    last_idle = None
    while True:
        if time.monotonic() + len(remaining) * base.GROUP_TIMEOUT + 60 >= deadline:
            return "no_idle_window"
        nodes = list(pool.map(lambda host: runner.execute(host, secret, runner.occupancy, ""), hosts))
        idle = [row.get("busy") == [] and row.get("unknown") == [] for row in nodes]
        if all(idle):
            break
        if idle != last_idle:
            runner.event(stage="waiting_idle", hidden=remaining[0], idle=idle)
            last_idle = idle
        time.sleep(5)

    for hidden in remaining:
        state["pending"] = hidden
        runner.save(state)
        runner.event(stage="running_hidden", hidden=hidden, planned=len(base.CASES))
        port = 52000 + 160 * HIDDEN_SIZES.index(hidden)
        jobs = [pool.submit(runner.execute, host, secret, base.run_node, index, hidden, hosts[0], port)
                for index, host in enumerate(hosts)]
        nodes = [job.result().get("rows", {}) for job in jobs]
        if any(set(rows) != base.CASES for rows in nodes):
            return "hidden_evidence_incomplete"
        state["finished"][str(hidden)] = {
            case: result if isinstance(result, dict) and all(rows[case] is True for rows in nodes[1:]) else None
            for case, result in nodes[0].items()
        }
        state["pending"] = None
        runner.save(state)
        runner.event(stage="finished_hidden", hidden=hidden,
                     passed=sum(v is not None for v in state["finished"][str(hidden)].values()))
    return "finished"


if __name__ == "__main__":
    base.PIN, base.JOB = PIN, JOB
    base.STAGE, base.SOURCE_STAGE = STAGE, STAGE
    base.HIDDEN_SIZES = HIDDEN_SIZES
    base.sweep = run_pair
    raise SystemExit(base.main())

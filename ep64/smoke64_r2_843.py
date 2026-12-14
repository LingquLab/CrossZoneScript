"""Run a fresh smoke attempt using the master address proven by the CPU TCPStore check."""
import json
from pathlib import Path
import smoke64_843 as smoke

base = smoke.ROOT
network = json.loads((base / "rendezvous-network.json").read_text())
assert network["selected_master_address"] == "7.248.102.57"
assert len(network["tcpstore"]) == 8 and all(row["exit"] == 0 for row in network["tcpstore"])
assert "7.248.102.57" in network["reachable_master_addresses"]
control = base / "smoke64-r2-control"
control.mkdir(exist_ok=False)
smoke.ROOT = control
smoke.RUN = smoke.REMOTE + "/smoke64-02"
smoke.SETUP = smoke.SETUP.replace("smoke64-01", "smoke64-02")
smoke.RUNNER = (smoke.RUNNER.replace("smoke64-01", "smoke64-02")
                .replace("192.168.0.50", "7.248.102.57")
                .replace("data0.505", "bond0.700")
                .replace("49830", "49833"))
smoke.SMOKE = smoke.SMOKE.replace("torch.npu.set_device(local)",
    "print(json.dumps(dict(rank=rank,stage='worker_started')),flush=True)\n"
    "torch.npu.set_device(local)\n"
    "print(json.dumps(dict(rank=rank,stage='process_group_begin')),flush=True)")
(control / "configuration.json").write_text(json.dumps(dict(
    revision=smoke.REV, master_address="7.248.102.57", control_interface="bond0.700", port=49833,
    evidence="8/8 CPU TCPStore passed; data0.505 master was unreachable from the other 7 nodes"), indent=2))
compile(smoke.SMOKE, "smoke64-02.py", "exec")
smoke.main()

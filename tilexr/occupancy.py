"""Read the eight-device process table emitted by the EP64 hosts."""
import re
import subprocess


def idle_from_table(output):
    header = re.search(r"\bProcess\s+id\b", output, re.I)
    if not header:
        raise ValueError("npu-smi overview has no process table")
    table = output[header.end():]
    if re.search(r"(?m)^\s*\|\s*\d+(?:\s+\d+)?\s*\|\s*[1-9]\d*\s*\|",table):
        return False
    empty = {int(i) for i in re.findall(r"No running processes found in NPU\s+(\d+)\b",table,re.I)}
    if empty == set(range(8)):
        return True
    raise ValueError(f"npu-smi overview confirms {len(empty)}/8 empty devices and no recognizable process row")


def node_idle():
    proc = subprocess.run(["npu-smi","info"],capture_output=True,text=True,timeout=15,check=True)
    return idle_from_table(proc.stdout)


if __name__=="__main__":
    print("IDLE" if node_idle() else "BUSY")

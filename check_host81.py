"""Green-side launcher for read-only availability check on 90.90.93.81."""

import json
import os
import pathlib
import shutil
import subprocess
import sys

HOST = "90.90.93.81"


def clean(text, limit=2000):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or (32 <= ord(ch) <= 126))
    return text[:limit]


def find_ssh_executables():
    candidates = []
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    win_ssh = pathlib.Path(windir) / "System32" / "OpenSSH" / "ssh.exe"
    if win_ssh.is_file():
        candidates.append(("windows_openssh", str(win_ssh)))
    which_ssh = shutil.which("ssh")
    if which_ssh and os.path.isfile(which_ssh):
        norm = os.path.normcase(os.path.abspath(which_ssh))
        if all(os.path.normcase(os.path.abspath(p)) != norm for _, p in candidates):
            candidates.append(("path_ssh", which_ssh))
    return candidates


def find_ssh_dirs():
    dirs = []
    for base in (os.environ.get("USERPROFILE"), os.path.expanduser("~")):
        if not base:
            continue
        p = pathlib.Path(base) / ".ssh"
        if p.is_dir():
            norm = os.path.normcase(str(p.resolve()))
            if all(os.path.normcase(str(d.resolve())) != norm for d in dirs):
                dirs.append(p)
    return dirs


def find_key_files(ssh_dirs):
    keys = []
    seen = set()
    preferred = ("id_ed25519", "id_rsa", "id_ecdsa")
    for d in ssh_dirs:
        names = []
        for name in preferred:
            if (d / name).is_file():
                names.append(name)
        try:
            for item in sorted(d.iterdir()):
                if item.is_file() and item.name.endswith(".pub"):
                    stem = item.name[:-4]
                    priv = d / stem
                    if priv.is_file() and stem not in names:
                        names.append(stem)
        except OSError:
            pass
        for name in names:
            priv = d / name
            norm = os.path.normcase(str(priv.resolve()))
            if norm not in seen:
                seen.add(norm)
                keys.append(priv)
    return keys


def find_config_matches(ssh_dirs):
    matches = []
    for d in ssh_dirs:
        cfg = d / "config"
        if not cfg.is_file():
            continue
        try:
            blocks = []
            cur = None
            for raw in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(None, 1)
                if len(parts) < 2:
                    continue
                k, v = parts[0].lower(), parts[1].strip()
                if k == "host":
                    cur = {"hosts": v.split(), "hostname": "", "user": "", "port": "", "identity": []}
                    blocks.append(cur)
                elif cur is not None:
                    if k in ("hostname", "user", "port"):
                        cur[k] = v
                    elif k == "identityfile":
                        cur["identity"].append(os.path.basename(v.strip('"').strip("'")))
            for b in blocks:
                hn = b["hostname"]
                for h in b["hosts"]:
                    if "*" in h or "?" in h:
                        continue
                    if hn == HOST or hn.startswith("90.90.93.") or h.endswith("81"):
                        matches.append({
                            "host": h,
                            "hostname": hn,
                            "user": b["user"],
                            "port": b["port"],
                            "identity_basenames": b["identity"],
                        })
        except OSError:
            pass
    return matches


def check_ssh_agent():
    res = {}
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    for label, exe in (
        ("windows_ssh_add", str(pathlib.Path(windir) / "System32" / "OpenSSH" / "ssh-add.exe")),
        ("path_ssh_add", shutil.which("ssh-add") or ""),
    ):
        if not exe or not os.path.isfile(exe):
            continue
        try:
            p = subprocess.run([exe, "-l"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5)
            lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
            res[label] = {"rc": p.returncode, "identity_count": len(lines) if p.returncode == 0 else 0}
        except Exception as exc:
            res[label] = {"rc": -1, "err": type(exc).__name__}
    return res


def main():
    remote_script = (pathlib.Path(__file__).resolve().parent / "remote_host81_probe.py").read_text(encoding="utf-8")
    ssh_exes = find_ssh_executables()
    ssh_dirs = find_ssh_dirs()
    keys = find_key_files(ssh_dirs)
    cfg_matches = find_config_matches(ssh_dirs)
    agent_info = check_ssh_agent()

    out = {
        "host": HOST,
        "ssh_executables": [{"label": lbl, "basename": os.path.basename(p)} for lbl, p in ssh_exes],
        "key_basenames": [k.name for k in keys],
        "config_matches": cfg_matches,
        "ssh_agent": agent_info,
        "attempts": [],
        "ssh_ok": False,
        "selected": None,
        "data": None,
    }

    probe_plan = []
    for lbl, exe in ssh_exes:
        probe_plan.append((f"{lbl}:default", exe, []))
        for k in keys:
            probe_plan.append((f"{lbl}:key:{k.name}", exe, ["-i", str(k), "-o", "IdentitiesOnly=yes"]))

    for name, exe, extra in probe_plan:
        cmd = [
            exe, "-T",
            "-o", "BatchMode=yes",
            "-o", "PreferredAuthentications=publickey",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "UpdateHostKeys=no",
            "-o", "ConnectTimeout=8",
            *extra,
            f"root@{HOST}",
            "python3 -",
        ]
        try:
            p = subprocess.run(cmd, input=remote_script, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=65)
            att = {"method": name, "rc": p.returncode}
            if p.returncode == 0 and p.stdout.strip():
                out["ssh_ok"] = True
                out["selected"] = name
                try:
                    out["data"] = json.loads(p.stdout)
                except ValueError:
                    out["data"] = {"raw": clean(p.stdout, 16000)}
                out["attempts"].append(att)
                break
            att["err"] = clean(p.stderr, 260)
            out["attempts"].append(att)
        except subprocess.TimeoutExpired:
            out["attempts"].append({"method": name, "rc": -124, "err": "timeout"})
        except Exception as exc:
            out["attempts"].append({"method": name, "rc": -1, "err": clean(str(exc), 200)})

    text = json.dumps(out, ensure_ascii=True, indent=2)
    if len(text.encode("utf-8")) > 60000:
        if isinstance(out.get("data"), dict):
            out["data"]["npu_smi_info"] = {"truncated": True}
        text = json.dumps(out, ensure_ascii=True, indent=2)[:60000]
    sys.stdout.write(text + "\n")


if __name__ == "__main__":
    main()

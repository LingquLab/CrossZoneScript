"""Trigger reboot on 90.90.93.81, wait for new boot_id, and run read-only NPU probe."""

import datetime
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

HOST = "90.90.93.81"
POLL_BUDGET_SECONDS = 720
POLL_INTERVAL_SECONDS = 15
SETTLE_MAX_SECONDS = 60


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def clean(text, limit=1000):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or (32 <= ord(ch) <= 126))
    return text[:limit]


def find_ssh_cmd_prefix():
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    win_ssh = pathlib.Path(windir) / "System32" / "OpenSSH" / "ssh.exe"
    exes = []
    if win_ssh.is_file():
        exes.append(str(win_ssh))
    which_ssh = shutil.which("ssh")
    if which_ssh and os.path.isfile(which_ssh):
        norm = os.path.normcase(os.path.abspath(which_ssh))
        if all(os.path.normcase(os.path.abspath(p)) != norm for p in exes):
            exes.append(which_ssh)

    keys = []
    seen = set()
    for base in (os.environ.get("USERPROFILE"), os.path.expanduser("~")):
        if not base:
            continue
        d = pathlib.Path(base) / ".ssh"
        if not d.is_dir():
            continue
        for name in ("id_ed25519_deploy", "id_ed25519", "id_rsa", "id_ecdsa"):
            p = d / name
            if p.is_file():
                norm = os.path.normcase(str(p.resolve()))
                if norm not in seen:
                    seen.add(norm)
                    keys.append(p)
        try:
            for item in sorted(d.iterdir()):
                if item.is_file() and item.name.endswith(".pub"):
                    p = d / item.name[:-4]
                    if p.is_file():
                        norm = os.path.normcase(str(p.resolve()))
                        if norm not in seen:
                            seen.add(norm)
                            keys.append(p)
        except OSError:
            pass

    base_opts = [
        "-T",
        "-o", "BatchMode=yes",
        "-o", "PreferredAuthentications=publickey",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "UpdateHostKeys=no",
        "-o", "ConnectTimeout=8",
    ]
    for exe in exes:
        for k in keys:
            prefix = [exe, *base_opts, "-i", str(k), "-o", "IdentitiesOnly=yes", f"root@{HOST}"]
            try:
                p = subprocess.run(
                    [*prefix, "cat /proc/sys/kernel/random/boot_id"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15,
                )
                if p.returncode == 0 and p.stdout.strip():
                    return prefix, f"{os.path.basename(exe)}:{k.name}", p.stdout.strip()
            except Exception:
                continue
        prefix = [exe, *base_opts, f"root@{HOST}"]
        try:
            p = subprocess.run(
                [*prefix, "cat /proc/sys/kernel/random/boot_id"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15,
            )
            if p.returncode == 0 and p.stdout.strip():
                return prefix, f"{os.path.basename(exe)}:default", p.stdout.strip()
        except Exception:
            continue
    return None, None, None


def save_receipt(path, data):
    try:
        path.write_text(json.dumps(data, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def main():
    receipt_path = pathlib.Path("host81-reboot-receipt.json")
    remote_probe_src = (pathlib.Path(__file__).resolve().parent / "remote_host81_probe.py").read_text(encoding="utf-8")

    out = {
        "host": HOST,
        "started_utc": utc_now(),
        "ssh_method": None,
        "pre_boot_id": None,
        "pre_uptime": None,
        "reboot_triggered": False,
        "reboot_trigger_rc": None,
        "reboot_trigger_utc": None,
        "went_down": False,
        "came_back": False,
        "post_boot_id": None,
        "boot_changed": False,
        "reconnect_elapsed_seconds": None,
        "settle_npu_counts": [],
        "last_poll_err": None,
        "post_probe": None,
        "finished_utc": None,
    }

    prefix, method, pre_boot_id = find_ssh_cmd_prefix()
    out["ssh_method"] = method
    out["pre_boot_id"] = pre_boot_id
    if not prefix:
        out["last_poll_err"] = "pre_reboot_ssh_failed"
        out["finished_utc"] = utc_now()
        save_receipt(receipt_path, out)
        sys.stdout.write(json.dumps(out, ensure_ascii=True, indent=2) + "\n")
        return

    try:
        up = subprocess.run([*prefix, "uptime"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        if up.returncode == 0:
            out["pre_uptime"] = clean(up.stdout.strip(), 200)
    except Exception:
        pass

    save_receipt(receipt_path, out)

    # Trigger reboot asynchronously after 2s so SSH exits cleanly before sshd stops.
    reboot_cmd = "nohup bash -c 'sleep 2 && (systemctl reboot || /sbin/reboot)' >/dev/null 2>&1 </dev/null & echo REBOOT_SCHEDULED"
    out["reboot_trigger_utc"] = utc_now()
    t0 = time.monotonic()
    try:
        rp = subprocess.run([*prefix, reboot_cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
        out["reboot_trigger_rc"] = rp.returncode
        out["reboot_triggered"] = (rp.returncode == 0 and "REBOOT_SCHEDULED" in rp.stdout) or rp.returncode == 255
        if not out["reboot_triggered"]:
            out["last_poll_err"] = clean(rp.stderr or rp.stdout, 300)
    except subprocess.TimeoutExpired:
        out["reboot_trigger_rc"] = -124
        out["reboot_triggered"] = True
    except Exception as exc:
        out["reboot_trigger_rc"] = -1
        out["last_poll_err"] = clean(str(exc), 300)

    save_receipt(receipt_path, out)

    if not out["reboot_triggered"]:
        out["finished_utc"] = utc_now()
        save_receipt(receipt_path, out)
        sys.stdout.write(json.dumps(out, ensure_ascii=True, indent=2) + "\n")
        return

    # Give the machine initial time to go down.
    time.sleep(15)
    deadline = t0 + POLL_BUDGET_SECONDS
    while time.monotonic() < deadline:
        try:
            cp = subprocess.run(
                [*prefix, "cat /proc/sys/kernel/random/boot_id"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12,
            )
            if cp.returncode == 0 and cp.stdout.strip():
                bid = cp.stdout.strip()
                if bid != pre_boot_id:
                    out["came_back"] = True
                    out["post_boot_id"] = bid
                    out["boot_changed"] = True
                    out["reconnect_elapsed_seconds"] = round(time.monotonic() - t0, 1)
                    break
                else:
                    out["last_poll_err"] = "still_same_boot_id"
            else:
                out["went_down"] = True
                out["last_poll_err"] = clean(cp.stderr, 200)
        except subprocess.TimeoutExpired:
            out["went_down"] = True
            out["last_poll_err"] = "ssh_poll_timeout"
        except Exception as exc:
            out["went_down"] = True
            out["last_poll_err"] = clean(str(exc), 200)
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(POLL_INTERVAL_SECONDS, remaining))

    save_receipt(receipt_path, out)

    if out["came_back"]:
        # Allow Ascend driver/dmp_daemon up to SETTLE_MAX_SECONDS to bring all 16 NPUs online.
        settle_deadline = time.monotonic() + SETTLE_MAX_SECONDS
        while time.monotonic() < settle_deadline:
            try:
                sp = subprocess.run(
                    [*prefix, "npu-smi info -l 2>/dev/null | grep -E 'Total Count' || true"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12,
                )
                line = clean(sp.stdout.strip(), 100)
                out["settle_npu_counts"].append({"t": round(time.monotonic() - t0, 1), "out": line})
                if "16" in line:
                    break
            except Exception:
                pass
            if time.monotonic() < settle_deadline:
                time.sleep(10)

        try:
            pp = subprocess.run(
                [*prefix, "python3 -"],
                input=remote_probe_src, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=65,
            )
            if pp.returncode == 0 and pp.stdout.strip():
                try:
                    out["post_probe"] = json.loads(pp.stdout)
                except ValueError:
                    out["post_probe"] = {"raw": clean(pp.stdout, 12000)}
            else:
                out["post_probe"] = {"rc": pp.returncode, "err": clean(pp.stderr, 400)}
        except subprocess.TimeoutExpired:
            out["post_probe"] = {"rc": -124, "err": "probe_timeout"}
        except Exception as exc:
            out["post_probe"] = {"rc": -1, "err": clean(str(exc), 300)}

    out["finished_utc"] = utc_now()
    save_receipt(receipt_path, out)

    text = json.dumps(out, ensure_ascii=True, indent=2)
    if len(text.encode("utf-8")) > 60000:
        if isinstance(out.get("post_probe"), dict):
            out["post_probe"]["npu_smi_info"] = {"truncated": True}
        text = json.dumps(out, ensure_ascii=True, indent=2)[:60000]
    sys.stdout.write(text + "\n")


if __name__ == "__main__":
    main()

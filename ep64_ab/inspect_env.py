#!/usr/bin/env python3
"""Read-only, secret-redacted inspection of green-local D:\\project\\moegaMoePod\\环境信息."""
import json
from pathlib import Path
import re
import sys

SECRET_LINE_RE = re.compile(
    r"^(\s*(?:密码|口令|密钥|password|passwd|pwd|secret|token|api[_-]?key)\s*[:：=]?)\s*(.+)$",
    re.I,
)
WAF_STRIP_RE = re.compile(r"['\"`<>;|&${}]")


def sanitize_line(line: str) -> str:
    m = SECRET_LINE_RE.match(line)
    if m:
        line = f"{m.group(1)} ***REDACTED***"
    # Also redact inline password=... or pass=...
    line = re.sub(r"(?i)(password|passwd|pwd|token|secret)\s*[:=]\s*\S+", r"\1=***REDACTED***", line)
    line = WAF_STRIP_RE.sub(" ", line)
    return line.strip()[:180]


def main():
    env_dir = Path(r"D:\project\moegaMoePod\环境信息")
    out = {"exists": env_dir.exists(), "files": []}
    if not env_dir.is_dir():
        print(json.dumps(out, ensure_ascii=False))
        return 0
    for p in sorted(env_dir.iterdir()):
        if not p.is_file():
            continue
        item = {"name": p.name, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime)}
        if p.suffix.lower() in (".md", ".txt", ".json", ".yaml", ".yml", ".ini", ".cfg", ""):
            raw = p.read_bytes()[:16384]
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("gb18030", errors="replace")
            lines = [sanitize_line(ln) for ln in text.splitlines() if ln.strip()]
            item["lines"] = lines[:60]
        out["files"].append(item)
    payload = json.dumps(out, ensure_ascii=False)
    if len(payload.encode("utf-8")) > 3600:
        for item in out["files"]:
            if "lines" in item:
                item["lines"] = item["lines"][:25]
        payload = json.dumps(out, ensure_ascii=False)
    print(payload)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(2)

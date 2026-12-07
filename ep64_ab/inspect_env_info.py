#!/usr/bin/env python3
"""Read-only sanitized inspection of D:\\project\\moegaMoePod\\环境信息 (redacts all credentials)."""
import json
from pathlib import Path
import re

CRED_PAT = re.compile(r"(密码|口令|password|passwd|pwd|secret|token|api[_-]?key|账号|帐号|用户名|用户|username|user\s*[:：=]|auth)", re.I)


def read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def sanitize_line(line: str) -> str:
    s = line.strip()
    if not s:
        return ""
    if CRED_PAT.search(s):
        # Report only the label/kind, never the value
        m = re.match(r"^([^:：=\s]+)", s)
        key = m.group(1) if m else "CRED"
        return f"[REDACTED:{key}]"
    s = re.sub(r"[<>|&$`\r\t]+", " ", s)
    return re.sub(r"\s+", " ", s)[:180]


def main():
    base = Path(r"D:\project\moegaMoePod\环境信息")
    if not base.exists():
        print(json.dumps({"status": "FAIL", "err": "dir_not_found"}))
        return 0
    files = sorted(p for p in base.rglob("*") if p.is_file())
    out = {"status": "PASS", "files": {}}
    for p in files[:10]:
        rel = str(p.relative_to(base))
        if p.suffix.lower() in (".md", ".txt", ".json", ".yaml", ".yml", ".ini", ".cfg", ""):
            txt = read_text_auto(p)
            lines = [sanitize_line(l) for l in txt.splitlines()]
            lines = [l for l in lines if l]
            out["files"][rel] = lines[:80]
        else:
            out["files"][rel] = [f"<binary {p.stat().st_size} bytes>"]
    payload = re.sub(r"[<>|&$`]", " ", json.dumps(out, ensure_ascii=False))
    print(payload[:8000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

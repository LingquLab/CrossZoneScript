"""Read-only directory listing and Markdown heading inventory for D:\\work\\UBX攻关\\combine."""

import datetime
import json
import pathlib
import sys

TARGET_DIR = pathlib.Path(r"D:\work\UBX攻关\combine")


def main():
    out = {
        "target_dir": str(TARGET_DIR),
        "exists": TARGET_DIR.exists(),
        "is_dir": TARGET_DIR.is_dir(),
        "files": [],
    }
    if not TARGET_DIR.is_dir():
        sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        return

    for item in sorted(TARGET_DIR.rglob("*")):
        if not item.is_file():
            continue
        stat = item.stat()
        rel = str(item.relative_to(TARGET_DIR)).replace("\\", "/")
        entry = {
            "rel_path": rel,
            "bytes": stat.st_size,
            "mtime_utc": datetime.datetime.fromtimestamp(stat.st_mtime, datetime.timezone.utc).isoformat(),
        }
        if item.suffix.lower() in (".md", ".txt"):
            text = item.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            entry["lines"] = len(lines)
            headings = []
            in_fence = False
            for idx, ln in enumerate(lines, 1):
                s = ln.strip()
                if s.startswith("```"):
                    in_fence = not in_fence
                    continue
                if not in_fence and s.startswith("#"):
                    headings.append({"line": idx, "heading": s[:140]})
            entry["headings"] = headings[:120]
        out["files"].append(entry)

    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()

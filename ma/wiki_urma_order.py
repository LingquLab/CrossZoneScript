import json
import shutil
import subprocess
import sys


def main() -> int:
    wiki = shutil.which("wiki") or shutil.which("wiki.exe")
    if not wiki:
        print("MISSING_WIKI_CLI")
        return 2

    auth = subprocess.run(
        [wiki, "auth", "status"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    auth_out = (auth.stdout + "\n" + auth.stderr).strip()
    if auth.returncode != 0 or "已认证" not in auth_out:
        print("WIKI_NOT_AUTH:", auth.returncode, auth_out[:300])
        return 3
    print("AUTH_OK")

    queries = [
        "place_order",
        "URMA 保序",
        "comp_order fence",
        "UDMA 强序",
        "RO SO 保序",
    ]
    for q in queries:
        p = subprocess.run(
            [wiki, "doc", "search", "--range", "全系统", "--page-size", "10", q],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
        print(f"=== QUERY: {q} rc={p.returncode} ===")
        if p.returncode != 0:
            print("ERR:", p.stderr[:300])
            continue
        try:
            data = json.loads(p.stdout)
            recs = data.get("records", [])
            total = data.get("total_records")
            print(f"total={total} returned={len(recs)}")
            for r in recs[:6]:
                title = r.get("title", "")
                url = r.get("url", "")
                snips = r.get("content_match_snippets", [])[:3]
                print(f"- {title} | {url}")
                for s in snips:
                    print("  *", s.replace("\n", " ")[:280])
        except Exception as e:
            print("PARSE_ERR:", e, p.stdout[:400])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Read-only bounded extractor for UBX Combine design and implementation docs."""

import pathlib
import sys

TARGET_DIR = pathlib.Path(r"D:\work\UBX攻关\combine")
FILES = [
    "UBX_Combine_EP16_Design.md",
    "UBX_Combine_EP16_Implementation.md",
]


def sanitize_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)


def transform_markdown(text):
    lines = sanitize_text(text).splitlines()
    out = []
    in_fence = False
    fence_header = ""
    fence_lines = []
    fence_start = 0

    for idx, ln in enumerate(lines, 1):
        stripped = ln.strip()
        if not in_fence and stripped.startswith("```"):
            in_fence = True
            fence_header = stripped
            fence_lines = []
            fence_start = idx
            continue
        if in_fence and stripped.startswith("```"):
            if len(fence_lines) < 10:
                out.append(fence_header)
                out.extend(fence_lines)
                out.append("```")
            else:
                out.append(f"[Condensed block lines {fence_start}-{idx} ({len(fence_lines)} lines, lang={fence_header[3:].strip() or 'text'}):]")
                for j, fl in enumerate(fence_lines, 1):
                    s = fl.strip()
                    if s:
                        out.append(f"  - L{j}: {s}")
            in_fence = False
            fence_lines = []
            continue
        if in_fence:
            fence_lines.append(ln)
        else:
            out.append(ln)

    if in_fence:
        out.append(f"[Unclosed block from line {fence_start} ({len(fence_lines)} lines)]")
    return "\n".join(out)


def main():
    chunks = []
    for name in FILES:
        p = TARGET_DIR / name
        if not p.is_file():
            chunks.append(f"=== MISSING: {name} ===")
            continue
        raw = p.read_text(encoding="utf-8", errors="replace")
        chunks.append(f"=== FILE: {name} ({p.stat().st_size} bytes) ===\n")
        chunks.append(transform_markdown(raw))
        chunks.append("\n")

    result = "\n".join(chunks)
    encoded = result.encode("utf-8")
    if len(encoded) > 62000:
        result = encoded[:62000].decode("utf-8", errors="ignore") + "\n[TRUNCATED]\n"
    if not result.endswith("\n"):
        result += "\n"
    sys.stdout.buffer.write(result.encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()

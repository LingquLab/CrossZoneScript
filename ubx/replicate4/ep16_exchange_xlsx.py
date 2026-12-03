"""Build a green-local Excel workbook from saved EP16 clock-aligned measurements."""
import argparse
from collections import defaultdict
from decimal import Decimal, localcontext
import io
import json
import math
from pathlib import Path
import shlex
import statistics
import tarfile
from xml.etree import ElementTree
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

import benchmark
from ep16_first_hop_exchange import GROUPS, TOKENS12


REVISION = "cad038cb84ebe1ea8fb64390a4693f7a09376a0b"
HOST = "90.90.93.188"
WARMUP, MEASURED = 10, 50
TICK_HZ = 1_000_000_000
BYTES_PER_TOKEN = 4096
LABELS = {"within_4p": "4P 组内", "same_zone_across_4p": "同区跨组"}
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def collect_records():
    root = "/root/ubx-ep16-first-hop-cad038c"
    members = ["build-revision"]
    for mode, devices in GROUPS.items():
        group = f"exchange36-{mode}-1"
        members.append(f"{group}/summary.json")
        for tokens in TOKENS12:
            for rank in range(len(devices)):
                timing = f"{group}/{mode}/tokens{tokens}/rank{rank}.timings.jsonl"
                members.extend([timing, timing + ".clock.json"])
    cmd = shlex.join(["tar", "-cz", "-C", root, *members])
    payload = benchmark.ssh(HOST, cmd, timeout=180, stage="collect saved EP16 measurements")
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as bundle:
        entries = bundle.getmembers()
        assert len(entries) == len(members) and {entry.name for entry in entries} == set(members)
        assert all(entry.isfile() for entry in entries)
        return {entry.name: bundle.extractfile(entry).read() for entry in entries}


def latency(samples):
    ordered = sorted(samples)
    return statistics.mean(samples), ordered[math.ceil(.95 * len(ordered)) - 1], ordered[-1]


def close_enough(expected, actual):
    assert math.isclose(float(expected), float(actual), rel_tol=1e-10, abs_tol=1e-10), (expected, actual)


def input_rows(files, prefix, rank, forwarders):
    timing = f"{prefix}/rank{rank}.timings.jsonl"
    rows = [json.loads(line) for line in files[timing].splitlines()]
    assert [row["round"] for row in rows] == list(range(WARMUP + MEASURED))
    model = json.loads(files[timing + ".clock.json"])
    assert (model["rank"], model["state"], model["frequency"]) == (rank, 2, TICK_HZ)
    for row in rows:
        assert len(row["cores"]) == forwarders
        assert all(0 < row["clock_deadline"] <= start < end for start, end in row["cores"])
        assert row["issue_begin"] == min(start for start, _ in row["cores"])
        assert row["drain_end"] == max(end for _, end in row["cores"])
    return rows[WARMUP:], model


def relative_cycle(model, cycle, target):
    with localcontext() as context:
        context.prec = 40
        return Decimal(cycle - target) + Decimal(str(model["offset"])) + (
            Decimal(str(model["rate"])) * (cycle - model["anchor"]))


def make_tables(files):
    assert files["build-revision"].decode().strip() == REVISION
    sheets = [
        ("实验说明", ["项目", "记录"], [24, 105], []),
        ("档位汇总", ["拓扑", "每目标 token 数", "每卡活跃 AIV", "每目标 AIV", "正式轮数", "每卡字节数",
                    "四卡总字节数", "最慢卡均值 (µs)", "最慢卡 P95 (µs)", "最慢卡最大值 (µs)", "总带宽 (GB/s)",
                    "起跑偏差均值 (ns)", "起跑偏差 P95 (ns)", "起跑偏差最大值 (ns)"], [], []),
        ("逐卡汇总", ["拓扑", "每目标 token 数", "逻辑 rank", "物理卡", "均值 (µs)", "P95 (µs)", "最大值 (µs)"], [], []),
        ("逐轮汇总", ["拓扑", "每目标 token 数", "正式轮", "原始轮号", "每卡活跃 AIV", "四卡总字节数",
                    "最慢卡", "最慢卡耗时 (µs)", "总带宽 (GB/s)", "起跑偏差 (ns)", "共同目标 (cycle)"], [], []),
        ("逐卡逐轮", ["拓扑", "每目标 token 数", "正式轮", "原始轮号", "逻辑 rank", "物理卡", "活跃 AIV",
                    "发送字节数", "MTE3 首笔 (cycle)", "MTE3 排空 (cycle)", "耗时 (µs)",
                    "共同目标 (cycle)", "本地目标 (cycle)", "对齐首笔相对目标 (ns)"], [], []),
        ("逐核逐轮", ["拓扑", "每目标 token 数", "正式轮", "原始轮号", "逻辑 rank", "源卡", "AIV", "目标卡",
                    "首 token 索引", "发送 token 数", "发送字节数", "MTE3 首笔 (cycle)",
                    "MTE3 排空 (cycle)", "耗时 (µs)", "对齐首笔相对目标 (ns)"], [], []),
        ("时钟模型", ["拓扑", "每目标 token 数", "逻辑 rank", "物理卡", "状态", "频率 (Hz)", "Anchor (cycle)",
                    "Offset (cycle)", "Rate", "Span (cycle)", "采样数", "Generation", "创建时间 (Unix ms)"], [], []),
    ]
    notes, summary, ranks, rounds, rank_rounds, core_rounds, models = [sheet[3] for sheet in sheets]
    notes.extend([
        ("实验", "EP16 四卡互发。每张源卡按目标分配发送 AIV。"),
        ("实机与提交", HOST + " · " + REVISION),
        ("4P 组内", "物理卡 0、1、2、3"),
        ("同区跨组", "物理卡 0、4、8、12"),
        ("测试档位", "每个目标 1、4、8、16、32、64、128、256、512 个 token"),
        ("数据大小", "每 token 4096 B。每张卡向另外三张卡发送，四张卡共 12 条有向路径。"),
        ("活跃核数", "每个目标启用 min(token 数, 12) 个 AIV。512-token 档每核最多预载 43 个 token。"),
        ("采样范围", "每档预热 10 轮、正式测试 50 轮。正式轮 1–50 对应原始轮号 10–59。"),
        ("计时边界", "从下发第一条 MTE3 前到最后一笔 MTE3 排空。设备完成预载后按共同时间起跑。每轮目标间隔 10 ms。"),
        ("轮末同步", "各卡写入完成后进入四卡 barrier，通过后才能进入下一轮。发送计时在 barrier 前结束。"),
        ("最慢卡耗时", "同卡最晚排空减最早下发，再对每轮四张卡的耗时取最大值。"),
        ("带宽", "四卡总字节数 ÷ 最慢卡耗时（µs）÷ 1000，单位为十进制 GB/s。档位带宽以 50 轮最慢卡耗时均值为分母。"),
        ("P95", "对 50 个正式样本升序排列，取第 48 个值，沿用实机脚本的最近秩法。"),
        ("起跑偏差", "将各卡首笔 MTE3 时间换算到共同参考时钟，每轮取最大值与最小值之差。"),
        ("时间戳精度", "绝对 cycle 以文本保存完整整数。耗时、起跑偏差和带宽以数值保存，可筛选和计算。"),
        ("源记录", "服务器原始 rank*.timings.jsonl、时钟模型和逐档 summary.json。"),
    ])
    for mode, devices in GROUPS.items():
        label = LABELS[mode]
        group = f"exchange36-{mode}-1"
        saved = json.loads(files[f"{group}/summary.json"])[mode]
        assert set(saved) == set(map(str, TOKENS12))
        for tokens in TOKENS12:
            baseline = saved[str(tokens)]
            prefix = f"{group}/{mode}/tokens{tokens}"
            per_target = min(12, tokens)
            forwarders = per_target * (len(devices) - 1)
            bytes_rank = tokens * BYTES_PER_TOKEN * (len(devices) - 1)
            bytes_total = bytes_rank * len(devices)
            assert baseline["passed"] and baseline["clock_aligned"] and baseline["round_end_barrier"]
            assert tuple(baseline["devices"]) == devices
            assert (baseline["warmup"], baseline["measured"], baseline["tick_hz"]) == (WARMUP, MEASURED, TICK_HZ)
            assert (baseline["forwarders_per_rank"], baseline["bytes_per_rank"], baseline["total_bytes_per_round"]) == (
                forwarders, bytes_rank, bytes_total)
            measured, clock_models = zip(*(input_rows(files, prefix, rank, forwarders) for rank in range(len(devices))))
            for rank, (device, model) in enumerate(zip(devices, clock_models)):
                models.append((label, tokens, rank, device, model["state"], TICK_HZ, str(model["anchor"]),
                               model["offset"], model["rate"], str(model["span"]), model["samples"],
                               model["generation"], model["created_ms"]))
            max_ticks, skew_samples = [], []
            rank_samples = defaultdict(list)
            for index, rows in enumerate(zip(*measured), 1):
                original = index + WARMUP - 1
                common_target = rows[0]["clock_target"]
                durations, starts = [], []
                for rank, (device, row, model) in enumerate(zip(devices, rows, clock_models)):
                    assert row["round"] == original and row["clock_target"] == common_target
                    start, end = row["issue_begin"], row["drain_end"]
                    duration = end - start
                    corrected = relative_cycle(model, start, common_target)
                    durations.append(duration)
                    rank_samples[rank].append(duration)
                    starts.append(corrected)
                    rank_rounds.append((label, tokens, index, original, rank, device, forwarders, bytes_rank,
                                        str(start), str(end), duration / 1000, str(common_target),
                                        str(row["clock_deadline"]), float(corrected)))
                    for core, (begin, finish) in enumerate(row["cores"]):
                        target_group, lane = divmod(core, per_target)
                        target = devices[(rank + 1 + target_group) % len(devices)]
                        first = lane * tokens // per_target
                        count = (lane + 1) * tokens // per_target - first
                        core_rounds.append((label, tokens, index, original, rank, device, core, target,
                                            first, count, count * BYTES_PER_TOKEN, str(begin), str(finish),
                                            (finish - begin) / 1000, float(relative_cycle(model, begin, common_target))))
                peak = max(durations)
                skew = float(max(starts) - min(starts))
                max_ticks.append(peak)
                skew_samples.append(skew)
                slowest_cards = "、".join(str(device) for device, ticks in zip(devices, durations) if ticks == peak)
                rounds.append((label, tokens, index, original, forwarders, bytes_total, slowest_cards,
                               peak / 1000, bytes_total / peak, skew, str(common_target)))
            mean, p95, maximum = (value / 1000 for value in latency(max_ticks))
            skew_mean, skew_p95, skew_max = latency(skew_samples)
            effective = bytes_total / (mean * 1000)
            close_enough(baseline["slowest_rank"]["mean_us"], mean)
            close_enough(baseline["slowest_rank"]["p95_us"], p95)
            close_enough(baseline["aggregate_effective_GBps"], effective)
            for key, value in zip(("mean_us", "p95_us", "max_us"), (skew_mean, skew_p95, skew_max)):
                close_enough(baseline["start_skew_us"][key], value / 1000)
            summary.append((label, tokens, forwarders, per_target, MEASURED, bytes_rank, bytes_total,
                            mean, p95, maximum, effective, skew_mean, skew_p95, skew_max))
            for rank, device in enumerate(devices):
                rank_mean, rank_p95, rank_max = (value / 1000 for value in latency(rank_samples[rank]))
                close_enough(baseline["per_rank"][str(device)]["mean_us"], rank_mean)
                close_enough(baseline["per_rank"][str(device)]["p95_us"], rank_p95)
                ranks.append((label, tokens, rank, device, rank_mean, rank_p95, rank_max))
    assert (len(summary), len(ranks), len(rounds), len(rank_rounds), len(core_rounds), len(models)) == (
        18, 72, 900, 3600, 102000, 72)
    return sheets


def letter(index):
    name = ""
    while index:
        index, digit = divmod(index - 1, 26)
        name = chr(65 + digit) + name
    return name


def row_xml(row_number, row, header=False, notes=False):
    cells = []
    for column, value in enumerate(row, 1):
        ref = letter(column) + str(row_number)
        style = ""
        if header:
            style = ' s="1"'
        elif notes:
            style = ' s="3"'
        elif isinstance(value, float) and abs(value) >= 1e-4:
            style = ' s="2"'
        if isinstance(value, (float, int)):
            if isinstance(value, float):
                assert math.isfinite(value)
            cells.append(f'<c r="{ref}"{style}><v>{value}</v></c>')
        else:
            cells.append(f'<c r="{ref}"{style} t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
    height = ' ht="31" customHeight="1"' if notes else ""
    return f'<row r="{row_number}"{height}>{"".join(cells)}</row>'


def write_sheet(bundle, index, headers, widths, rows):
    default_widths = [min(29, max(13, len(header) * 1.4 + 4)) for header in headers]
    cols = "".join(f'<col min="{n}" max="{n}" width="{width}" customWidth="1"/>'
                   for n, width in enumerate(widths or default_widths, 1))
    end = letter(len(headers)) + str(len(rows) + 1)
    start = (f'<worksheet xmlns="{NS}"><dimension ref="A1:{end}"/><sheetViews>'
             '<sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
             f'state="frozen"/></sheetView></sheetViews><cols>{cols}</cols><sheetData>')
    with bundle.open(f"xl/worksheets/sheet{index}.xml", "w") as sheet:
        sheet.write((start + row_xml(1, headers, header=True)).encode())
        for row_number, row in enumerate(rows, 2):
            sheet.write(row_xml(row_number, row, notes=(index == 1)).encode())
        sheet.write(f'</sheetData><autoFilter ref="A1:{end}"/></worksheet>'.encode())


def write_excel(path, sheets):
    entries = []
    overrides = []
    links = []
    for index, (name, _, _, _) in enumerate(sheets, 1):
        entries.append(f'<sheet name="{name}" sheetId="{index}" r:id="rId{index}"/>')
        overrides.append(f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
                         'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        links.append(f'<Relationship Id="rId{index}" Type="{REL}/worksheet" Target="worksheets/sheet{index}.xml"/>')
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=4) as bundle:
        bundle.writestr("[Content_Types].xml",
                        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                        '<Default Extension="xml" ContentType="application/xml"/>'
                        '<Override PartName="/xl/workbook.xml" '
                        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                        '<Override PartName="/xl/styles.xml" '
                        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                        + "".join(overrides) + '</Types>')
        bundle.writestr("_rels/.rels",
                        f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" '
                        f'Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        bundle.writestr("xl/workbook.xml", f'<workbook xmlns="{NS}" xmlns:r="{REL}"><bookViews>'
                        '<workbookView activeTab="1"/></bookViews><sheets>'
                        + "".join(entries) + '</sheets></workbook>')
        bundle.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACKAGE_REL}">'
                        + "".join(links) + f'<Relationship Id="rIdStyles" Type="{REL}/styles" '
                        'Target="styles.xml"/></Relationships>')
        bundle.writestr("xl/styles.xml", f'<styleSheet xmlns="{NS}">'
                        '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.000000"/></numFmts>'
                        '<fonts count="2"><font><sz val="11"/><name val="Microsoft YaHei"/></font>'
                        '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font></fonts>'
                        '<fills count="3"><fill><patternFill patternType="none"/></fill>'
                        '<fill><patternFill patternType="gray125"/></fill><fill>'
                        '<patternFill patternType="solid"><fgColor rgb="FF163451"/><bgColor indexed="64"/>'
                        '</patternFill></fill></fills><borders count="1"><border/></borders>'
                        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                        '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
                        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFill="1" applyFont="1"/>'
                        '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
                        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        for index, (_, headers, widths, rows) in enumerate(sheets, 1):
            write_sheet(bundle, index, headers, widths, rows)
    with ZipFile(path) as bundle:
        assert bundle.testzip() is None
        for index, (_, _, _, rows) in enumerate(sheets, 1):
            with bundle.open(f"xl/worksheets/sheet{index}.xml") as worksheet:
                count = 0
                for _, element in ElementTree.iterparse(worksheet, events=("end",)):
                    if element.tag == f"{{{NS}}}row":
                        count += 1
                    element.clear()
                assert count == len(rows) + 1


def main(args):
    output = Path(args["destination"])
    assert output.is_absolute() and output.is_dir()
    tables = make_tables(collect_records())
    workbook = output / "EP16-36AIV-cad038c-50正式轮-实验记录.xlsx"
    pending = workbook.with_suffix(".xlsx.tmp")
    write_excel(pending, tables)
    pending.replace(workbook)
    print(json.dumps(dict(workbook=str(workbook), bytes=workbook.stat().st_size, revision=REVISION,
                          counts={name: len(rows) for name, _, _, rows in tables}, rounds=[10, 59],
                          verified=True), ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_bytes()))

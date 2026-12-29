#!/usr/bin/env python3
"""Pure-stdlib OOXML (.xlsx) generator for Ascend 950DT MegaMoE BIU Performance Model."""
import os
import re
import zipfile
from xml.sax.saxutils import escape

# Style indices (cellXfs):
# 0: Default text (left, thin border)
# 1: Title banner (bold 14pt, white on dark navy)
# 2: Subtitle / note (italic 9.5pt, dark gray on light gray)
# 3: Section header (bold 10.5pt, dark navy on soft blue-gray)
# 4: Table header (bold 10pt, white on medium blue, centered, wrapped)
# 5: Input text (blue font, light blue fill, centered, thin border)
# 6: Input number 1-dec (blue font, light blue fill, right, 0.0)
# 7: Input integer (blue font, light blue fill, centered, 0)
# 8: Input percent 1-dec (blue font, light blue fill, right, 0.0%)
# 9: Formula number 1-dec (black font, gray-white fill, right, 0.0)
# 10: Formula number 2-dec (black font, gray-white fill, right, 0.00)
# 11: Formula integer (black font, gray-white fill, right, 0)
# 12: Formula percent 1-dec (black font, gray-white fill, right, 0.0%)
# 13: KPI Highlight Result (bold 12pt, dark green on pale green, right, 0.0)
# 14: KPI Highlight Label (bold 11pt, dark green on pale green, left)
# 15: Label bold (bold 10pt, left, light gray fill)
# 16: Label normal (10pt, left, thin border)
# 17: Center text (10pt, centered, thin border)
# 18: Formula bold 1-dec (bold 10pt, right, soft yellow fill, 0.0)
# 19: Formula bold 2-dec (bold 10pt, right, soft yellow fill, 0.00)
# 20: Input number 2-dec (blue font, light blue fill, right, 0.00)

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="5">
    <numFmt numFmtId="164" formatCode="0.0"/>
    <numFmt numFmtId="165" formatCode="0.00"/>
    <numFmt numFmtId="166" formatCode="0.0%"/>
    <numFmt numFmtId="167" formatCode="0"/>
    <numFmt numFmtId="168" formatCode="#,##0.0"/>
  </numFmts>
  <fonts count="8">
    <font><sz val="10"/><color rgb="FF1F2937"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="14"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>
    <font><i/><sz val="9"/><color rgb="FF4B5563"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="10"/><color rgb="FF1E3A5F"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>
    <font><sz val="10"/><color rgb="FF0047AB"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="12"/><color rgb="FF065F46"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="10"/><color rgb="FF111827"/><name val="Microsoft YaHei"/></font>
  </fonts>
  <fills count="9">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1E3A5F"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF3F4F6"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFDCE6F2"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF2F5597"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFEBF5FF"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFD1FAE5"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFEF3C7"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFD1D5DB"/></left>
      <right style="thin"><color rgb="FFD1D5DB"/></right>
      <top style="thin"><color rgb="FFD1D5DB"/></top>
      <bottom style="thin"><color rgb="FFD1D5DB"/></bottom>
      <diagonal/>
    </border>
  </borders>
  <cellStyleXfs count="1">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>
  </cellStyleXfs>
  <cellXfs count="21">
    <xf numFmtId="0"   fontId="0" fillId="0" borderId="1" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="0"   fontId="1" fillId="2" borderId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0"   fontId="2" fillId="3" borderId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="3" fillId="4" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="4" fillId="5" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="5" fillId="6" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="164" fontId="5" fillId="6" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="167" fontId="5" fillId="6" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="166" fontId="5" fillId="6" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="0" fillId="3" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="0" fillId="3" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="167" fontId="0" fillId="3" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="166" fontId="0" fillId="3" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="6" fillId="7" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="6" fillId="7" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="7" fillId="3" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="0" fillId="0" borderId="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="0" fillId="0" borderId="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="164" fontId="7" fillId="8" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="7" fillId="8" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="5" fillId="6" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
  </cellXfs>
</styleSheet>
"""


def col_letter(idx: int) -> str:
    s = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


class Sheet:
    def __init__(self, name: str):
        self.name = name
        self.cells = {}   # (r, c) -> (kind, val, style, cached)
        self.merges = []  # ["A1:K1", ...]
        self.col_widths = {}  # c -> width
        self.row_heights = {} # r -> height
        self.validations = [] # (sqref, formula1)
        self.freeze_row = 0

    def set_str(self, r: int, c: int, val: str, style: int = 0):
        self.cells[(r, c)] = ("s", str(val), style, None)

    def set_num(self, r: int, c: int, val: float, style: int = 9):
        self.cells[(r, c)] = ("n", val, style, None)

    def set_formula(self, r: int, c: int, formula: str, style: int = 9, cached=None):
        f = formula[1:] if formula.startswith("=") else formula
        self.cells[(r, c)] = ("f", f, style, cached)

    def merge(self, rng: str):
        self.merges.append(rng)

    def add_dropdown(self, sqref: str, options: list[str]):
        # Excel inline list validation: "opt1,opt2,opt3"
        self.validations.append((sqref, '"' + ",".join(options) + '"'))

    def to_xml(self) -> str:
        lines = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        ]
        if self.freeze_row > 0:
            lines.append(
                f'  <sheetViews><sheetView workbookViewId="0">'
                f'<pane ySplit="{self.freeze_row}" topLeftCell="A{self.freeze_row + 1}" activePane="bottomLeft" state="frozen"/>'
                f'</sheetView></sheetViews>'
            )
        else:
            lines.append('  <sheetViews><sheetView workbookViewId="0"/></sheetViews>')
        lines.append('  <sheetFormatPr defaultRowHeight="20"/>')
        if self.col_widths:
            lines.append("  <cols>")
            for c in sorted(self.col_widths):
                w = self.col_widths[c]
                lines.append(f'    <col min="{c}" max="{c}" width="{w}" customWidth="1"/>')
            lines.append("  </cols>")
        lines.append("  <sheetData>")
        rows = sorted({r for r, _ in self.cells})
        for r in rows:
            ht = f' ht="{self.row_heights[r]}" customHeight="1"' if r in self.row_heights else ""
            lines.append(f'    <row r="{r}"{ht}>')
            cols = sorted(c for rr, c in self.cells if rr == r)
            for c in cols:
                kind, val, style, cached = self.cells[(r, c)]
                ref = f"{col_letter(c)}{r}"
                if kind == "s":
                    lines.append(f'      <c r="{ref}" s="{style}" t="inlineStr"><is><t>{escape(val)}</t></is></c>')
                elif kind == "n":
                    lines.append(f'      <c r="{ref}" s="{style}"><v>{val}</v></c>')
                elif kind == "f":
                    if cached is None:
                        lines.append(f'      <c r="{ref}" s="{style}"><f>{escape(val)}</f></c>')
                    elif isinstance(cached, str):
                        lines.append(f'      <c r="{ref}" s="{style}" t="str"><f>{escape(val)}</f><v>{escape(cached)}</v></c>')
                    else:
                        lines.append(f'      <c r="{ref}" s="{style}"><f>{escape(val)}</f><v>{cached}</v></c>')
            lines.append("    </row>")
        lines.append("  </sheetData>")
        if self.merges:
            lines.append(f'  <mergeCells count="{len(self.merges)}">')
            for m in self.merges:
                lines.append(f'    <mergeCell ref="{m}"/>')
            lines.append("  </mergeCells>")
        if self.validations:
            lines.append(f'  <dataValidations count="{len(self.validations)}">')
            for sqref, f1 in self.validations:
                lines.append(
                    f'    <dataValidation type="list" allowBlank="0" showInputMessage="1" showErrorMessage="1" sqref="{sqref}">'
                    f'<formula1>{escape(f1)}</formula1></dataValidation>'
                )
            lines.append("  </dataValidations>")
        lines.append("</worksheet>")
        return "\n".join(lines)


def build_sheet1() -> Sheet:
    sh = Sheet("性能估算器")
    widths = {1: 12, 2: 14, 3: 14, 4: 14, 5: 18, 6: 18, 7: 18, 8: 18, 9: 14, 10: 16, 11: 18}
    sh.col_widths = widths
    sh.row_heights = {1: 30, 2: 28, 4: 22, 13: 22, 20: 32, 22: 24}

    sh.set_str(1, 1, "Ascend 950DT 32-MixCore 算子耗时估算模型（BIU 读口 + HBM 实测标定版）", 1)
    sh.merge("A1:K1")
    sh.set_str(2, 1, "使用说明：浅蓝底蓝字单元格为可填输入项，灰底/黄底/绿底为自动计算公式。在下方 32 个 Mix Core 明细表中填写各核 AIV 数量、读取方式(无/HBM/L2)和读速率，右侧仪表盘自动给出最终系统耗时。", 2)
    sh.merge("A2:K2")

    # Left top: Operator & System Params (A4:D11)
    sh.set_str(4, 1, "一、算子与系统输入参数（浅蓝格可修改）", 3)
    sh.merge("A4:D4")
    params_a = [
        (5,  "理想 32 核纯算耗时 T_ideal (us)",        590.0,  6, "无 AIV 干扰满速计算耗时"),
        (6,  "单 AIC 满载读需求 R_AIC_peak (GB/s)",    145.3,  6, "865 TFLOPS 喂数读带宽"),
        (7,  "单轮总计算量 Total_FLOPs (GFLOPs)",      507.34, 20, "56 blocks=1064 tiles"),
        (8,  "单轮总 Tile 数",                         1064,   7, "用于估算每核领片数"),
        (9,  "AIC 自身 L2 读未命中率 L2_miss_rate",    0.0,    8, "Hot-L2 填 0%，5池填 5~15%"),
        (10, "AIV 写背压系数 write_penalty",           0.0,    8, "无大流量写 0%，满速写 3~5%"),
        (11, "调度/等待空泡 T_bubble (us)",            0.0,    6, "微基准 0，真实 5 池约 50"),
        (12, "Pool G 后通信/Reduce 尾巴 T_tail (us)",  0.0,    6, "纯 G 填 0，EP32≈70 / 跨Pod EP64≈36"),
    ]
    for r, lbl, val, st, note in params_a:
        sh.set_str(r, 1, lbl, 16)
        sh.merge(f"A{r}:B{r}")
        sh.set_num(r, 3, val, st)
        sh.set_str(r, 4, note, 16)

    # Row 13-19 left: Hardware calibrated constants (A13:D19)
    sh.set_str(13, 1, "二、950DT 实测硬件标定常数（可微调）", 3)
    sh.merge("A13:D13")
    consts = [
        (14, "单 Mix Core BIU 读口上限 (GB/s)",        164.8,  6, "32 核并发不衰减，全片 5.26 TB/s"),
        (15, "全片 HBM 纯读上限 (GB/s)",               4151.4, 6, "32 核双 AIV 绕过 L2 实测"),
        (16, "全片 HBM 读写混合上限 (GB/s)",           3550.0, 6, "1:1 3666 / 1:2 3463 GB/s"),
        (17, "满载抢口上限 1 AIV (C=HBM / D=L2)",    80.0,   6, ""),
        (18, "满载抢口上限 2 AIV (C=HBM / D=L2)",    125.5,  6, ""),
        (19, "调度模式选择（动态抢片 / 静态均分）",    None,   5, "MegaMoE Pool G 为动态抢片"),
    ]
    for r, lbl, val, st, note in consts:
        sh.set_str(r, 1, lbl, 16)
        sh.merge(f"A{r}:B{r}")
        if val is not None:
            sh.set_num(r, 3, val, st)
        else:
            sh.set_str(r, 3, "动态抢片", 5)
        sh.set_str(r, 4, note, 16)
    # Put L2 arbitration caps in D17, D18 explicitly as blue input numbers!
    sh.set_num(17, 4, 106.5, 6)
    sh.set_num(18, 4, 134.8, 6)
    sh.add_dropdown("C19", ["动态抢片", "静态均分"])

    # Right top: Result Dashboard (F4:K19)
    sh.set_str(4, 6, "三、自动计算结果仪表盘（公式区，勿手动改写）", 3)
    sh.merge("F4:K4")

    # Precompute cached values for default scenario (16xAIV0 HBM @ 80 GB/s on cores 0..7, 16..23)
    # 16 clean (1.0), 16 paired (84.8/145.3 = 0.58362), N_eff = 25.3379
    n_eff_c = 16.0 + 16.0 * (84.8 / 145.3)
    min_s_c = 84.8 / 145.3
    tg_dyn_c = 590.0 * (32.0 / n_eff_c)
    tg_stat_c = 590.0 / min_s_c
    tflops_c = 507.34 / tg_dyn_c * 1000.0

    dash = [
        (5,  "全片 HBM 读需求合计 (GB/s)",           '=SUMIFS(E24:E55,D24:D55,"HBM",C24:C55,">0")+32*C6*C9', 9, 1280.0, "走 HBM 的 AIV 读 + AIC L2 Miss"),
        (6,  "全片 HBM 写需求合计 (GB/s)",           '=SUM(F24:F55)', 9, 0.0, "32 核 AIV 写 HBM 总量"),
        (7,  "当前适用 HBM 带宽天花板 (GB/s)",       '=IF(H6>0,C16,C15)', 9, 4151.4, "有写流量取混合上限，纯读取纯读上限"),
        (8,  "HBM 带宽缩放系数 k_hbm（<1=撞顶）",    '=IF(H5+H6<=H7,1,H7/(H5+H6))', 10, 1.0, '=IF(H8<1,"注意：HBM 已撞顶！","HBM 充裕，未撞顶")'),
        (9,  "全片 L2 读总流量估算 (GB/s)",          '=SUM(H24:H55)*(1-C9)+SUMIF(D24:D55,"L2",G24:G55)', 9, 3681.6, "全片 L2 读上限 5265 GB/s"),
        (10, "受扰 Mix Core 数 / 干净 AIC 核数",     '=COUNTIF(I24:I55,"<0.999")', 11, 16, '=32-H10&" 个干净 AIC 满速抢片"'),
        (11, "★ 全片等效满速 AIC 核数 N_eff（动态）",'=SUM(I24:I55)', 19, round(n_eff_c, 2), "满分 32.00 核"),
        (12, "最慢单核速度系数 min(s_i)（静态）",    '=MIN(I24:I55)', 10, round(min_s_c, 2), "静态分配木桶短板"),
        (13, "动态抢片 Pool G 耗时 (us)",            '=C5*(32/H11)*(1+C10)+C11', 18, round(tg_dyn_c, 1), "MegaMoE 实际采用的模式"),
        (14, "静态均分 Pool G 耗时 (us)",            '=C5/H12*(1+C10)+C11', 9, round(tg_stat_c, 1), "对比参考（木桶效应）"),
        (15, "当前所选模式 Pool G 耗时 T_G (us)",    '=IF(C19="动态抢片",H13,H14)', 18, round(tg_dyn_c, 1), "随左侧 C19 切换"),
        (16, "当前所选模式 Pool G 等效算力 (TFLOPS)",'=C7/H15*1000', 18, round(tflops_c, 1), "950DT FP8 峰值 865 TFLOPS"),
        (17, "★★ 最终系统端到端完成耗时 T_system (us)", '=H15+C12', 13, round(tg_dyn_c, 1), "T_G + Pool G 后通信/Reduce 尾巴"),
        (18, "对比：动态模式 T_system (us)",         '=H13+C12', 9, round(tg_dyn_c, 1), "动态抢片整系统耗时"),
        (19, "对比：静态模式 T_system (us)",         '=H14+C12', 9, round(tg_stat_c, 1), "静态均分整系统耗时"),
    ]
    for r, lbl, fml, st, cv, note in dash:
        sh.set_str(r, 6, lbl, 14 if r == 17 else 15)
        sh.merge(f"F{r}:G{r}")
        sh.set_formula(r, 8, fml, st, cv)
        if isinstance(note, str) and note.startswith("="):
            sh.set_formula(r, 9, note, 16)
        else:
            sh.set_str(r, 9, note, 16)
        sh.merge(f"I{r}:K{r}")

    # Bottom table: 32 Mix Cores (Row 22 title, Row 23 headers, Row 24-55 cores 0..31, Row 56 summary)
    sh.set_str(22, 1, "四、32 个 Mix Core 逐核 AIV 负载配置表（默认预填：16×AIV0 满速读 HBM，可直接修改 C~F 列浅蓝区域）", 3)
    sh.merge("A22:K22")

    headers = [
        "Mix Core ID",
        "物理半区",
        "活跃 AIV 数\n(0 / 1 / 2)",
        "AIV 读取方式\n(无 / HBM / L2)",
        "AIV 目标读速率\n(GB/s)",
        "AIV 写 HBM 速率\n(GB/s)",
        "AIV 实际占读口\nR_AIV_eff (GB/s)",
        "同核 AIC 剩余读\nR_AIC_eff (GB/s)",
        "单核速度系数\ns_i (0~1)",
        "动态预计领片\n(tiles)",
        "静态预计耗时\n(us)",
    ]
    sh.row_heights[23] = 32
    for idx, h in enumerate(headers, start=1):
        sh.set_str(23, idx, h, 4)

    for core in range(32):
        r = 24 + core
        die = "Die 0 (上)" if core < 16 else "Die 1 (下)"
        is_paired = (core < 8) or (16 <= core < 24)
        aiv_cnt = 1 if is_paired else 0
        rmode = "HBM" if is_paired else "无"
        r_req = 80.0 if is_paired else 0.0
        w_req = 0.0

        sh.set_num(r, 1, core, 17)
        sh.set_str(r, 2, die, 17)
        sh.set_num(r, 3, aiv_cnt, 7)
        sh.set_str(r, 4, rmode, 5)
        sh.set_num(r, 5, r_req, 6)
        sh.set_num(r, 6, w_req, 6)

        # G: R_AIV_eff = 0 if C=0 or D="无"; else MIN(E * IF(D="HBM", $H$8, 1), cap_from_constants)
        f_g = (
            f'=IF(OR(C{r}=0,D{r}="无"),0,'
            f'MIN(E{r}*IF(D{r}="HBM",$H$8,1),'
            f'IF(D{r}="HBM",IF(C{r}=1,$C$17,$C$18),IF(C{r}=1,$D$17,$D$18))))'
        )
        g_val = 80.0 if is_paired else 0.0
        sh.set_formula(r, 7, f_g, 9, g_val)

        # H: R_AIC_eff = MAX(0, MIN($C$6, $C$14 - G))
        f_h = f'=MAX(0,MIN($C$6,$C$14-G{r}))'
        h_val = 84.8 if is_paired else 145.3
        sh.set_formula(r, 8, f_h, 9, h_val)

        # I: s_i = H / $C$6
        f_i = f'=H{r}/$C$6'
        i_val = round(h_val / 145.3, 4)
        sh.set_formula(r, 9, f_i, 10, i_val)

        # J: dynamic tiles = $C$8 * I / $H$11
        f_j = f'=$C$8*I{r}/$H$11'
        j_val = round(1064.0 * i_val / n_eff_c, 1)
        sh.set_formula(r, 10, f_j, 9, j_val)

        # K: static time = IF(I>0, $C$5/I, 99999)
        f_k = f'=IF(I{r}>0,$C$5/I{r},99999)'
        k_val = round(590.0 / i_val, 1)
        sh.set_formula(r, 11, f_k, 9, k_val)

    # Row 56: Summary row
    sh.set_str(56, 1, "合计/均值", 15)
    sh.merge("A56:B56")
    sh.set_formula(56, 3, "=SUM(C24:C55)", 11, 16)
    sh.set_str(56, 4, "32 核汇总", 17)
    sh.set_formula(56, 5, "=SUM(E24:E55)", 18, 1280.0)
    sh.set_formula(56, 6, "=SUM(F24:F55)", 18, 0.0)
    sh.set_formula(56, 7, "=SUM(G24:G55)", 18, 1280.0)
    sh.set_formula(56, 8, "=SUM(H24:H55)", 18, round(16 * 84.8 + 16 * 145.3, 1))
    sh.set_formula(56, 9, "=SUM(I24:I55)", 19, round(n_eff_c, 2))
    sh.set_formula(56, 10, "=SUM(J24:J55)", 18, 1064.0)
    sh.set_formula(56, 11, "=MAX(K24:K55)", 18, round(tg_stat_c, 1))

    sh.add_dropdown("C24:C55", ["0", "1", "2"])
    sh.add_dropdown("D24:D55", ["无", "HBM", "L2"])
    return sh


def build_sheet2() -> Sheet:
    sh = Sheet("多阶段分段估算")
    sh.col_widths = {1: 22, 2: 14, 3: 13, 4: 13, 5: 13, 6: 13, 7: 13, 8: 12, 9: 14, 10: 16, 11: 16}
    sh.row_heights = {1: 30, 2: 28, 4: 22, 5: 34, 14: 22}

    sh.set_str(1, 1, "真实多阶段算子（如 MegaMoE 5 池）按时间分段耗时估算", 1)
    sh.merge("A1:K1")
    sh.set_str(2, 1, "说明：真实 5 池中 Pool D/W/S/C 分时段启停。填写前几个阶段持续时长与各类型受扰核数，表格按工作量守恒（总需 32 × T_ideal 核·us）自动算出收尾阶段所需时长及整轮耗时。", 2)
    sh.merge("A2:K2")

    sh.set_str(4, 1, "分段输入与工作量累加（浅蓝格可填；每行 5 类核数之和须为 32）", 3)
    sh.merge("A4:K4")

    hdrs = [
        "阶段名称",
        "持续时长\ndt (us)",
        "干净核数\n(s=1.00)",
        "1 AIV 读HBM\n核数",
        "1 AIV 读L2\n核数",
        "2 AIV 读HBM\n核数",
        "2 AIV 读L2\n核数",
        "核数校验\n(须=32)",
        "本段等效核数\nN_eff(k)",
        "本段完成工作量\n(核·us)",
        "累计完成进度\n(%)",
    ]
    for i, h in enumerate(hdrs, start=1):
        sh.set_str(5, i, h, 4)

    # Pre-fill illustrative 4-phase MegaMoE EP32 timeline (total work = 32 * 590 = 18880 core-us)
    # Phase 1: 0~160 us (D+W active): 16 clean, 16x 1-AIV HBM -> N_eff = 25.34 -> 4054 core-us
    # Phase 2: 160~450 us (W+S active): 8 clean, 8x 1-AIV HBM, 8x 1-AIV L2, 8x 2-AIV HBM -> N_eff = 18.04
    # Phase 3: 450~620 us (S+C active): 16 clean, 16x 1-AIV L2 (partial ~50% duty -> model as 8 full L2 + 24 clean)
    # Phase 4 (auto remaining): 32 clean (or 24 clean + 8 L2)
    phases = [
        (6, "阶段 1：开场 D+W 齐发", 160.0, 16, 16, 0, 0, 0),
        (7, "阶段 2：中段 W+S 并发", 220.0, 12, 12, 8, 0, 0),
        (8, "阶段 3：后段 S+C 并发", 180.0, 20,  0, 12, 0, 0),
        (9, "阶段 4：预留自定义段",   0.0, 32,  0,  0, 0, 0),
    ]
    # s constants reference Sheet1:
    # s_1hbm = ('性能估算器'!$C$14-'性能估算器'!$C$17)/'性能估算器'!$C$6
    # s_1l2  = ('性能估算器'!$C$14-'性能估算器'!$D$17)/'性能估算器'!$C$6
    # s_2hbm = ('性能估算器'!$C$14-'性能估算器'!$C$18)/'性能估算器'!$C$6
    # s_2l2  = ('性能估算器'!$C$14-'性能估算器'!$D$18)/'性能估算器'!$C$6
    s1h = (164.8 - 80.0) / 145.3
    s1l = (164.8 - 106.5) / 145.3
    s2h = (164.8 - 125.5) / 145.3
    s2l = (164.8 - 134.8) / 145.3
    tot_work = 32.0 * 590.0

    cum = 0.0
    for r, name, dt, c0, c1h, c1l, c2h, c2l in phases:
        sh.set_str(r, 1, name, 5)
        sh.set_num(r, 2, dt, 6)
        sh.set_num(r, 3, c0, 7)
        sh.set_num(r, 4, c1h, 7)
        sh.set_num(r, 5, c1l, 7)
        sh.set_num(r, 6, c2h, 7)
        sh.set_num(r, 7, c2l, 7)
        sh.set_formula(r, 8, f"=SUM(C{r}:G{r})", 11, c0 + c1h + c1l + c2h + c2l)
        f_neff = (
            f"=C{r}*1"
            f"+D{r}*('性能估算器'!$C$14-'性能估算器'!$C$17)/'性能估算器'!$C$6"
            f"+E{r}*('性能估算器'!$C$14-'性能估算器'!$D$17)/'性能估算器'!$C$6"
            f"+F{r}*('性能估算器'!$C$14-'性能估算器'!$C$18)/'性能估算器'!$C$6"
            f"+G{r}*('性能估算器'!$C$14-'性能估算器'!$D$18)/'性能估算器'!$C$6"
        )
        neff = c0 + c1h * s1h + c1l * s1l + c2h * s2h + c2l * s2l
        work = neff * dt
        cum += work
        sh.set_formula(r, 9, f_neff, 10, round(neff, 2))
        sh.set_formula(r, 10, f"=B{r}*I{r}", 9, round(work, 1))
        sh.set_formula(r, 11, f"=SUM($J$6:J{r})/(32*'性能估算器'!$C$5)", 12, round(cum / tot_work, 4))

    # Row 10: Auto final phase (fills remaining work automatically!)
    r = 10
    sh.set_str(r, 1, "收尾段（自动补齐剩余量）", 15)
    sh.set_num(r, 3, 28, 7)
    sh.set_num(r, 4, 0, 7)
    sh.set_num(r, 5, 4, 7)
    sh.set_num(r, 6, 0, 7)
    sh.set_num(r, 7, 0, 7)
    sh.set_formula(r, 8, "=SUM(C10:G10)", 11, 32)
    f_neff10 = (
        "=C10*1"
        "+D10*('性能估算器'!$C$14-'性能估算器'!$C$17)/'性能估算器'!$C$6"
        "+E10*('性能估算器'!$C$14-'性能估算器'!$D$17)/'性能估算器'!$C$6"
        "+F10*('性能估算器'!$C$14-'性能估算器'!$C$18)/'性能估算器'!$C$6"
        "+G10*('性能估算器'!$C$14-'性能估算器'!$D$18)/'性能估算器'!$C$6"
    )
    neff10 = 28 + 4 * s1l
    rem_work = max(0.0, tot_work - cum)
    dt10 = rem_work / neff10
    sh.set_formula(r, 9, f_neff10, 10, round(neff10, 2))
    sh.set_formula(r, 2, "=MAX(0,(32*'性能估算器'!$C$5-SUM(J6:J9))/I10)", 18, round(dt10, 1))
    sh.set_formula(r, 10, "=B10*I10", 9, round(rem_work, 1))
    sh.set_formula(r, 11, "=SUM($J$6:J10)/(32*'性能估算器'!$C$5)", 12, 1.0)

    # Summary block (Rows 13-19)
    sh.set_str(13, 1, "多阶段汇总输出", 3)
    sh.merge("A13:E13")
    tot_busy = 160.0 + 220.0 + 180.0 + dt10
    avg_neff = tot_work / tot_busy
    summary_rows = [
        (14, "整轮理想总工作量 (核·us)",         "=32*'性能估算器'!$C$5", 9, round(tot_work, 1)),
        (15, "全流程时间加权平均等效核数 N_eff_avg","=C14/C16", 19, round(avg_neff, 2)),
        (16, "多阶段纯计算耗时 T_G_busy (us)",    "=SUM(B6:B10)", 18, round(tot_busy, 1)),
        (17, "计入写背压与空泡 Pool G 耗时 (us)", "=C16*(1+'性能估算器'!$C$10)+'性能估算器'!$C$11", 18, round(tot_busy, 1)),
        (18, "★★ 多阶段系统端到端耗时 T_system (us)", "=C17+'性能估算器'!$C$12", 13, round(tot_busy, 1)),
    ]
    for rr, lbl, fml, st, cv in summary_rows:
        sh.set_str(rr, 1, lbl, 14 if rr == 18 else 15)
        sh.merge(f"A{rr}:B{rr}")
        sh.set_formula(rr, 3, fml, st, cv)
        sh.merge(f"C{rr}:E{rr}")
    return sh


def build_sheet3() -> Sheet:
    sh = Sheet("硬件标定常数与验证")
    sh.col_widths = {1: 30, 2: 14, 3: 16, 4: 16, 5: 16, 6: 36}
    sh.row_heights = {1: 30, 3: 22, 4: 26, 15: 22, 16: 26}

    sh.set_str(1, 1, "Ascend 950DT（1650 MHz）实测硬件带宽常数与公式校验记录", 1)
    sh.merge("A1:F1")

    sh.set_str(3, 1, "一、实测硬件带宽上限（蓝区 a5-31231 NPU 1）", 3)
    sh.merge("A3:F3")
    for c, h in enumerate(["测试项目", "标称值", "1 核实测 (GB/s)", "32 核实测 (GB/s)", "32 核单 BIU (GB/s)", "结论"], 1):
        sh.set_str(4, c, h, 4)

    hw_rows = [
        ("L2 纯读（2 AIV/core）",       "5000 GB/s", 164.8, 5264.8, 164.5, "1->32 核 99.8% 线性扩展，全核并发不衰减"),
        ("L2 纯写（2 AIV/core）",       "5000 GB/s", 189.7, 5298.0, 165.6, "1~8 核 189.6 GB/s，16~32 核稳在 165.6 GB/s"),
        ("L2 1:1 读写并发（2 AIV/core）","—",        329.2, 9690.9, 302.8, "读 4.85 + 写 4.85 TB/s，读写通道物理独立"),
        ("HBM 纯读（绕过 L2，2 AIV）",  "4000 GB/s", 164.5, 4151.4, 129.7, "PMU 验证 L2 hit=0%, victim=0%"),
        ("HBM 纯读（绕过 L2，1 AIV）",  "4000 GB/s", 120.5, 3146.8,  98.3, "单 AIV 读 HBM 受延迟限制打不满 BIU"),
        ("HBM 纯写（绕过 L2，2 AIV）",  "4000 GB/s", 189.6, 3927.2, 122.7, "24 核达 3760 GB/s，32 核饱和在 3927 GB/s"),
        ("HBM 1:1 读写混合（2 AIV）",   "4000 GB/s", 329.0, 3654.9, 114.2, "24 核即达 3666 GB/s 平台（半双工共享）"),
        ("HBM 1:2 读写混合（Pool W）",  "4000 GB/s", 286.6, 3462.6, 108.2, "16~24 核触顶 3463 GB/s（R=1154 + W=2309）"),
    ]
    for idx, (name, nom, v1, v32, vbiu, note) in enumerate(hw_rows, start=5):
        sh.set_str(idx, 1, name, 16)
        sh.set_str(idx, 2, nom, 17)
        sh.set_num(idx, 3, v1, 9)
        sh.set_num(idx, 4, v32, 9)
        sh.set_num(idx, 5, vbiu, 9)
        sh.set_str(idx, 6, note, 16)

    sh.set_str(15, 1, "二、动态抢片模型预测 vs 真实硅片实测校验（1 专家 + 2 槽，T_ideal = 590 us）", 3)
    sh.merge("A15:F15")
    for c, h in enumerate(["实验场景（均并发 16 AIV 持续读）", "等效核数 N_eff", "模型预测 (us)", "硬件实测 (us)", "相对误差", "关键观察"], 1):
        sh.set_str(16, c, h, 4)

    val_rows = [
        ("4.3a 16×AIV0 读 HBM（铺开 16 核）",  25.44, 742.1, 755.6, "16 干净核各抢 40.9 片，16 慢核各算 25.6 片"),
        ("4.3b 8×(AIV0+1) 读 HBM（打包 8 核）",26.16, 721.7, 723.8, "打包比铺开快 -31.8 us（24 干净核各抢 40 片）"),
        ("4.4a 16×AIV0 读 L2（铺开 16 核）",   22.40, 842.9, 833.4, "AIV 读 L2 抢口更狠，仅剩 22.4 等效核"),
        ("4.4b 8×(AIV0+1) 读 L2（打包 8 核）", 25.68, 735.2, 754.4, "打包比铺开快 -79.0 us"),
    ]
    for idx, (name, neff, pred, real, note) in enumerate(val_rows, start=17):
        sh.set_str(idx, 1, name, 16)
        sh.set_num(idx, 2, neff, 10)
        sh.set_num(idx, 3, pred, 9)
        sh.set_num(idx, 4, real, 9)
        sh.set_formula(idx, 5, f"=ABS(C{idx}-D{idx})/D{idx}", 12, round(abs(pred - real) / real, 4))
        sh.set_str(idx, 6, note, 16)

    return sh


def write_xlsx(path: str, sheets: list[Sheet]):
    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '  <Default Extension="xml" ContentType="application/xml"/>',
        '  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for i in range(1, len(sheets) + 1):
        content_types.append(
            f'  <Override PartName="/xl/worksheets/sheet{i}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    content_types.append("</Types>")

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

    wb_lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
        '  <sheets>',
    ]
    wb_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for i, s in enumerate(sheets, start=1):
        wb_lines.append(f'    <sheet name="{escape(s.name)}" sheetId="{i}" r:id="rId{i}"/>')
        wb_rels.append(
            f'  <Relationship Id="rId{i}" '
            f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{i}.xml"/>'
        )
    wb_lines.extend(['  </sheets>', '  <calcPr calcId="191029" fullCalcOnLoad="1"/>', '</workbook>'])
    wb_rels.append(
        f'  <Relationship Id="rId{len(sheets) + 1}" '
        f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    wb_rels.append("</Relationships>")

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "\n".join(content_types))
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", "\n".join(wb_lines))
        zf.writestr("xl/_rels/workbook.xml.rels", "\n".join(wb_rels))
        zf.writestr("xl/styles.xml", STYLES_XML)
        for i, s in enumerate(sheets, start=1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", s.to_xml())


if __name__ == "__main__":
    out_path = r"D:\ChenBohao\10-MegaMoe\01-Result\Ascend950DT_MegaMoE_BIU_Perf_Model.xlsx"
    write_xlsx(out_path, [build_sheet1(), build_sheet2(), build_sheet3()])
    print("GENERATED:", out_path, os.path.getsize(out_path), "bytes")

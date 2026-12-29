#!/usr/bin/env python3
"""Pure-stdlib OOXML (.xlsx) generator for Ascend 950DT MegaMoE BIU Performance Model
(v5: 64-AIV bidirectional CFGv1 paste-to-auto-fill + live export + auto write_penalty + clamp/red)."""
import os
import sys
import zipfile
from xml.sax.saxutils import escape

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="5">
    <numFmt numFmtId="164" formatCode="0.0"/>
    <numFmt numFmtId="165" formatCode="0.00"/>
    <numFmt numFmtId="166" formatCode="0.0%"/>
    <numFmt numFmtId="167" formatCode="0"/>
    <numFmt numFmtId="168" formatCode="#,##0.0"/>
  </numFmts>
  <fonts count="10">
    <font><sz val="10"/><color rgb="FF1F2937"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="14"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>
    <font><i/><sz val="9"/><color rgb="FF4B5563"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="10"/><color rgb="FF1E3A5F"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>
    <font><sz val="10"/><color rgb="FF0047AB"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="12"/><color rgb="FF065F46"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="10"/><color rgb="FF111827"/><name val="Microsoft YaHei"/></font>
    <font><sz val="9"/><color rgb="FF1E3A5F"/><name val="Consolas"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>
  </fonts>
  <fills count="13">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1E3A5F"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF3F4F6"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFDCE6F2"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF2F5597"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFEBF5FF"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFD1FAE5"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFEF3C7"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF0F766E"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF0FDFA"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF4338CA"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFEEF2FF"/></patternFill></fill>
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
  <cellXfs count="26">
    <xf numFmtId="0"   fontId="0" fillId="0"  borderId="1" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="0"   fontId="1" fillId="2"  borderId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0"   fontId="2" fillId="3"  borderId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="3" fillId="4"  borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="4" fillId="5"  borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="5" fillId="6"  borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="164" fontId="5" fillId="6"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="167" fontId="5" fillId="6"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="166" fontId="5" fillId="6"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="0" fillId="3"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="0" fillId="3"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="167" fontId="0" fillId="3"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="166" fontId="0" fillId="3"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="6" fillId="7"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="6" fillId="7"  borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="7" fillId="3"  borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="0" fillId="0"  borderId="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="0" fillId="0"  borderId="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="164" fontId="7" fillId="8"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="7" fillId="8"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="5" fillId="6"  borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="0" fillId="3"  borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="0"   fontId="9" fillId="9"  borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="8" fillId="10" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="9" fillId="11" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0"   fontId="8" fillId="12" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
  </cellXfs>
  <dxfs count="2">
    <dxf>
      <font><b/><color rgb="FFB91C1C"/></font>
      <fill><patternFill patternType="solid"><bgColor rgb="FFFEE2E2"/></patternFill></fill>
    </dxf>
    <dxf>
      <font><b/><color rgb="FF92400E"/></font>
      <fill><patternFill patternType="solid"><bgColor rgb="FFFEF3C7"/></patternFill></fill>
    </dxf>
  </dxfs>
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
        self.cells = {}
        self.merges = []
        self.col_widths = {}
        self.hidden_cols = set()
        self.row_heights = {}
        self.validations = []
        self.cf_blocks = []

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
        f1 = '"' + ",".join(options) + '"'
        self.validations.append(
            f'    <dataValidation type="list" allowBlank="0" showInputMessage="1" showErrorMessage="1" sqref="{sqref}">'
            f'<formula1>{escape(f1)}</formula1></dataValidation>'
        )

    def add_range_warning(self, sqref: str, lo: str, hi: str, title: str, msg: str):
        self.validations.append(
            f'    <dataValidation type="decimal" operator="between" errorStyle="warning" allowBlank="1" '
            f'showInputMessage="0" showErrorMessage="1" errorTitle="{escape(title)}" error="{escape(msg)}" sqref="{sqref}">'
            f'<formula1>{escape(lo)}</formula1><formula2>{escape(hi)}</formula2></dataValidation>'
        )

    def add_cf_not_between(self, sqref: str, lo: str, hi: str, dxf_id: int = 0, priority: int = 1):
        self.cf_blocks.append(
            f'  <conditionalFormatting sqref="{sqref}">\n'
            f'    <cfRule type="cellIs" dxfId="{dxf_id}" priority="{priority}" operator="notBetween">\n'
            f'      <formula>{escape(lo)}</formula>\n'
            f'      <formula>{escape(hi)}</formula>\n'
            f'    </cfRule>\n'
            f'  </conditionalFormatting>'
        )

    def add_cf_expr(self, sqref: str, expr: str, dxf_id: int = 0, priority: int = 1):
        self.cf_blocks.append(
            f'  <conditionalFormatting sqref="{sqref}">\n'
            f'    <cfRule type="expression" dxfId="{dxf_id}" priority="{priority}">\n'
            f'      <formula>{escape(expr)}</formula>\n'
            f'    </cfRule>\n'
            f'  </conditionalFormatting>'
        )

    def to_xml(self) -> str:
        lines = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
            '  <sheetViews><sheetView workbookViewId="0"/></sheetViews>',
            '  <sheetFormatPr defaultRowHeight="20"/>',
        ]
        all_cols = sorted(set(self.col_widths) | self.hidden_cols)
        if all_cols:
            lines.append("  <cols>")
            for c in all_cols:
                w = self.col_widths.get(c, 8)
                hid = ' hidden="1"' if c in self.hidden_cols else ""
                lines.append(f'    <col min="{c}" max="{c}" width="{w}" customWidth="1"{hid}/>')
            lines.append("  </cols>")
        lines.append("  <sheetData>")
        for r in sorted({rr for rr, _ in self.cells}):
            ht = f' ht="{self.row_heights[r]}" customHeight="1"' if r in self.row_heights else ""
            lines.append(f'    <row r="{r}"{ht}>')
            for c in sorted(cc for rr, cc in self.cells if rr == r):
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
        for cf in self.cf_blocks:
            lines.append(cf)
        if self.validations:
            lines.append(f'  <dataValidations count="{len(self.validations)}">')
            for dv in self.validations:
                lines.append(dv)
            lines.append("  </dataValidations>")
        lines.append("</worksheet>")
        return "\n".join(lines)


def make_dispatcher_v2_cfg_a() -> tuple[str, dict[tuple[int, int], tuple[float, float, float, float]]]:
    """dispatcher-v2 balanced_dc32 (64-AIV) averaged over 650 us compute window."""
    vals: dict[tuple[int, int], tuple[float, float, float, float]] = {}
    toks = []
    for c in range(32):
        if c % 2 == 0:
            v0 = (0.0, 3.1, 3.1, 0.0)   # AIV0: D-TX / C-Send
            v1 = (0.0, 0.0, 0.0, 0.0) if c == 0 else (0.0, 0.0, 6.8, 1.8)  # Core 0.1=Dispatcher, else Pool S
        else:
            v0 = (10.2, 1.0, 0.0, 3.1)  # AIV0: D-RX / C-Reduce
            v1 = (10.2, 0.0, 0.0, 20.4) # AIV1: Pool W
        vals[(c, 0)] = v0
        vals[(c, 1)] = v1
        for sub, v in ((0, v0), (1, v1)):
            if sum(v) > 0:
                toks.append(f"{c}.{sub}:{v[0]:g},{v[1]:g},{v[2]:g},{v[3]:g}")
    cfg = "CFGv1|Ti=590|Rp=145.3|Lm=0|Wp=0.1|Tb=15|Tt=0|M=D|AIV=" + ";".join(toks)
    return cfg, vals


def make_dispatcher_v2_cfg_b() -> str:
    """dispatcher-v2 balanced_dc32 active-window burst rates (W=300us, S=500us, D/C=200us)."""
    toks = []
    for c in range(32):
        if c % 2 == 0:
            toks.append(f"{c}.0:0,10.1,10.1,0")
            if c > 0:
                toks.append(f"{c}.1:0,0,8.8,2.3")
        else:
            toks.append(f"{c}.0:15.3,3.3,0,10.1")
            toks.append(f"{c}.1:22.1,0,0,44.2")
    return "CFGv1|Ti=590|Rp=145.3|Lm=0|Wp=0.4|Tb=15|Tt=0|M=D|AIV=" + ";".join(toks)


def build_sheet1() -> Sheet:
    sh = Sheet("性能估算器")
    sh.col_widths = {
        1: 11, 2: 11, 3: 9,
        4: 15, 5: 15, 6: 13, 7: 13,
        8: 16, 9: 16, 10: 13, 11: 13, 12: 14,
    }
    # Hide internal helper columns N..U (14..21)
    for hc in range(14, 22):
        sh.hidden_cols.add(hc)
    sh.row_heights = {1: 30, 2: 34, 4: 22, 14: 24, 21: 38, 22: 40, 24: 24, 25: 34}

    sh.set_str(1, 1, "Ascend 950DT 32-MixCore × 64-AIV 自由配置算子耗时估算模型（v5 双向导入/导出 + 自动写背压）", 1)
    sh.merge("A1:L1")
    sh.set_str(
        2, 1,
        "用法：① 往第 22 行「导入配置串」粘贴 CFGv1|... 即可自动填满顶部参数与下方 64×4 格（清空则全归零）；"
        "② 也可直接手改任意浅蓝格微调；③ 复制第 21 行「导出配置串」（Ctrl+C 后 Ctrl+Shift+V 粘纯文本）发给 AI 即可在服务器上 1:1 实测。",
        2,
    )
    sh.merge("A2:L2")

    default_import_str, init_vals = make_dispatcher_v2_cfg_a()

    # Pre-compute cached values for default dispatcher-v2 口径 A
    tot_hbm_r_c = sum(v[0] for v in init_vals.values())
    tot_hbm_w_c = sum(v[1] for v in init_vals.values())
    tot_l2_r_c  = sum(v[2] for v in init_vals.values())
    tot_l2_w_c  = sum(v[3] for v in init_vals.values())
    wp_c = round(0.07 * tot_hbm_w_c / 3550.0, 4)

    core_r_c = []
    core_aic_c = []
    core_s_c = []
    for c in range(32):
        r_sum = min(164.8, min(147.1, init_vals[(c, 0)][0] + init_vals[(c, 0)][2]) +
                           min(147.1, init_vals[(c, 1)][0] + init_vals[(c, 1)][2]))
        aic_r = max(0.0, min(145.3, 164.8 - r_sum))
        core_r_c.append(r_sum)
        core_aic_c.append(aic_r)
        core_s_c.append(aic_r / 145.3)
    n_eff_c = sum(core_s_c)
    min_s_c = min(core_s_c)
    tg_dyn_c = 590.0 * (32.0 / n_eff_c) * (1.0 + wp_c) + 15.0
    tg_stat_c = (590.0 / min_s_c) * (1.0 + wp_c) + 15.0
    tflops_c = 507.34 / tg_dyn_c * 1000.0
    interfered_cnt_c = sum(1 for s in core_s_c if s < 0.999)

    # Helper macro for parsing |KEY=val| from normalized $U$22
    def parse_top_num(key: str, default_expr: str, scale: str = "") -> str:
        k = f"|{key}="
        klen = len(k)
        inner = f'VALUE(MID($U$22,FIND("{k}",$U$22)+{klen},FIND("|",$U$22,FIND("{k}",$U$22)+{klen})-FIND("{k}",$U$22)-{klen})){scale}'
        return f"=IF($U$22=\"\",{default_expr},IFERROR({inner},{default_expr}))"

    # Left top: Operator & System Params (A4:E13)
    sh.set_str(4, 1, "一、算子与系统输入参数（随第 22 行导入自动填，也可手改）", 3)
    sh.merge("A4:E4")

    top_rows = [
        (5,  "理想 32 核纯算耗时 T_ideal (us)",        parse_top_num("Ti", "590"),   6, 590.0, "无 AIV 干扰满速计算耗时（支持导入 Ti=）"),
        (6,  "单 AIC 满载读需求 R_AIC_peak (GB/s)",    parse_top_num("Rp", "145.3"), 6, 145.3, "865 TFLOPS 喂数读带宽（支持导入 Rp=）"),
        (7,  "单轮总计算量 Total_FLOPs (GFLOPs)",      None,                         20, 507.34, "56 blocks=1064 tiles"),
        (8,  "单轮总 Tile 数",                         None,                         7, 1064,  "用于估算每核领片数"),
        (9,  "AIC 自身 L2 读未命中率 L2_miss_rate",    parse_top_num("Lm", "0", "/100"), 8, 0.0, "Hot-L2=0%；msprof: 2专家6%/3专家15%/7专家21%"),
        (10, "AIV 写背压系数 write_penalty (自动)",    "=ROUND(0.07*I6/D18,4)",      12, wp_c, "自动按全片HBM写占比估算(7%×I6/D18)，0写=0%，1.3T写≈2.5%"),
        (11, "调度/等待空泡 T_bubble (us)",            parse_top_num("Tb", "15"),    6, 15.0,  "零原子SPSC最优下界默认15；5池冷启动可填40~50"),
        (12, "Pool G 后通信/Reduce 尾巴 T_tail (us)",  parse_top_num("Tt", "0"),     6, 0.0,   "纯 G 填 0，EP32≈70 / 跨Pod EP64≈36"),
    ]
    for r, lbl, fml, st, val, note in top_rows:
        sh.set_str(r, 1, lbl, 16)
        sh.merge(f"A{r}:B{r}")
        if fml is None:
            sh.set_num(r, 3, val, st)
        else:
            sh.set_formula(r, 3, fml, st, val)
        sh.set_str(r, 4, note, 16)
        sh.merge(f"D{r}:E{r}")

    sh.set_str(13, 1, "调度模式选择（动态抢片 / 静态均分）", 16)
    sh.merge("A13:B13")
    f_mode = '=IF($U$22="","动态抢片",IFERROR(IF(MID($U$22,FIND("|M=",$U$22)+3,1)="S","静态均分","动态抢片"),"动态抢片"))'
    sh.set_formula(13, 3, f_mode, 5, "动态抢片")
    sh.set_str(13, 4, "MegaMoE Pool G 为动态抢片（支持导入 M=D/S）", 16)
    sh.merge("D13:E13")
    sh.add_dropdown("C13", ["动态抢片", "静态均分"])

    # Left bottom: Hardware bounds (A14:E19)
    sh.set_str(14, 1, "二、950DT 硬件上限常数 (GB/s)", 3)
    sh.merge("A14:B14")
    sh.set_str(14, 3, "读上限", 4)
    sh.set_str(14, 4, "写上限", 4)
    sh.set_str(14, 5, "说明（下限均为 0）", 4)
    hw_consts = [
        (15, "单 AIV 绕过 L2 (HBM)",  120.5, 180.0, "D/E 列超此值标红截断"),
        (16, "单 AIV 命中 L2",        147.1, 189.0, "F/G 列超此值标红截断"),
        (17, "单 Mix Core BIU 口宽",  164.8, 189.7, "AIV0+1 合计读/写上限"),
        (18, "全片 32 核 HBM 上限",   4151.4, 3550.0, "C=纯读 / D=读写混合"),
        (19, "全片 32 核 L2 上限",    5264.8, 5298.0, "全片 L2 读/写天花板"),
    ]
    for r, lbl, r_lim, w_lim, note in hw_consts:
        sh.set_str(r, 1, lbl, 16)
        sh.merge(f"A{r}:B{r}")
        sh.set_num(r, 3, r_lim, 6)
        sh.set_num(r, 4, w_lim, 6)
        sh.set_str(r, 5, note, 16)

    # Right top: Result Dashboard (G4:L19) -- data rows are 26..89!
    sh.set_str(4, 7, "三、自动计算结果仪表盘（公式区，勿手动改写）", 3)
    sh.merge("G4:L4")
    hbm_ceil_c = 3550.0 if tot_hbm_w_c > 0 else 4151.4
    dash = [
        (5,  "全片 HBM 读需求合计 (GB/s)",             "=SUM(N26:N89)+32*C6*C9", 9, round(tot_hbm_r_c, 1), "64 AIV 有效HBM读 + AIC L2 Miss"),
        (6,  "全片 HBM 写需求合计 (GB/s)",             "=SUM(O26:O89)", 9, round(tot_hbm_w_c, 1), "64 AIV 有效HBM写总量"),
        (7,  "当前适用 HBM 带宽天花板 (GB/s)",         "=IF(I6>0,D18,C18)", 9, hbm_ceil_c, "有写流量取混合上限，纯读取纯读上限"),
        (8,  "HBM 带宽缩放系数 k_hbm（<1=撞顶）",      "=IF(I5+I6<=I7,1,I7/(I5+I6))", 10, 1.0, '=IF(I8<1,"注意：HBM 已撞顶，已等比缩放！","HBM 充裕，未撞顶")'),
        (9,  "全片 L2 读 / 写总流量 (GB/s)",           "=SUM(I26:I89)*(1-C9)+SUM(P26:P89)", 9, round(sum(core_aic_c) + tot_l2_r_c, 1), '="L2写="&ROUND(SUM(Q26:Q89),1)&IF(I9>C19," (L2读超顶!)"," (正常)")'),
        (10, "受扰 Mix Core 数 / 干净 AIC 核数",       '=COUNTIF(J26:J89,"<0.999")', 11, interfered_cnt_c, '=32-I10&" 个干净 AIC 满速抢片"'),
        (11, "★ 全片等效满速 AIC 核数 N_eff（动态）",  "=SUM(J26:J89)", 19, round(n_eff_c, 2), "满分 32.00 核"),
        (12, "最慢单核速度系数 min(s_i)（静态）",      "=MIN(J26:J89)", 10, round(min_s_c, 2), "静态分配木桶短板"),
        (13, "动态抢片 Pool G 耗时 (us)",              "=C5*(32/I11)*(1+C10)+C11", 18, round(tg_dyn_c, 1), "MegaMoE 理论最优动态模式"),
        (14, "静态均分 Pool G 耗时 (us)",              "=C5/I12*(1+C10)+C11", 9, round(tg_stat_c, 1), "对比参考（木桶效应）"),
        (15, "当前所选模式 Pool G 耗时 T_G (us)",      '=IF(C13="动态抢片",I13,I14)', 18, round(tg_dyn_c, 1), "随左侧 C13 切换"),
        (16, "当前所选模式 Pool G 等效算力 (TFLOPS)",  "=C7/I15*1000", 18, round(tflops_c, 1), "950DT FP8 峰值 865 TFLOPS"),
        (17, "★★ 最终系统端到端完成耗时 T_system (us)","=I15+C12", 13, round(tg_dyn_c, 1), "T_G + Pool G 后通信/Reduce 尾巴"),
        (18, "对比：动态模式 T_system (us)",           "=I13+C12", 9, round(tg_dyn_c, 1), "动态抢片整系统耗时"),
        (19, "对比：静态模式 T_system (us)",           "=I14+C12", 9, round(tg_stat_c, 1), "静态均分整系统耗时"),
    ]
    for r, lbl, fml, st, cv, note in dash:
        sh.set_str(r, 7, lbl, 14 if r == 17 else 15)
        sh.merge(f"G{r}:H{r}")
        sh.set_formula(r, 9, fml, st, cv)
        if isinstance(note, str) and note.startswith("="):
            sh.set_formula(r, 10, note, 16)
        else:
            sh.set_str(r, 10, note, 16)
        sh.merge(f"J{r}:L{r}")
    sh.add_cf_expr("I8", "I8<1", dxf_id=0, priority=1)
    sh.add_cf_expr("I9", "I9>C19", dxf_id=0, priority=2)

    # Row 21: Live Export Config String Bar (C21:L21)
    sh.set_str(21, 1, "导出配置串\n(Ctrl+C 复制发AI)", 22)
    sh.merge("A21:B21")
    f_export = (
        '="CFGv1|Ti="&ROUND(C5,1)&"|Rp="&ROUND(C6,1)&"|Lm="&ROUND(C9*100,1)'
        '&"|Wp="&ROUND(C10*100,1)&"|Tb="&ROUND(C11,1)&"|Tt="&ROUND(C12,1)'
        '&"|M="&IF(C13="动态抢片","D","S")'
        '&"|AIV="&IF(S89="","NONE",LEFT(S89,LEN(S89)-1))'
    )
    sh.set_formula(21, 3, f_export, 23, default_import_str)
    sh.merge("C21:L21")

    # Row 22: Paste-to-Auto-Fill Import Config String Bar (C22:L22)
    sh.set_str(22, 1, "导入配置串\n(粘贴自动填表)", 24)
    sh.merge("A22:B22")
    sh.set_str(22, 3, default_import_str, 25)
    sh.merge("C22:L22")

    # Hidden normalizers on Row 22: T22 (AIV list delimited by ';'), U22 (top params delimited by '|')
    norm_t22 = default_import_str.replace("|AIV=", "|AIV=;") + ";"
    norm_u22 = "|" + default_import_str + "|"
    sh.set_formula(22, 20, '=IF(LEN(TRIM(C22))=0,"",SUBSTITUTE(TRIM(C22),"|AIV=","|AIV=;")&";")', 0, norm_t22)
    sh.set_formula(22, 21, '=IF(LEN(TRIM(C22))=0,"","|"&TRIM(C22)&"|")', 0, norm_u22)

    # Bottom table: Row 24 Section Header, Row 25 Column Headers, Rows 26..89 = 32 Mix Cores x 2 AIVs, Row 90 Summary
    sh.set_str(
        24, 1,
        "四、32 个 Mix Core × 64 个 AIV 逐核配置表（默认已通过第 22 行导入 dispatcher-v2 口径 A；粘贴新串自动刷新，也可手改任意格）",
        3,
    )
    sh.merge("A24:L24")

    headers = [
        "Mix Core\nID",
        "物理半区",
        "AIV\n编号",
        "HBM 读 (绕过L2)\n[0 ~ 120.5 GB/s]",
        "HBM 写 (绕过L2)\n[0 ~ 180.0 GB/s]",
        "L2 读\n[0 ~ 147.1 GB/s]",
        "L2 写\n[0 ~ 189.0 GB/s]",
        "本核 AIV 占读口\nR_AIV_eff (GB/s)",
        "同核 AIC 剩余读\nR_AIC_eff (GB/s)",
        "单核速度系数\ns_i (0~1)",
        "动态预计领片\n(tiles)",
        "静态预计耗时\n(us)",
    ]
    for idx, h in enumerate(headers, start=1):
        sh.set_str(25, idx, h, 4)

    for idx, h in enumerate(["cl_hbm_r", "cl_hbm_w", "cl_l2_r", "cl_l2_w", "tok", "acc", "imp_tok", "imp_hdr"], start=14):
        sh.set_str(25, idx, h, 4)

    acc_str = ""
    for core in range(32):
        r0 = 26 + core * 2
        r1 = r0 + 1
        die = "Die 0 (上)" if core < 16 else "Die 1 (下)"

        sh.set_num(r0, 1, core, 17)
        sh.merge(f"A{r0}:A{r1}")
        sh.set_str(r0, 2, die, 17)
        sh.merge(f"B{r0}:B{r1}")

        for sub, r in ((0, r0), (1, r1)):
            sh.set_str(r, 3, f"AIV{sub}", 21)
            v0, v1, v2, v3 = init_vals[(core, sub)]

            # Hidden column T (col 20): extract exact payload "v0,v1,v2,v3" for ";{core}.{sub}:"
            key = f";{core}.{sub}:"
            klen = len(key)
            f_imp = (
                f'=IF($T$22="","",IFERROR('
                f'MID($T$22,FIND("{key}",$T$22)+{klen},'
                f'FIND(";",$T$22,FIND("{key}",$T$22)+{klen})-FIND("{key}",$T$22)-{klen}),""))'
            )
            imp_cached = f"{v0:g},{v1:g},{v2:g},{v3:g}" if (v0 + v1 + v2 + v3) > 0 else ""
            sh.set_formula(r, 20, f_imp, 0, imp_cached)

            # D..G: auto-filled from T{r} using pure Excel 2007+ string functions (40-char padded slots)
            for ch_idx, (col_c, val_c) in enumerate(((4, v0), (5, v1), (6, v2), (7, v3))):
                pos = 1 + ch_idx * 40
                f_ch = f'=IF(T{r}="",0,IFERROR(VALUE(TRIM(MID(SUBSTITUTE(T{r},",",REPT(" ",40)),{pos},40))),0))'
                sh.set_formula(r, col_c, f_ch, 6, val_c)

            # Hidden clamped values (N..Q)
            sh.set_formula(r, 14, f"=MIN($C$15,MAX(0,D{r}))", 9, v0)
            sh.set_formula(r, 15, f"=MIN($D$15,MAX(0,E{r}))", 9, v1)
            sh.set_formula(r, 16, f"=MIN($C$16,MAX(0,F{r}))", 9, v2)
            sh.set_formula(r, 17, f"=MIN($D$16,MAX(0,G{r}))", 9, v3)

            # Hidden export token (R) & cumulative string (S)
            f_tok = (
                f'=IF(N{r}+O{r}+P{r}+Q{r}=0,"",'
                f'"{core}.{sub}:"&ROUND(N{r},1)&","&ROUND(O{r},1)&","&ROUND(P{r},1)&","&ROUND(Q{r},1)&";")'
            )
            tok_c = f"{core}.{sub}:{v0:g},{v1:g},{v2:g},{v3:g};" if (v0 + v1 + v2 + v3) > 0 else ""
            acc_str += tok_c
            sh.set_formula(r, 18, f_tok, 0, tok_c)
            if r == 26:
                sh.set_formula(r, 19, "=R26", 0, acc_str)
            else:
                sh.set_formula(r, 19, f"=S{r-1}&R{r}", 0, acc_str)

        # Mix Core merged output columns (H..L on r0:r1)
        f_h = f"=MIN($C$17,MIN($C$16,N{r0}*$I$8+P{r0})+MIN($C$16,N{r1}*$I$8+P{r1}))"
        sh.set_formula(r0, 8, f_h, 9, round(core_r_c[core], 1))
        sh.merge(f"H{r0}:H{r1}")

        f_i = f"=MAX(0,MIN($C$6,$C$17-H{r0}))"
        sh.set_formula(r0, 9, f_i, 9, round(core_aic_c[core], 1))
        sh.merge(f"I{r0}:I{r1}")

        f_j = f"=I{r0}/$C$6"
        sh.set_formula(r0, 10, f_j, 10, round(core_s_c[core], 4))
        sh.merge(f"J{r0}:J{r1}")

        f_k = f"=$C$8*J{r0}/$I$11"
        sh.set_formula(r0, 11, f_k, 9, round(1064.0 * core_s_c[core] / n_eff_c, 1))
        sh.merge(f"K{r0}:K{r1}")

        f_l = f"=IF(J{r0}>0,$C$5/J{r0},99999)"
        sh.set_formula(r0, 12, f_l, 9, round(590.0 / core_s_c[core], 1))
        sh.merge(f"L{r0}:L{r1}")

    # Row 90: Summary row
    sh.set_str(90, 1, "合计（已截断有效值）", 15)
    sh.merge("A90:C90")
    sh.set_formula(90, 4, "=SUM(N26:N89)", 18, round(tot_hbm_r_c, 1))
    sh.set_formula(90, 5, "=SUM(O26:O89)", 18, round(tot_hbm_w_c, 1))
    sh.set_formula(90, 6, "=SUM(P26:P89)", 18, round(tot_l2_r_c, 1))
    sh.set_formula(90, 7, "=SUM(Q26:Q89)", 18, round(tot_l2_w_c, 1))
    sh.set_formula(90, 8, "=SUM(H26:H89)", 18, round(sum(core_r_c), 1))
    sh.set_formula(90, 9, "=SUM(I26:I89)", 18, round(sum(core_aic_c), 1))
    sh.set_formula(90, 10, "=SUM(J26:J89)", 19, round(n_eff_c, 2))
    sh.set_formula(90, 11, "=SUM(K26:K89)", 18, 1064.0)
    sh.set_formula(90, 12, "=MAX(L26:L89)", 18, round(590.0 / min_s_c, 1))

    # Conditional formatting: out-of-range inputs turn RED immediately!
    sh.add_cf_not_between("D26:D89", "0", "$C$15", dxf_id=0, priority=10)
    sh.add_cf_not_between("E26:E89", "0", "$D$15", dxf_id=0, priority=11)
    sh.add_cf_not_between("F26:F89", "0", "$C$16", dxf_id=0, priority=12)
    sh.add_cf_not_between("G26:G89", "0", "$D$16", dxf_id=0, priority=13)
    sh.add_cf_expr("H26:H89", "AND(MOD(ROW(),2)=0,N26+P26+N27+P27>$C$17)", dxf_id=0, priority=14)

    sh.add_range_warning("D26:D89", "0", "=$C$15", "超出单 AIV HBM 读上限", "合理范围为 0 ~ 120.5 GB/s；继续保留将标红并自动按上下限截断计算。")
    sh.add_range_warning("E26:E89", "0", "=$D$15", "超出单 AIV HBM 写上限", "合理范围为 0 ~ 180.0 GB/s；继续保留将标红并自动按上下限截断计算。")
    sh.add_range_warning("F26:F89", "0", "=$C$16", "超出单 AIV L2 读上限",  "合理范围为 0 ~ 147.1 GB/s；继续保留将标红并自动按上下限截断计算。")
    sh.add_range_warning("G26:G89", "0", "=$D$16", "超出单 AIV L2 写上限",  "合理范围为 0 ~ 189.0 GB/s；继续保留将标红并自动按上下限截断计算。")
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
        "1 AIV 读HBM\n核数(s=0.58)",
        "1 AIV 读L2\n核数(s=0.40)",
        "2 AIV 读HBM\n核数(s=0.27)",
        "2 AIV 读L2\n核数(s=0.21)",
        "核数校验\n(须=32)",
        "本段等效核数\nN_eff(k)",
        "本段完成工作量\n(核·us)",
        "累计完成进度\n(%)",
    ]
    for i, h in enumerate(hdrs, start=1):
        sh.set_str(5, i, h, 4)

    phases = [
        (6, "阶段 1：开场 D+W 齐发", 160.0, 16, 16, 0, 0, 0),
        (7, "阶段 2：中段 W+S 并发", 220.0, 12, 12, 8, 0, 0),
        (8, "阶段 3：后段 S+C 并发", 180.0, 20,  0, 12, 0, 0),
        (9, "阶段 4：预留自定义段",   0.0, 32,  0,  0, 0, 0),
    ]
    s1h, s1l, s2h, s2l = (164.8 - 80.0) / 145.3, (164.8 - 106.5) / 145.3, (164.8 - 125.5) / 145.3, (164.8 - 134.8) / 145.3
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
            f"+D{r}*('性能估算器'!$C$17-80.0)/'性能估算器'!$C$6"
            f"+E{r}*('性能估算器'!$C$17-106.5)/'性能估算器'!$C$6"
            f"+F{r}*('性能估算器'!$C$17-125.5)/'性能估算器'!$C$6"
            f"+G{r}*('性能估算器'!$C$17-134.8)/'性能估算器'!$C$6"
        )
        neff = c0 + c1h * s1h + c1l * s1l + c2h * s2h + c2l * s2l
        work = neff * dt
        cum += work
        sh.set_formula(r, 9, f_neff, 10, round(neff, 2))
        sh.set_formula(r, 10, f"=B{r}*I{r}", 9, round(work, 1))
        sh.set_formula(r, 11, f"=SUM($J$6:J{r})/(32*'性能估算器'!$C$5)", 12, round(cum / tot_work, 4))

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
        "+D10*('性能估算器'!$C$17-80.0)/'性能估算器'!$C$6"
        "+E10*('性能估算器'!$C$17-106.5)/'性能估算器'!$C$6"
        "+F10*('性能估算器'!$C$17-125.5)/'性能估算器'!$C$6"
        "+G10*('性能估算器'!$C$17-134.8)/'性能估算器'!$C$6"
    )
    neff10 = 28 + 4 * s1l
    rem_work = max(0.0, tot_work - cum)
    dt10 = rem_work / neff10
    sh.set_formula(r, 9, f_neff10, 10, round(neff10, 2))
    sh.set_formula(r, 2, "=MAX(0,(32*'性能估算器'!$C$5-SUM(J6:J9))/I10)", 18, round(dt10, 1))
    sh.set_formula(r, 10, "=B10*I10", 9, round(rem_work, 1))
    sh.set_formula(r, 11, "=SUM($J$6:J10)/(32*'性能估算器'!$C$5)", 12, 1.0)

    sh.set_str(13, 1, "多阶段汇总输出", 3)
    sh.merge("A13:E13")
    tot_busy = 160.0 + 220.0 + 180.0 + dt10
    avg_neff = tot_work / tot_busy
    summary_rows = [
        (14, "整轮理想总工作量 (核·us)",           "=32*'性能估算器'!$C$5", 9, round(tot_work, 1)),
        (15, "全流程时间加权平均等效核数 N_eff_avg", "=C14/C16", 19, round(avg_neff, 2)),
        (16, "多阶段纯计算耗时 T_G_busy (us)",      "=SUM(B6:B10)", 18, round(tot_busy, 1)),
        (17, "计入写背压与空泡 Pool G 耗时 (us)",   "=C16*(1+'性能估算器'!$C$10)+'性能估算器'!$C$11", 18, round(tot_busy + 15.0, 1)),
        (18, "★★ 多阶段系统端到端耗时 T_system (us)", "=C17+'性能估算器'!$C$12", 13, round(tot_busy + 15.0, 1)),
    ]
    for rr, lbl, fml, st, cv in summary_rows:
        sh.set_str(rr, 1, lbl, 14 if rr == 18 else 15)
        sh.merge(f"A{rr}:B{rr}")
        sh.set_formula(rr, 3, fml, st, cv)
        sh.merge(f"C{rr}:E{rr}")
    return sh


def build_sheet3() -> Sheet:
    sh = Sheet("硬件标定常数与验证")
    sh.col_widths = {1: 34, 2: 14, 3: 16, 4: 16, 5: 16, 6: 44}
    sh.row_heights = {1: 30, 3: 22, 4: 26, 15: 22, 16: 26, 25: 22, 26: 26, 27: 44, 28: 44, 29: 44}

    sh.set_str(1, 1, "Ascend 950DT（1650 MHz）实测硬件带宽常数、公式校验与常用预设配置串", 1)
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
    for c, h in enumerate(["实验场景", "等效核数 N_eff", "模型预测 (us)", "硬件实测 (us)", "相对误差", "关键观察"], 1):
        sh.set_str(16, c, h, 4)

    val_rows = [
        ("4.3a 16×AIV0 读 HBM（铺开 16 核）",                   25.44, 745.1, 755.6, "16 干净核各抢 40.9 片，16 慢核各算 25.6 片"),
        ("4.3b 8×(AIV0+1) 读 HBM（打包 8 核）",                 26.16, 721.6, 723.8, "打包比铺开快 -31.8 us（24 干净核各抢 40 片）"),
        ("4.4a 16×AIV0 读 L2（铺开 16 核）",                    22.40, 842.1, 833.4, "AIV 读 L2 抢口更狠，仅剩 22.4 等效核"),
        ("4.4b 8×(AIV0+1) 读 L2（打包 8 核）",                  25.68, 736.0, 754.4, "打包比铺开快 -79.0 us"),
        ("CFGv1 17-AIV 混合纯读 (416 GB/s, Tb=15)",             30.35, 637.2, 638.3, "23 干净核各抢 34.8 片，误差 -1.1 us (-0.2%)"),
        ("CFGv1 51-AIV 零原子 SPSC (HBM_W=1.28T, 自动Wp=2.5%)", 29.87, 662.9, 662.4, "去原子加降 -31 us；100GB/s 写对本核零拖慢，误差 +0.5 us"),
    ]
    for idx, (name, neff, pred, real, note) in enumerate(val_rows, start=17):
        sh.set_str(idx, 1, name, 16)
        sh.set_num(idx, 2, neff, 10)
        sh.set_num(idx, 3, pred, 9)
        sh.set_num(idx, 4, real, 9)
        sh.set_formula(idx, 5, f"=ABS(C{idx}-D{idx})/D{idx}", 12, round(abs(pred - real) / real, 4))
        sh.set_str(idx, 6, note, 16)

    # Section 3: Ready-to-copy preset CFGv1 strings for pasting into Sheet 1 C22!
    sh.set_str(25, 1, "三、常用预设 CFGv1 配置串（直接复制右侧整格粘贴到 Sheet 1 第 22 行「导入配置串」即可自动填表）", 3)
    sh.merge("A25:F25")
    sh.set_str(26, 1, "预设名称", 4)
    sh.set_str(26, 2, "可直接复制粘贴到 Sheet 1 C22 的 CFGv1 字符串", 4)
    sh.merge("B26:F26")

    cfg_a, _ = make_dispatcher_v2_cfg_a()
    cfg_b = make_dispatcher_v2_cfg_b()
    cfg_51 = (
        "CFGv1|Ti=590|Rp=145.3|Lm=0|Wp=2.5|Tb=15|Tt=0|M=D|AIV="
        "0.0:32,0,0,0;0.1:32,0,0,0;1.0:32,0,0,0;1.1:32,0,0,0;2.0:32,0,0,0;2.1:32,0,0,0;"
        "3.0:32,0,11,0;3.1:32,0,11,0;4.0:32,0,11,0;4.1:0,0,11,0;"
        "5.0:0,16,0,0;5.1:0,16,0,0;6.0:0,16,0,0;6.1:0,16,0,0;7.0:0,16,0,0;7.1:0,16,0,0;8.0:0,16,0,0;"
        "11.0:0,50,0,0;11.1:0,50,0,0;12.0:0,50,0,0;12.1:0,50,0,0;13.0:0,50,0,0;13.1:0,50,0,0;"
        "14.0:0,50,0,0;14.1:0,50,0,0;15.0:0,50,0,0;15.1:0,50,0,0;16.0:0,50,0,0;16.1:0,50,0,0;"
        "17.0:0,50,0,0;17.1:0,50,0,0;18.0:0,50,0,0;18.1:0,50,0,0;19.0:0,50,0,0;19.1:0,50,0,0;"
        "22.1:0,32,0,0;23.0:0,32,0,0;23.1:0,32,0,0;24.0:0,32,14,0;24.1:0,32,14,0;"
        "25.0:0,32,14,0;25.1:0,32,14,0;26.0:0,32,14,0;26.1:0,0,14,0;"
        "28.0:16,0,0,0;28.1:16,0,0,0;29.0:16,0,0,0;29.1:16,0,0,0;30.0:16,0,0,0;30.1:16,0,0,0;31.0:16,0,0,0;31.1:16,0,0,0"
    )
    presets = [
        (27, "dispatcher-v2 口径 A（全窗口 650us 均匀摊平，预测 607.6 us）", cfg_a),
        (28, "dispatcher-v2 口径 B（活跃期突发并发，预测 646.0 us）", cfg_b),
        (29, "你刚才实测的 51-AIV 混合配置（预测 662.9 vs 实测 662.4 us）", cfg_51),
    ]
    for rr, pname, pstr in presets:
        sh.set_str(rr, 1, pname, 16)
        sh.set_str(rr, 2, pstr, 25)
        sh.merge(f"B{rr}:F{rr}")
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
    if os.name == "nt":
        out_path = r"D:\ChenBohao\10-MegaMoe\01-Result\Ascend950DT_MegaMoE_BIU_Perf_Model_v5_ImportExport.xlsx"
    elif len(sys.argv) > 1 and sys.argv[1] and not sys.argv[1].startswith("-"):
        out_path = sys.argv[1]
    else:
        out_path = "/users/cbh/.gemini/antigravity-cli/brain/6283d8d8-7e72-4a90-a590-0251f6d134de/scratch/Ascend950DT_MegaMoE_BIU_Perf_Model_v5_ImportExport.xlsx"
    write_xlsx(out_path, [build_sheet1(), build_sheet2(), build_sheet3()])
    print("GENERATED:", out_path, os.path.getsize(out_path), "bytes")

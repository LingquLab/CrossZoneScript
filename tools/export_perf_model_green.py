#!/usr/bin/env python3
"""Pure-stdlib OOXML (.xlsx) generator for Ascend 950DT MegaMoE BIU Performance Model (v6 - 2 Sheets):
  Sheet 1: 按带宽估算(GB_s)  - 64-AIV free bandwidth input, bidirectional CFGv1 import/export, auto write_penalty
  Sheet 2: 按数据量解方程(MB) - 64-AIV fixed-volume (MB) input + 16-step zero-circular-ref bisection solver -> optimal T* & CFGv1 export
"""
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

    def add_ge_zero_warning(self, sqref: str):
        self.validations.append(
            f'    <dataValidation type="decimal" operator="greaterThanOrEqual" errorStyle="warning" allowBlank="1" '
            f'showInputMessage="0" showErrorMessage="1" errorTitle="数据量不能为负" error="请输入 >= 0 的数据量（MB）；负数将标红并按 0 处理。" sqref="{sqref}">'
            f'<formula1>0</formula1></dataValidation>'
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

    def add_cf_lt_zero(self, sqref: str, dxf_id: int = 0, priority: int = 1):
        self.cf_blocks.append(
            f'  <conditionalFormatting sqref="{sqref}">\n'
            f'    <cfRule type="cellIs" dxfId="{dxf_id}" priority="{priority}" operator="lessThan">\n'
            f'      <formula>0</formula>\n'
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


def make_dispatcher_v2_mb() -> dict[tuple[int, int], tuple[float, float, float, float]]:
    """Exact single-epoch data volumes (MB) per AIV on dispatcher-v2 balanced_dc32 (T=1024, P=6, L=6, F=1, H=5120, I=2304)."""
    vals: dict[tuple[int, int], tuple[float, float, float, float]] = {}
    for c in range(32):
        if c % 2 == 0:
            v0 = (0.0, 2.03, 2.03, 0.0)   # AIV0: D-TX / C-Send (32.44 MB / 16)
            v1 = (0.0, 0.0, 0.0, 0.0) if c == 0 else (0.0, 0.0, 4.40, 1.14)  # Core 0.1=Dispatcher, else Pool S (66.06/15, 17.03/15)
        else:
            v0 = (6.62, 0.66, 0.0, 2.03)  # AIV0: D-RX + C-Reduce (105.84/16, 10.49/16, 32.44/16)
            v1 = (6.64, 0.0, 0.0, 13.27)  # AIV1: Pool W FP4->FP8 (106.17/16, 212.34/16)
        vals[(c, 0)] = v0
        vals[(c, 1)] = v1
    return vals


def solve_volume_bisection(
    mb_vals: dict[tuple[int, int], tuple[float, float, float, float]],
    t_ideal: float = 590.0,
    r_peak: float = 145.3,
    l2_miss: float = 0.0,
    t_bubble: float = 15.0,
    steps: int = 16,
):
    """Exact mirror of Sheet 2's 16-step Excel bisection solver."""
    c_hbm_r, c_hbm_w = 120.5, 180.0
    c_l2_r, c_l2_w = 147.1, 189.0
    c_biu_r, c_biu_w = 164.8, 189.7
    hbm_r_ceil, hbm_mix_ceil = 4151.4, 3550.0
    l2_r_ceil, l2_w_ceil = 5264.8, 5298.0

    tot_hr = sum(v[0] for v in mb_vals.values())
    tot_hw = sum(v[1] for v in mb_vals.values())
    tot_lr = sum(v[2] for v in mb_vals.values())
    tot_lw = sum(v[3] for v in mb_vals.values())
    hbm_ceil = hbm_mix_ceil if tot_hw > 0 else hbm_r_ceil

    aiv_floors = []
    for v in mb_vals.values():
        aiv_floors.append(max(
            v[0] / c_hbm_r, v[1] / c_hbm_w, v[2] / c_l2_r, v[3] / c_l2_w,
            (v[0] + v[2]) / c_l2_r, (v[1] + v[3]) / c_l2_w,
        ) * 1000.0)
    biu_floors = []
    core_hr, core_lr = [], []
    for c in range(32):
        v0, v1 = mb_vals[(c, 0)], mb_vals[(c, 1)]
        hr = v0[0] + v1[0]
        hw = v0[1] + v1[1]
        lr = v0[2] + v1[2]
        lw = v0[3] + v1[3]
        core_hr.append(hr)
        core_lr.append(lr)
        biu_floors.append(max((hr + lr) / c_biu_r, (hw + lw) / c_biu_w) * 1000.0)

    t_hbm_floor = (tot_hr + tot_hw) / hbm_ceil * 1000.0
    t_l2_floor = max(tot_lr / l2_r_ceil, tot_lw / l2_w_ceil) * 1000.0
    t_bw_floor = max(max(aiv_floors), max(biu_floors), t_hbm_floor, t_l2_floor)

    lo = max(t_ideal + t_bubble, t_bw_floor)
    hi = max(lo * 4.0, 4000.0)
    trace = []
    for _ in range(steps):
        mid = 0.5 * (lo + hi)
        hbm_dem = (tot_hr + tot_hw) / mid * 1000.0 + 32.0 * r_peak * l2_miss
        k_hbm = 1.0 if hbm_dem <= hbm_ceil else (hbm_ceil / hbm_dem)
        s_list = []
        for c in range(32):
            r_aiv = min(c_biu_r, (core_hr[c] * k_hbm + core_lr[c]) / mid * 1000.0)
            r_aic = max(0.0, min(r_peak, c_biu_r - r_aiv))
            s_list.append(r_aic / r_peak)
        neff = sum(s_list)
        wp = round(0.07 * (tot_hw / mid * 1000.0) / hbm_mix_ceil, 4)
        f_val = (t_ideal * (32.0 / neff) * (1.0 + wp) + t_bubble) if neff > 0 else 99999.0
        trace.append((lo, hi, mid, k_hbm, neff, wp, f_val, s_list))
        if f_val > mid:
            lo = mid
        else:
            hi = mid
    return t_bw_floor, trace


def make_solved_cfg_str(mb_vals: dict[tuple[int, int], tuple[float, float, float, float]], t_star: float, wp: float) -> tuple[str, dict[tuple[int, int], tuple[float, float, float, float]]]:
    bw_vals = {}
    toks = []
    for c in range(32):
        for sub in (0, 1):
            v = mb_vals[(c, sub)]
            r = tuple(round(x / t_star * 1000.0, 1) for x in v)
            bw_vals[(c, sub)] = r
            if sum(r) > 0:
                toks.append(f"{c}.{sub}:{r[0]:g},{r[1]:g},{r[2]:g},{r[3]:g}")
    cfg = f"CFGv1|Ti=590|Rp=145.3|Lm=0|Wp={round(wp*100,1):g}|Tb=15|Tt=0|M=D|AIV=" + ";".join(toks)
    return cfg, bw_vals


def build_sheet1_bandwidth() -> Sheet:
    sh = Sheet("按带宽估算(GB_s)")
    sh.col_widths = {
        1: 11, 2: 11, 3: 9,
        4: 15, 5: 15, 6: 13, 7: 13,
        8: 16, 9: 16, 10: 13, 11: 13, 12: 14,
    }
    for hc in range(14, 22):
        sh.hidden_cols.add(hc)
    sh.row_heights = {1: 30, 2: 34, 4: 22, 14: 24, 21: 38, 22: 40, 24: 24, 25: 34}

    sh.set_str(1, 1, "第一页：按读写带宽 (GB/s) 估算算子耗时（支持 CFGv1 双向粘贴导入 / 导出 + 自动写背压）", 1)
    sh.merge("A1:L1")
    sh.set_str(
        2, 1,
        "用法：① 往第 22 行「导入配置串」粘贴 CFGv1|...（如第二页解方程导出的最优串）即可自动填满顶部参数与下方 64×4 格（清空则归零）；"
        "② 也可直接手改浅蓝格；③ 复制第 21 行「导出配置串」（Ctrl+C 后 Ctrl+Shift+V 粘纯文本）发给 AI 即可在服务器上 1:1 实测。",
        2,
    )
    sh.merge("A2:L2")

    mb_default = make_dispatcher_v2_mb()
    _, trace_def = solve_volume_bisection(mb_default)
    t_star_def = trace_def[-1][2]
    wp_def = trace_def[-1][5]
    default_import_str, init_vals = make_solved_cfg_str(mb_default, t_star_def, wp_def)

    tot_hbm_r_c = sum(v[0] for v in init_vals.values())
    tot_hbm_w_c = sum(v[1] for v in init_vals.values())
    tot_l2_r_c  = sum(v[2] for v in init_vals.values())
    tot_l2_w_c  = sum(v[3] for v in init_vals.values())
    wp_c = round(0.07 * tot_hbm_w_c / 3550.0, 4)

    core_r_c, core_aic_c, core_s_c = [], [], []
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

    def parse_top_num(key: str, default_expr: str, scale: str = "") -> str:
        k = f"|{key}="
        klen = len(k)
        inner = f'VALUE(MID($U$22,FIND("{k}",$U$22)+{klen},FIND("|",$U$22,FIND("{k}",$U$22)+{klen})-FIND("{k}",$U$22)-{klen})){scale}'
        return f'=IF($U$22="",{default_expr},IFERROR({inner},{default_expr}))'

    sh.set_str(4, 1, "一、算子与系统输入参数（随第 22 行导入自动填，也可手改）", 3)
    sh.merge("A4:E4")
    top_rows = [
        (5,  "理想 32 核纯算耗时 T_ideal (us)",        parse_top_num("Ti", "590"),       6, 590.0, "无 AIV 干扰满速计算耗时（支持导入 Ti=）"),
        (6,  "单 AIC 满载读需求 R_AIC_peak (GB/s)",    parse_top_num("Rp", "145.3"),     6, 145.3, "865 TFLOPS 喂数读带宽（支持导入 Rp=）"),
        (7,  "单轮总计算量 Total_FLOPs (GFLOPs)",      None,                             20, 507.34, "56 blocks=1064 tiles"),
        (8,  "单轮总 Tile 数",                         None,                             7, 1064,  "用于估算每核领片数"),
        (9,  "AIC 自身 L2 读未命中率 L2_miss_rate",    parse_top_num("Lm", "0", "/100"), 8, 0.0,   "Hot-L2=0%；msprof: 2专家6%/3专家15%/7专家21%"),
        (10, "AIV 写背压系数 write_penalty (自动)",    "=ROUND(0.07*I6/D18,4)",          12, wp_c, "自动按全片HBM写占比估算(7%×I6/D18)，0写=0%，1.3T写≈2.5%"),
        (11, "调度/等待空泡 T_bubble (us)",            parse_top_num("Tb", "15"),        6, 15.0,  "零原子SPSC最优下界默认15；5池冷启动可填40~50"),
        (12, "Pool G 后通信/Reduce 尾巴 T_tail (us)",  parse_top_num("Tt", "0"),         6, 0.0,   "纯 G 填 0，EP32≈70 / 跨Pod EP64≈36"),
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

    sh.set_str(22, 1, "导入配置串\n(粘贴自动填表)", 24)
    sh.merge("A22:B22")
    sh.set_str(22, 3, default_import_str, 25)
    sh.merge("C22:L22")

    norm_t22 = default_import_str.replace("|AIV=", "|AIV=;") + ";"
    norm_u22 = "|" + default_import_str + "|"
    sh.set_formula(22, 20, '=IF(LEN(TRIM(C22))=0,"",SUBSTITUTE(TRIM(C22),"|AIV=","|AIV=;")&";")', 0, norm_t22)
    sh.set_formula(22, 21, '=IF(LEN(TRIM(C22))=0,"","|"&TRIM(C22)&"|")', 0, norm_u22)

    sh.set_str(
        24, 1,
        "四、32 个 Mix Core × 64 个 AIV 逐核读写带宽表 (GB/s)（默认导入第二页解出的 dispatcher-v2 最优均速；粘贴新串自动刷新）",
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
    for idx, h in enumerate(["cl_hr", "cl_hw", "cl_lr", "cl_lw", "tok", "acc", "imp_tok", "imp_hdr"], start=14):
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

            key = f";{core}.{sub}:"
            klen = len(key)
            f_imp = (
                f'=IF($T$22="","",IFERROR('
                f'MID($T$22,FIND("{key}",$T$22)+{klen},'
                f'FIND(";",$T$22,FIND("{key}",$T$22)+{klen})-FIND("{key}",$T$22)-{klen}),""))'
            )
            imp_cached = f"{v0:g},{v1:g},{v2:g},{v3:g}" if (v0 + v1 + v2 + v3) > 0 else ""
            sh.set_formula(r, 20, f_imp, 0, imp_cached)

            for ch_idx, (col_c, val_c) in enumerate(((4, v0), (5, v1), (6, v2), (7, v3))):
                pos = 1 + ch_idx * 40
                f_ch = f'=IF(T{r}="",0,IFERROR(VALUE(TRIM(MID(SUBSTITUTE(T{r},",",REPT(" ",40)),{pos},40))),0))'
                sh.set_formula(r, col_c, f_ch, 6, val_c)

            sh.set_formula(r, 14, f"=MIN($C$15,MAX(0,D{r}))", 9, v0)
            sh.set_formula(r, 15, f"=MIN($D$15,MAX(0,E{r}))", 9, v1)
            sh.set_formula(r, 16, f"=MIN($C$16,MAX(0,F{r}))", 9, v2)
            sh.set_formula(r, 17, f"=MIN($D$16,MAX(0,G{r}))", 9, v3)

            f_tok = (
                f'=IF(N{r}+O{r}+P{r}+Q{r}=0,"",'
                f'"{core}.{sub}:"&ROUND(N{r},1)&","&ROUND(O{r},1)&","&ROUND(P{r},1)&","&ROUND(Q{r},1)&";")'
            )
            tok_c = f"{core}.{sub}:{v0:g},{v1:g},{v2:g},{v3:g};" if (v0 + v1 + v2 + v3) > 0 else ""
            acc_str += tok_c
            sh.set_formula(r, 18, f_tok, 0, tok_c)
            sh.set_formula(r, 19, "=R26" if r == 26 else f"=S{r-1}&R{r}", 0, acc_str)

        f_h = f"=MIN($C$17,MIN($C$16,N{r0}*$I$8+P{r0})+MIN($C$16,N{r1}*$I$8+P{r1}))"
        sh.set_formula(r0, 8, f_h, 9, round(core_r_c[core], 1))
        sh.merge(f"H{r0}:H{r1}")

        sh.set_formula(r0, 9, f"=MAX(0,MIN($C$6,$C$17-H{r0}))", 9, round(core_aic_c[core], 1))
        sh.merge(f"I{r0}:I{r1}")

        sh.set_formula(r0, 10, f"=I{r0}/$C$6", 10, round(core_s_c[core], 4))
        sh.merge(f"J{r0}:J{r1}")

        sh.set_formula(r0, 11, f"=$C$8*J{r0}/$I$11", 9, round(1064.0 * core_s_c[core] / n_eff_c, 1))
        sh.merge(f"K{r0}:K{r1}")

        sh.set_formula(r0, 12, f"=IF(J{r0}>0,$C$5/J{r0},99999)", 9, round(590.0 / core_s_c[core], 1))
        sh.merge(f"L{r0}:L{r1}")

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


def make_vol_str(mb_vals: dict[tuple[int, int], tuple[float, float, float, float]]) -> str:
    toks = []
    for c in range(32):
        for sub in (0, 1):
            v = mb_vals[(c, sub)]
            if sum(v) > 0:
                toks.append(f"{c}.{sub}:{round(v[0],2):g},{round(v[1],2):g},{round(v[2],2):g},{round(v[3],2):g}")
    return "VOLv1|Ti=590|Rp=145.3|Lm=0|Tb=15|Tt=0|AIV=" + ";".join(toks)


def solve_volume_burst(
    mb_vals: dict[tuple[int, int], tuple[float, float, float, float]],
    t_ideal: float = 590.0,
    r_peak: float = 145.3,
    t_bubble: float = 15.0,
):
    """Exact mirror of Sheet 2's closed-form full-speed burst-until-done model."""
    c_biu_r, c_biu_w = 164.8, 189.7
    r1_hbm, r1_l2 = 80.0, 110.0
    r2_hbm, r2_l2 = 125.5, 134.8
    w_hbm, w_l2 = 120.0, 125.0
    free_mb_per_us = (c_biu_r - r_peak) / 1000.0  # 0.0195 MB/us
    r_peak_mb_per_us = r_peak / 1000.0            # 0.1453 MB/us

    tot_hr = sum(v[0] for v in mb_vals.values())
    tot_hw = sum(v[1] for v in mb_vals.values())
    tot_lr = sum(v[2] for v in mb_vals.values())
    tot_lw = sum(v[3] for v in mb_vals.values())
    hbm_ceil = 3550.0 if tot_hw > 0 else 4151.4

    aiv_durs = {}
    core_tburst = []
    core_loss = []
    for c in range(32):
        v0, v1 = mb_vals[(c, 0)], mb_vals[(c, 1)]
        t0 = max(v0[0] / r1_hbm + v0[2] / r1_l2, v0[1] / w_hbm + v0[3] / w_l2) * 1000.0
        t1 = max(v1[0] / r1_hbm + v1[2] / r1_l2, v1[1] / w_hbm + v1[3] / w_l2) * 1000.0
        t2_r = ((v0[0] + v1[0]) / r2_hbm + (v0[2] + v1[2]) / r2_l2) * 1000.0
        t2_w = ((v0[1] + v1[1] + v0[3] + v1[3]) / c_biu_w) * 1000.0
        tb_c = max(t0, t1, t2_r, t2_w)
        aiv_durs[(c, 0)] = t0
        aiv_durs[(c, 1)] = t1
        vr_c = v0[0] + v1[0] + v0[2] + v1[2]
        loss_c = max(0.0, vr_c - free_mb_per_us * tb_c) / r_peak_mb_per_us
        core_tburst.append(tb_c)
        core_loss.append(loss_c)

    t_hbm_floor = (tot_hr + tot_hw) / hbm_ceil * 1000.0
    t_l2_floor = max(tot_lr / 5264.8, tot_lw / 5298.0) * 1000.0
    t_bw_floor = max(max(core_tburst), t_hbm_floor, t_l2_floor)
    w_pen_us = 0.07 * tot_hw / 3.550
    t_avg = max(t_bw_floor, t_ideal + sum(core_loss) / 32.0 + w_pen_us)
    t_span = t_avg + t_bubble
    return t_bw_floor, w_pen_us, t_avg, t_span, core_tburst, core_loss, aiv_durs


def build_sheet2_volume_burst() -> Sheet:
    """Sheet 2: Fill each AIV's total single-epoch data volume (MB) -> closed-form full-speed burst-until-done prediction."""
    sh = Sheet("按数据量_满速突发(MB)")
    sh.col_widths = {
        1: 11, 2: 11, 3: 9,
        4: 15, 5: 15, 6: 13, 7: 13,
        8: 15, 9: 15, 10: 15, 11: 14, 12: 15,
    }
    for hc in range(14, 24):
        sh.hidden_cols.add(hc)
    sh.row_heights = {1: 30, 2: 34, 4: 22, 14: 24, 21: 38, 22: 40, 24: 24, 25: 34}

    sh.set_str(1, 1, "第二页：按单轮总数据量 (MB) 预测「无节流满速突发、搬完即停」耗时（支持 VOLv1 双向导入/导出）", 1)
    sh.merge("A1:L1")
    sh.set_str(
        2, 1,
        "用法：① 往第 22 行「导入数据量串」粘贴 VOLv1|... 即可自动填满顶部参数与下方 64×4 MB 格（清空则归零），也可手改任意格；"
        "② 按满速突发搬完即停闭式公式直接算出 32 核平均耗时与端到端耗时（与 volv1_burst_verify 实机误差 <1%）；③ 第 21 行实时导出 VOLv1 串，可发给 AI 直接上卡测满速突发或粘到第三页对比理想均匀解。",
        2,
    )
    sh.merge("A2:L2")

    mb_vals = make_dispatcher_v2_mb()
    default_vol_str = make_vol_str(mb_vals)
    t_bw_floor_c, w_pen_us_c, t_avg_c, t_span_c, core_tb_c, core_loss_c, aiv_durs_c = solve_volume_burst(mb_vals)

    tot_hr_mb = sum(v[0] for v in mb_vals.values())
    tot_hw_mb = sum(v[1] for v in mb_vals.values())
    tot_lr_mb = sum(v[2] for v in mb_vals.values())
    tot_lw_mb = sum(v[3] for v in mb_vals.values())
    hbm_ceil_c = 3550.0 if tot_hw_mb > 0 else 4151.4
    tflops_c = 507.34 / t_span_c * 1000.0
    neff_equiv_c = 32.0 * 590.0 / t_avg_c
    interfered_cnt_c = sum(1 for x in core_loss_c if x > 0.1)

    def parse_top_b(key: str, default_expr: str, scale: str = "") -> str:
        k = f"|{key}="
        klen = len(k)
        inner = f'VALUE(MID($U$22,FIND("{k}",$U$22)+{klen},FIND("|",$U$22,FIND("{k}",$U$22)+{klen})-FIND("{k}",$U$22)-{klen})){scale}'
        return f'=IF($U$22="",{default_expr},IFERROR({inner},{default_expr}))'

    # Left top: Operator & System Params (A4:E13)
    sh.set_str(4, 1, "一、算子与系统输入参数（随第 22 行导入自动填，也可手改）", 3)
    sh.merge("A4:E4")
    top_rows = [
        (5,  "理想 32 核纯算耗时 T_ideal (us)",        parse_top_b("Ti", "590"),       6, 590.0, "无 AIV 干扰满速计算耗时（支持导入 Ti=）"),
        (6,  "单 AIC 满载读需求 R_AIC_peak (GB/s)",    parse_top_b("Rp", "145.3"),     6, 145.3, "865 TFLOPS 喂数读带宽（支持导入 Rp=）"),
        (7,  "单轮总计算量 Total_FLOPs (GFLOPs)",      None,                           20, 507.34, "56 blocks=1064 tiles"),
        (8,  "单轮总 Tile 数",                         None,                           7, 1064,  "用于估算每核动态领片数"),
        (9,  "AIC 自身 L2 读未命中率 L2_miss_rate",    parse_top_b("Lm", "0", "/100"), 8, 0.0,   "Hot-L2=0%；msprof: 2专家6%/3专家15%/7专家21%"),
        (10, "HBM 写背压额外耗时 (自动, us)",          "=0.07*I6/(D18/1000)",          9, round(w_pen_us_c, 2), "按全片 HBM 写总数据量自动算出 (0.07×MB/3.55)"),
        (11, "调度/尾差空泡 T_bubble (us)",            parse_top_b("Tb", "15"),        6, 15.0,  "零原子SPSC默认15；32核平均看 I12 (不含Tb)"),
        (12, "Pool G 后通信/Reduce 尾巴 T_tail (us)",  parse_top_b("Tt", "0"),         6, 0.0,   "纯 G 填 0，EP32≈70 / 跨Pod EP64≈36"),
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
    sh.set_str(13, 1, "单核免费 BIU 读余量 (MB/us)", 16)
    sh.merge("A13:B13")
    sh.set_formula(13, 3, "=(C17-C6)/1000", 10, 0.0195)
    sh.set_str(13, 4, "=(164.8-145.3)/1000，突发期间每 us 免费额度", 16)
    sh.merge("D13:E13")

    # Left bottom: Burst Hardware Constants (A14:E19)
    sh.set_str(14, 1, "二、950DT 满速突发实测带宽常数 (GB/s)", 3)
    sh.merge("A14:B14")
    sh.set_str(14, 3, "HBM / 读", 4)
    sh.set_str(14, 4, "L2 / 写", 4)
    sh.set_str(14, 5, "与 AIC 并发时的实机满速突发速率", 4)
    hw_consts = [
        (15, "单 AIV 并发突发读 (HBM / L2)",   80.0,  110.0, "C15=单AIV读HBM, D15=单AIV读L2"),
        (16, "双 AIV 同核并发读 (HBM / L2)",  125.5,  134.8, "C16=2AIV读HBM, D16=2AIV读L2"),
        (17, "单 Mix Core BIU 口宽 (读 / 写)", 164.8,  189.7, "BIU 读写总上限"),
        (18, "全片 HBM 天花板 (纯读 / 混合)", 4151.4, 3550.0, "C=纯读 / D=读写混合"),
        (19, "单 AIV 并发突发写 (HBM / L2)",  120.0,  125.0, "C19=单AIV写HBM, D19=单AIV写L2"),
    ]
    for r, lbl, c_v, d_v, note in hw_consts:
        sh.set_str(r, 1, lbl, 16)
        sh.merge(f"A{r}:B{r}")
        sh.set_num(r, 3, c_v, 6)
        sh.set_num(r, 4, d_v, 6)
        sh.set_str(r, 5, note, 16)

    # Right top: Burst Result Dashboard (G4:L19) -- data rows 26..89
    sh.set_str(4, 7, "三、满速突发闭式预测仪表盘（公式区，勿手动改写）", 3)
    sh.merge("G4:L4")
    f_bw_floor = "=MAX(MAX(H26:H89),(I5+I6)/I7*1000,SUM(P26:P89)/5264.8*1000,SUM(Q26:Q89)/5298.0*1000)"
    dash = [
        (5,  "全片 HBM 读总数据量 (MB)",               "=SUM(N26:N89)", 9, round(tot_hr_mb, 2), "64 AIV 有效 HBM 读总量"),
        (6,  "全片 HBM 写总数据量 (MB)",               "=SUM(O26:O89)", 9, round(tot_hw_mb, 2), "64 AIV 有效 HBM 写总量"),
        (7,  "当前适用 HBM 带宽天花板 (GB/s)",         "=IF(I6>0,D18,C18)", 9, hbm_ceil_c, "有写流量取混合上限，纯读取纯读上限"),
        (8,  "全片 L2 读 / 写总数据量 (MB)",           "=SUM(P26:P89)", 9, round(tot_lr_mb, 2), '="L2写="&ROUND(SUM(Q26:Q89),1)&" MB"'),
        (9,  "最长单核突发持续时长 max(t_burst) (us)", "=MAX(H26:H89)", 9, round(max(core_tb_c), 1), '="搬运下限="&ROUND(MAX(H26:H89,(I5+I6)/I7*1000),1)&" us"'),
        (10, "产生突发抢口的 Mix Core 数",             '=COUNTIF(I26:I89,">0.1")', 11, interfered_cnt_c, '=32-I10&" 个干净/零损耗核"'),
        (11, "★ 32 核平均突发净损耗 (us)",             "=SUM(I26:I89)/32+C10", 19, round(sum(core_loss_c) / 32.0 + w_pen_us_c, 2), "突发抢口损失 + HBM 写背压"),
        (12, "★ 满速突发 32 核平均耗时 (us, 不含Tb)",  f"=MAX({f_bw_floor[1:]},C5+I11)", 18, round(t_avg_c, 1), "直接对标实机 32-AIC mean_span"),
        (13, "★ 满速突发 Pool G 端到端耗时 T_burst (us)", "=I12+C11", 18, round(t_span_c, 1), "直接对标实机 trace global_span"),
        (14, "突发等效满速核数 N_eff_burst",           "=32*C5/I12", 10, round(neff_equiv_c, 2), "满分 32.00 核"),
        (15, "全片总 AIV 读数据量 (MB)",               "=SUM(N26:N89)+SUM(P26:P89)", 9, round(tot_hr_mb + tot_lr_mb, 1), "HBM 读 + L2 读合计"),
        (16, "满速突发 Pool G 等效算力 (TFLOPS)",      "=C7/I13*1000", 18, round(tflops_c, 1), "950DT FP8 峰值 865 TFLOPS"),
        (17, "★★ 满速突发系统端到端耗时 T_system (us)","=I13+C12", 13, round(t_span_c, 1), "T_burst + Pool G 后通信/Reduce 尾巴"),
        (18, "对比：无 AIV 理想下界 (us)",             "=C5+C11+C12", 9, 605.0, "T_ideal + T_bubble + T_tail"),
        (19, "相比无 AIV 基线突发净增量 (us)",         "=I17-I18", 9, round(t_span_c - 605.0, 1), "与第三页理想均匀解对比即平滑优化空间"),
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

    # Row 21: Export VOLv1 string
    sh.set_str(21, 1, "导出数据量串\n(VOLv1 发AI实测)", 22)
    sh.merge("A21:B21")
    f_export_vol = (
        '="VOLv1|Ti="&ROUND(C5,1)&"|Rp="&ROUND(C6,1)&"|Lm="&ROUND(C9*100,1)'
        '&"|Tb="&ROUND(C11,1)&"|Tt="&ROUND(C12,1)'
        '&"|AIV="&IF(S89="","NONE",LEFT(S89,LEN(S89)-1))'
    )
    sh.set_formula(21, 3, f_export_vol, 23, default_vol_str)
    sh.merge("C21:L21")

    # Row 22: Import VOLv1 string
    sh.set_str(22, 1, "导入数据量串\n(粘贴VOLv1自动填)", 24)
    sh.merge("A22:B22")
    sh.set_str(22, 3, default_vol_str, 25)
    sh.merge("C22:L22")

    norm_t22 = default_vol_str.replace("|AIV=", "|AIV=;") + ";"
    norm_u22 = "|" + default_vol_str + "|"
    sh.set_formula(22, 20, '=IF(LEN(TRIM(C22))=0,"",SUBSTITUTE(TRIM(C22),"|AIV=","|AIV=;")&";")', 0, norm_t22)
    sh.set_formula(22, 21, '=IF(LEN(TRIM(C22))=0,"","|"&TRIM(C22)&"|")', 0, norm_u22)

    sh.set_str(
        24, 1,
        "四、32 个 Mix Core × 64 个 AIV 单轮总数据量表 (MB)（默认导入 dispatcher-v2；粘贴 VOLv1 自动刷新，右侧为满速突发持续时间与单核损失）",
        3,
    )
    sh.merge("A24:L24")

    headers = [
        "Mix Core\nID",
        "物理半区",
        "AIV\n编号",
        "HBM 读总量\n(MB)",
        "HBM 写总量\n(MB)",
        "L2 读总量\n(MB)",
        "L2 写总量\n(MB)",
        "本核突发时长\nt_burst (us)",
        "本核 AIC 损失\nloss_c (us)",
        "本核等效速度\ns_burst",
        "突发预计领片\n(tiles)",
        "单 AIV 突发时长\nt_aiv (us)",
    ]
    for idx, h in enumerate(headers, start=1):
        sh.set_str(25, idx, h, 4)
    for idx, h in enumerate(["cl_hr", "cl_hw", "cl_lr", "cl_lw", "tok_v", "acc_v", "imp_tok", "imp_hdr"], start=14):
        sh.set_str(25, idx, h, 4)

    acc_vol = ""
    s_burst_list = [max(0.0, 1.0 - loss / t_avg_c) for loss in core_loss_c]
    s_burst_sum = sum(s_burst_list)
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
            v0, v1, v2, v3 = mb_vals[(core, sub)]

            key = f";{core}.{sub}:"
            klen = len(key)
            f_imp = (
                f'=IF($T$22="","",IFERROR('
                f'MID($T$22,FIND("{key}",$T$22)+{klen},'
                f'FIND(";",$T$22,FIND("{key}",$T$22)+{klen})-FIND("{key}",$T$22)-{klen}),""))'
            )
            imp_cached = f"{round(v0,2):g},{round(v1,2):g},{round(v2,2):g},{round(v3,2):g}" if (v0 + v1 + v2 + v3) > 0 else ""
            sh.set_formula(r, 20, f_imp, 0, imp_cached)

            for ch_idx, (col_c, val_c) in enumerate(((4, v0), (5, v1), (6, v2), (7, v3))):
                pos = 1 + ch_idx * 40
                f_ch = f'=IF(T{r}="",0,IFERROR(VALUE(TRIM(MID(SUBSTITUTE(T{r},",",REPT(" ",40)),{pos},40))),0))'
                sh.set_formula(r, col_c, f_ch, 20, val_c)

            sh.set_formula(r, 14, f"=MAX(0,D{r})", 9, v0)
            sh.set_formula(r, 15, f"=MAX(0,E{r})", 9, v1)
            sh.set_formula(r, 16, f"=MAX(0,F{r})", 9, v2)
            sh.set_formula(r, 17, f"=MAX(0,G{r})", 9, v3)

            # L{r}: single-AIV burst duration (us)
            f_taiv = f"=MAX(N{r}/$C$15+P{r}/$D$15,O{r}/$C$19+Q{r}/$D$19)*1000"
            sh.set_formula(r, 12, f_taiv, 9, round(aiv_durs_c[(core, sub)], 1))

            f_tok = (
                f'=IF(N{r}+O{r}+P{r}+Q{r}=0,"",'
                f'"{core}.{sub}:"&ROUND(N{r},2)&","&ROUND(O{r},2)&","&ROUND(P{r},2)&","&ROUND(Q{r},2)&";")'
            )
            tok_vc = f"{core}.{sub}:{round(v0,2):g},{round(v1,2):g},{round(v2,2):g},{round(v3,2):g};" if (v0 + v1 + v2 + v3) > 0 else ""
            acc_vol += tok_vc
            sh.set_formula(r, 18, f_tok, 0, tok_vc)
            sh.set_formula(r, 19, "=R26" if r == 26 else f"=S{r-1}&R{r}", 0, acc_vol)

        # H: per-core burst duration (us)
        f_tb = (
            f"=MAX(L{r0},L{r1},"
            f"((N{r0}+N{r1})/$C$16+(P{r0}+P{r1})/$D$16)*1000,"
            f"(O{r0}+O{r1}+Q{r0}+Q{r1})/$D$17*1000)"
        )
        sh.set_formula(r0, 8, f_tb, 9, round(core_tb_c[core], 1))
        sh.merge(f"H{r0}:H{r1}")

        # I: per-core AIC lost time (us)
        f_loss = f"=MAX(0,(N{r0}+N{r1}+P{r0}+P{r1})-$C$13*H{r0})/($C$6/1000)"
        sh.set_formula(r0, 9, f_loss, 9, round(core_loss_c[core], 1))
        sh.merge(f"I{r0}:I{r1}")

        # J: equivalent core speed factor over T_avg
        sh.set_formula(r0, 10, f"=MAX(0,1-I{r0}/$I$12)", 10, round(s_burst_list[core], 4))
        sh.merge(f"J{r0}:J{r1}")

        # K: dynamic tiles
        sh.set_formula(r0, 11, f"=$C$8*J{r0}/SUM($J$26:$J$89)", 9, round(1064.0 * s_burst_list[core] / s_burst_sum, 1))
        sh.merge(f"K{r0}:K{r1}")

    sh.set_str(90, 1, "合计 / 均值", 15)
    sh.merge("A90:C90")
    sh.set_formula(90, 4, "=SUM(N26:N89)", 18, round(tot_hr_mb, 1))
    sh.set_formula(90, 5, "=SUM(O26:O89)", 18, round(tot_hw_mb, 1))
    sh.set_formula(90, 6, "=SUM(P26:P89)", 18, round(tot_lr_mb, 1))
    sh.set_formula(90, 7, "=SUM(Q26:Q89)", 18, round(tot_lw_mb, 1))
    sh.set_formula(90, 8, "=MAX(H26:H89)", 18, round(max(core_tb_c), 1))
    sh.set_formula(90, 9, "=SUM(I26:I89)/32", 18, round(sum(core_loss_c) / 32.0, 1))
    sh.set_formula(90, 10, "=SUM(J26:J89)", 19, round(s_burst_sum, 2))
    sh.set_formula(90, 11, "=SUM(K26:K89)", 18, 1064.0)
    sh.set_formula(90, 12, "=MAX(L26:L89)", 18, round(max(aiv_durs_c.values()), 1))

    sh.add_cf_lt_zero("D26:G89", dxf_id=0, priority=10)
    sh.add_ge_zero_warning("D26:G89")
    return sh


def build_sheet3_volume_smooth() -> Sheet:
    """Sheet 3: Fill each AIV's total single-epoch data volume (MB) with VOLv1 paste-to-auto-fill + 16-step bisection solver -> T* & CFGv1 export!"""
    sh = Sheet("按数据量_理想均匀(MB)")
    sh.col_widths = {
        1: 11, 2: 11, 3: 9,
        4: 15, 5: 15, 6: 13, 7: 13,
        8: 16, 9: 16, 10: 13, 11: 13, 12: 16,
    }
    # Hidden cols: N..U (14..21) + 16 bisection cols V..AK (22..37) + AL..AO (38..41)
    for hc in range(14, 42):
        sh.hidden_cols.add(hc)
    sh.row_heights = {1: 30, 2: 34, 4: 22, 14: 24, 21: 36, 22: 36, 23: 38, 25: 24, 26: 34}

    sh.set_str(1, 1, "第三页：按单轮总数据量 (MB) 联立自洽方程求「理想均匀限速」最优耗时 T*（支持 VOLv1 双向导入/导出 + 导出最优 CFGv1 串）", 1)
    sh.merge("A1:L1")
    sh.set_str(
        2, 1,
        "用法：① 往第 23 行「导入数据量串」粘贴 VOLv1|... 即可自动填满顶部参数与下方 64×4 MB 格（清空则归零），也可直接手改任意浅蓝格；"
        "② 内置 16 步二分法实时解出最优耗时 T*（残差 <0.1 us）；③ 第 21 行自动导出最优限速 CFGv1 串（贴回第一页或发 AI 上卡验证），第 22 行导出 VOLv1 方便存档复用。",
        2,
    )
    sh.merge("A2:L2")

    mb_vals = make_dispatcher_v2_mb()
    default_vol_str = make_vol_str(mb_vals)
    t_bw_floor_c, trace = solve_volume_bisection(mb_vals, steps=16)
    lo_f, hi_f, t_star_c, k_hbm_c, n_eff_c, wp_c, f_val_c, s_list_c = trace[-1]

    tot_hr_mb = sum(v[0] for v in mb_vals.values())
    tot_hw_mb = sum(v[1] for v in mb_vals.values())
    tot_lr_mb = sum(v[2] for v in mb_vals.values())
    tot_lw_mb = sum(v[3] for v in mb_vals.values())
    hbm_ceil_c = 3550.0 if tot_hw_mb > 0 else 4151.4
    min_s_c = min(s_list_c)
    tflops_c = 507.34 / t_star_c * 1000.0
    interfered_cnt_c = sum(1 for s in s_list_c if s < 0.999)
    cfg_opt_str, _ = make_solved_cfg_str(mb_vals, t_star_c, wp_c)

    def parse_top_num2(key: str, default_expr: str, scale: str = "") -> str:
        k = f"|{key}="
        klen = len(k)
        inner = f'VALUE(MID($AM$23,FIND("{k}",$AM$23)+{klen},FIND("|",$AM$23,FIND("{k}",$AM$23)+{klen})-FIND("{k}",$AM$23)-{klen})){scale}'
        return f'=IF($AM$23="",{default_expr},IFERROR({inner},{default_expr}))'

    # Left top: Operator & System Params (A4:E13)
    sh.set_str(4, 1, "一、算子与系统输入参数（随第 23 行导入自动填，也可手改）", 3)
    sh.merge("A4:E4")
    params_a = [
        (5,  "理想 32 核纯算耗时 T_ideal (us)",        parse_top_num2("Ti", "590"),       6, 590.0, "无 AIV 干扰满速计算耗时（支持导入 Ti=）"),
        (6,  "单 AIC 满载读需求 R_AIC_peak (GB/s)",    parse_top_num2("Rp", "145.3"),     6, 145.3, "865 TFLOPS 喂数读带宽（支持导入 Rp=）"),
        (7,  "单轮总计算量 Total_FLOPs (GFLOPs)",      None,                              20, 507.34, "56 blocks=1064 tiles"),
        (8,  "单轮总 Tile 数",                         None,                              7, 1064,  "用于估算每核最优领片数"),
        (9,  "AIC 自身 L2 读未命中率 L2_miss_rate",    parse_top_num2("Lm", "0", "/100"), 8, 0.0,   "Hot-L2=0%；msprof: 2专家6%/3专家15%/7专家21%"),
        (11, "调度/等待空泡 T_bubble (us)",            parse_top_num2("Tb", "15"),        6, 15.0,  "零原子SPSC最优下界默认15；5池冷启动可填40~50"),
        (12, "Pool G 后通信/Reduce 尾巴 T_tail (us)",  parse_top_num2("Tt", "0"),         6, 0.0,   "纯 G 填 0，EP32≈70 / 跨Pod EP64≈36"),
    ]
    for r, lbl, fml, st, val, note in params_a:
        sh.set_str(r, 1, lbl, 16)
        sh.merge(f"A{r}:B{r}")
        if fml is None:
            sh.set_num(r, 3, val, st)
        else:
            sh.set_formula(r, 3, fml, st, val)
        sh.set_str(r, 4, note, 16)
        sh.merge(f"D{r}:E{r}")
    sh.set_str(10, 1, "最优解处写背压 Wp(T*) (自动解出)", 16)
    sh.merge("A10:B10")
    sh.set_formula(10, 3, "=AK23", 12, wp_c)
    sh.set_str(10, 4, "联立方程在 T* 处自动算出的写背压", 16)
    sh.merge("D10:E10")

    sh.set_str(13, 1, "方程求解器状态（16 步二分法）", 16)
    sh.merge("A13:B13")
    sh.set_formula(13, 3, '=IF(ABS(AK24-AK20)<0.2,"已精确收敛","受搬运下限钳制")', 21, "已精确收敛")
    sh.set_formula(13, 4, '="残差="&ROUND(ABS(AK24-AK20),2)&" us，区间宽="&ROUND(AK19-AK18,2)&" us"', 16, f"残差={abs(f_val_c-t_star_c):.2f} us，区间宽={hi_f-lo_f:.2f} us")
    sh.merge("D13:E13")

    # Left bottom: Hardware bounds (A14:E19)
    sh.set_str(14, 1, "二、950DT 硬件上限常数 (GB/s)", 3)
    sh.merge("A14:B14")
    sh.set_str(14, 3, "读上限", 4)
    sh.set_str(14, 4, "写上限", 4)
    sh.set_str(14, 5, "用于校验物理搬运时间下限", 4)
    hw_consts = [
        (15, "单 AIV 绕过 L2 (HBM)",  120.5, 180.0, "决定单 AIV HBM 搬运最短耗时"),
        (16, "单 AIV 命中 L2",        147.1, 189.0, "决定单 AIV L2/总搬运最短耗时"),
        (17, "单 Mix Core BIU 口宽",  164.8, 189.7, "决定单 BIU 共享读/写天花板"),
        (18, "全片 32 核 HBM 上限",   4151.4, 3550.0, "C=纯读 / D=读写混合"),
        (19, "全片 32 核 L2 上限",    5264.8, 5298.0, "全片 L2 读/写天花板"),
    ]
    for r, lbl, r_lim, w_lim, note in hw_consts:
        sh.set_str(r, 1, lbl, 16)
        sh.merge(f"A{r}:B{r}")
        sh.set_num(r, 3, r_lim, 6)
        sh.set_num(r, 4, w_lim, 6)
        sh.set_str(r, 5, note, 16)

    # Right top: Result Dashboard (G4:L19) -- data rows on Sheet 2 are 27..90!
    sh.set_str(4, 7, "三、自洽方程精确求解结果仪表盘（公式区，勿手动改写）", 3)
    sh.merge("G4:L4")
    f_bw_floor = (
        "=MAX(MAX(R27:R90),MAX(S27:S90),"
        "(I5+I6)/I7*1000,"
        "SUM(P27:P90)/C19*1000,SUM(Q27:Q90)/D19*1000)"
    )
    dash = [
        (5,  "全片 HBM 读总数据量 (MB)",               "=SUM(N27:N90)", 9, round(tot_hr_mb, 2), '="最优均速="&ROUND(I5/I13*1000,1)&" GB/s"'),
        (6,  "全片 HBM 写总数据量 (MB)",               "=SUM(O27:O90)", 9, round(tot_hw_mb, 2), '="最优均速="&ROUND(I6/I13*1000,1)&" GB/s"'),
        (7,  "当前适用 HBM 带宽天花板 (GB/s)",         "=IF(I6>0,D18,C18)", 9, hbm_ceil_c, "有写流量取混合上限，纯读取纯读上限"),
        (8,  "最优解处 HBM 缩放系数 k_hbm(T*)",        "=AK21", 10, round(k_hbm_c, 2), '=IF(I8<1,"注意：最优均速仍撞 HBM 天花板！","HBM 充裕，未撞顶")'),
        (9,  "纯数据搬运物理时间下限 T_bw_floor (us)", f_bw_floor, 9, round(t_bw_floor_c, 1), "单AIV / 单BIU / 全片HBM&L2 搬完数据最短时间"),
        (10, "最优解下受扰 Mix Core 数 / 干净核数",    '=COUNTIF(J27:J90,"<0.999")', 11, interfered_cnt_c, '=32-I10&" 个干净 AIC 满速抢片"'),
        (11, "★ 最优解等效满速 AIC 核数 N_eff(T*)",    "=AK22", 19, round(n_eff_c, 2), "满分 32.00 核"),
        (12, "最慢单核速度系数 min(s_i*)",             "=MIN(J27:J90)", 10, round(min_s_c, 2), "若静态均分时的最慢核系数"),
        (13, "★ 方程精确解：最优 Pool G 耗时 T_G* (us)","=AK20", 18, round(t_star_c, 1), '=IF(I13<=I9+0.3,"瓶颈在 AIV/HBM 搬运下限","瓶颈在 AIC 算力与 BIU 读争用")'),
        (14, "最优解处全片 L2 读 / 写均速 (GB/s)",     "=SUM(I27:I90)*(1-C9)+SUM(P27:P90)/I13*1000", 9, round(sum(s * 145.3 for s in s_list_c) + tot_lr_mb / t_star_c * 1000.0, 1), '="L2写="&ROUND(SUM(Q27:Q90)/I13*1000,1)&" GB/s"'),
        (15, "全片总 AIV 读数据量 / 最优总读均速",     "=SUM(N27:N90)+SUM(P27:P90)", 9, round(tot_hr_mb + tot_lr_mb, 1), '="MB，摊平后总读均速="&ROUND(I15/I13*1000,1)&" GB/s"'),
        (16, "最优解 Pool G 等效算力 (TFLOPS)",        "=C7/I13*1000", 18, round(tflops_c, 1), "950DT FP8 峰值 865 TFLOPS"),
        (17, "★★ 全局理论最优端到端耗时 T_system* (us)","=I13+C12", 13, round(t_star_c, 1), "T_G* + Pool G 后通信/Reduce 尾巴"),
        (18, "对比：无 AIV 理想下界 (us)",             "=C5+C11+C12", 9, 605.0, "T_ideal + T_bubble + T_tail"),
        (19, "均匀平滑后的理论 BIU 净损耗 (us)",       "=I17-I18", 9, round(t_star_c - 605.0, 1), "所有读写均匀摊平后不可避免的最小损耗"),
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

    # Row 21: Export solved optimal CFGv1 string (GB/s -> paste to Sheet 1 C22 or send to AI!)
    sh.set_str(21, 1, "导出最优限速串\n(CFGv1, GB/s)", 22)
    sh.merge("A21:B21")
    f_export_cfg = (
        '="CFGv1|Ti="&ROUND(C5,1)&"|Rp="&ROUND(C6,1)&"|Lm="&ROUND(C9*100,1)'
        '&"|Wp="&ROUND(C10*100,1)&"|Tb="&ROUND(C11,1)&"|Tt="&ROUND(C12,1)'
        '&"|M=D|AIV="&IF(U90="","NONE",LEFT(U90,LEN(U90)-1))'
    )
    sh.set_formula(21, 3, f_export_cfg, 23, cfg_opt_str)
    sh.merge("C21:L21")

    # Row 22: Export raw MB volume string (VOLv1 -> save / share / re-import!)
    sh.set_str(22, 1, "导出数据量串\n(VOLv1, MB)", 22)
    sh.merge("A22:B22")
    f_export_vol = (
        '="VOLv1|Ti="&ROUND(C5,1)&"|Rp="&ROUND(C6,1)&"|Lm="&ROUND(C9*100,1)'
        '&"|Tb="&ROUND(C11,1)&"|Tt="&ROUND(C12,1)'
        '&"|AIV="&IF(AO90="","NONE",LEFT(AO90,LEN(AO90)-1))'
    )
    sh.set_formula(22, 3, f_export_vol, 23, default_vol_str)
    sh.merge("C22:L22")

    # Row 23: Paste-to-Auto-Fill Import Volume String Bar (VOLv1 -> auto-fills D27:G90 + top params!)
    sh.set_str(23, 1, "导入数据量串\n(粘贴VOLv1自动填)", 24)
    sh.merge("A23:B23")
    sh.set_str(23, 3, default_vol_str, 25)
    sh.merge("C23:L23")

    # Hidden normalizers on Row 23: AL23 (col 38) & AM23 (col 39)
    norm_al23 = default_vol_str.replace("|AIV=", "|AIV=;") + ";"
    norm_am23 = "|" + default_vol_str + "|"
    sh.set_formula(23, 38, '=IF(LEN(TRIM(C23))=0,"",SUBSTITUTE(TRIM(C23),"|AIV=","|AIV=;")&";")', 0, norm_al23)
    sh.set_formula(23, 39, '=IF(LEN(TRIM(C23))=0,"","|"&TRIM(C23)&"|")', 0, norm_am23)

    # Bottom table: Row 25 Section Header, Row 26 Column Headers, Rows 27..90 = 64 AIVs, Row 91 Summary
    sh.set_str(
        25, 1,
        "四、32 个 Mix Core × 64 个 AIV 单轮总数据量表 (MB)（默认已通过第 23 行导入 dispatcher-v2 精确数据量；粘贴新串自动刷新，也可手改任意格）",
        3,
    )
    sh.merge("A25:L25")

    headers = [
        "Mix Core\nID",
        "物理半区",
        "AIV\n编号",
        "HBM 读总量\n(MB)",
        "HBM 写总量\n(MB)",
        "L2 读总量\n(MB)",
        "L2 写总量\n(MB)",
        "本核最优均速读\nR_AIV* (GB/s)",
        "同核 AIC 剩余读\nR_AIC* (GB/s)",
        "最优单核速度\ns_i* (0~1)",
        "最优动态领片\n(tiles)",
        "单 AIV 读限速目标\n(GB/s)",
    ]
    for idx, h in enumerate(headers, start=1):
        sh.set_str(26, idx, h, 4)
    for idx, h in enumerate(["cl_hr", "cl_hw", "cl_lr", "cl_lw", "t_aiv", "t_biu", "tok_c", "acc_c"], start=14):
        sh.set_str(26, idx, h, 4)
    for idx, h in enumerate(["imp_tok", "imp_hdr", "tok_v", "acc_v"], start=38):
        sh.set_str(26, idx, h, 4)

    # Build 16 hidden bisection columns V..AK (cols 22..37)
    for step_idx in range(16):
        col = 22 + step_idx
        cl = col_letter(col)
        lo_v, hi_v, mid_v, kh_v, ne_v, wp_v, fv_v, s_step = trace[step_idx]
        if step_idx == 0:
            sh.set_formula(18, col, "=MAX($C$5+$C$11,$I$9)", 9, round(lo_v, 3))
            sh.set_formula(19, col, f"=MAX({cl}18*4,4000)", 9, round(hi_v, 3))
        else:
            pcl = col_letter(col - 1)
            sh.set_formula(18, col, f"=IF({pcl}24>{pcl}20,{pcl}20,{pcl}18)", 9, round(lo_v, 3))
            sh.set_formula(19, col, f"=IF({pcl}24>{pcl}20,{pcl}19,{pcl}20)", 9, round(hi_v, 3))
        sh.set_formula(20, col, f"=({cl}18+{cl}19)/2", 9, round(mid_v, 3))
        sh.set_formula(
            21, col,
            f"=IF(($I$5+$I$6)/{cl}20*1000+32*$C$6*$C$9<=$I$7,1,$I$7/(($I$5+$I$6)/{cl}20*1000+32*$C$6*$C$9))",
            10, round(kh_v, 4),
        )
        sh.set_formula(22, col, f"=SUM({cl}27:{cl}89)", 10, round(ne_v, 4))
        sh.set_formula(23, col, f"=ROUND(0.07*($I$6/{cl}20*1000)/$D$18,4)", 12, wp_v)
        sh.set_formula(24, col, f"=IF({cl}22>0,$C$5*(32/{cl}22)*(1+{cl}23)+$C$11,99999)", 9, round(fv_v, 3))

        for core in range(32):
            r0 = 27 + core * 2
            r1 = r0 + 1
            f_sc = (
                f"=MAX(0,MIN($C$6,$C$17-MIN($C$17,"
                f"(($N{r0}+$N{r1})*{cl}$21+$P{r0}+$P{r1})/{cl}$20*1000)))/$C$6"
            )
            sh.set_formula(r0, col, f_sc, 10, round(s_step[core], 4))

    # Build 64 AIV rows (27..90)
    acc_cfg = ""
    acc_vol = ""
    core_r_final = []
    core_aic_final = []
    for core in range(32):
        r0 = 27 + core * 2
        r1 = r0 + 1
        die = "Die 0 (上)" if core < 16 else "Die 1 (下)"
        sh.set_num(r0, 1, core, 17)
        sh.merge(f"A{r0}:A{r1}")
        sh.set_str(r0, 2, die, 17)
        sh.merge(f"B{r0}:B{r1}")

        v_pair = (mb_vals[(core, 0)], mb_vals[(core, 1)])
        for sub, r in ((0, r0), (1, r1)):
            sh.set_str(r, 3, f"AIV{sub}", 21)
            v0, v1, v2, v3 = v_pair[sub]

            # Hidden AL (col 38): extract exact MB payload "v0,v1,v2,v3" for ";{core}.{sub}:"
            key = f";{core}.{sub}:"
            klen = len(key)
            f_imp = (
                f'=IF($AL$23="","",IFERROR('
                f'MID($AL$23,FIND("{key}",$AL$23)+{klen},'
                f'FIND(";",$AL$23,FIND("{key}",$AL$23)+{klen})-FIND("{key}",$AL$23)-{klen}),""))'
            )
            imp_cached = f"{round(v0,2):g},{round(v1,2):g},{round(v2,2):g},{round(v3,2):g}" if (v0 + v1 + v2 + v3) > 0 else ""
            sh.set_formula(r, 38, f_imp, 0, imp_cached)

            # D..G: auto-filled from AL{r} using pure Excel 2007+ string formulas
            for ch_idx, (col_c, val_c) in enumerate(((4, v0), (5, v1), (6, v2), (7, v3))):
                pos = 1 + ch_idx * 40
                f_ch = f'=IF(AL{r}="",0,IFERROR(VALUE(TRIM(MID(SUBSTITUTE(AL{r},",",REPT(" ",40)),{pos},40))),0))'
                sh.set_formula(r, col_c, f_ch, 20, val_c)

            # Column L (per-AIV): optimal smoothed read rate target = (N*k_hbm + P) / T* * 1000
            sh.set_formula(r, 12, f"=(N{r}*$I$8+P{r})/$I$13*1000", 9, round((v0 * k_hbm_c + v2) / t_star_c * 1000.0, 1))

            # Hidden clamped MB (N..Q)
            sh.set_formula(r, 14, f"=MAX(0,D{r})", 9, v0)
            sh.set_formula(r, 15, f"=MAX(0,E{r})", 9, v1)
            sh.set_formula(r, 16, f"=MAX(0,F{r})", 9, v2)
            sh.set_formula(r, 17, f"=MAX(0,G{r})", 9, v3)

            # Hidden R: single-AIV physical time floor (us)
            f_taiv = f"=MAX(N{r}/$C$15,O{r}/$D$15,P{r}/$C$16,Q{r}/$D$16,(N{r}+P{r})/$C$16,(O{r}+Q{r})/$D$16)*1000"
            taiv_c = max(v0 / 120.5, v1 / 180.0, v2 / 147.1, v3 / 189.0, (v0 + v2) / 147.1, (v1 + v3) / 189.0) * 1000.0
            sh.set_formula(r, 18, f_taiv, 9, round(taiv_c, 2))

            # Hidden T/U (cols 20, 21): optimal CFGv1 export string at solved T*
            f_tok_c = (
                f'=IF(N{r}+O{r}+P{r}+Q{r}=0,"",'
                f'"{core}.{sub}:"&ROUND(N{r}/$I$13*1000,1)&","&ROUND(O{r}/$I$13*1000,1)&","'
                f'&ROUND(P{r}/$I$13*1000,1)&","&ROUND(Q{r}/$I$13*1000,1)&";")'
            )
            r_t = tuple(round(x / t_star_c * 1000.0, 1) for x in (v0, v1, v2, v3))
            tok_cc = f"{core}.{sub}:{r_t[0]:g},{r_t[1]:g},{r_t[2]:g},{r_t[3]:g};" if sum(r_t) > 0 else ""
            acc_cfg += tok_cc
            sh.set_formula(r, 20, f_tok_c, 0, tok_cc)
            sh.set_formula(r, 21, "=T27" if r == 27 else f"=U{r-1}&T{r}", 0, acc_cfg)

            # Hidden AN/AO (cols 40, 41): VOLv1 MB export string
            f_tok_v = (
                f'=IF(N{r}+O{r}+P{r}+Q{r}=0,"",'
                f'"{core}.{sub}:"&ROUND(N{r},2)&","&ROUND(O{r},2)&","&ROUND(P{r},2)&","&ROUND(Q{r},2)&";")'
            )
            tok_vc = f"{core}.{sub}:{round(v0,2):g},{round(v1,2):g},{round(v2,2):g},{round(v3,2):g};" if (v0 + v1 + v2 + v3) > 0 else ""
            acc_vol += tok_vc
            sh.set_formula(r, 40, f_tok_v, 0, tok_vc)
            sh.set_formula(r, 41, "=AN27" if r == 27 else f"=AO{r-1}&AN{r}", 0, acc_vol)

        # Hidden S on r0: per-MixCore BIU physical time floor (us)
        f_tbiu = f"=MAX((N{r0}+N{r1}+P{r0}+P{r1})/$C$17,(O{r0}+O{r1}+Q{r0}+Q{r1})/$D$17)*1000"
        tbiu_c = max(
            (v_pair[0][0] + v_pair[1][0] + v_pair[0][2] + v_pair[1][2]) / 164.8,
            (v_pair[0][1] + v_pair[1][1] + v_pair[0][3] + v_pair[1][3]) / 189.7,
        ) * 1000.0
        sh.set_formula(r0, 19, f_tbiu, 9, round(tbiu_c, 2))

        # Merged output columns H..K on r0:r1
        r_aiv_c = min(164.8, ((v_pair[0][0] + v_pair[1][0]) * k_hbm_c + v_pair[0][2] + v_pair[1][2]) / t_star_c * 1000.0)
        r_aic_c = max(0.0, min(145.3, 164.8 - r_aiv_c))
        s_c = r_aic_c / 145.3
        core_r_final.append(r_aiv_c)
        core_aic_final.append(r_aic_c)

        sh.set_formula(r0, 8, f"=MIN($C$17,((N{r0}+N{r1})*$I$8+P{r0}+P{r1})/$I$13*1000)", 9, round(r_aiv_c, 1))
        sh.merge(f"H{r0}:H{r1}")

        sh.set_formula(r0, 9, f"=MAX(0,MIN($C$6,$C$17-H{r0}))", 9, round(r_aic_c, 1))
        sh.merge(f"I{r0}:I{r1}")

        sh.set_formula(r0, 10, f"=I{r0}/$C$6", 10, round(s_c, 4))
        sh.merge(f"J{r0}:J{r1}")

        sh.set_formula(r0, 11, f"=$C$8*J{r0}/$I$11", 9, round(1064.0 * s_c / n_eff_c, 1))
        sh.merge(f"K{r0}:K{r1}")

    # Row 91: Summary row
    sh.set_str(91, 1, "合计 (MB / 最优均速)", 15)
    sh.merge("A91:C91")
    sh.set_formula(91, 4, "=SUM(N27:N90)", 18, round(tot_hr_mb, 1))
    sh.set_formula(91, 5, "=SUM(O27:O90)", 18, round(tot_hw_mb, 1))
    sh.set_formula(91, 6, "=SUM(P27:P90)", 18, round(tot_lr_mb, 1))
    sh.set_formula(91, 7, "=SUM(Q27:Q90)", 18, round(tot_lw_mb, 1))
    sh.set_formula(91, 8, "=SUM(H27:H90)", 18, round(sum(core_r_final), 1))
    sh.set_formula(91, 9, "=SUM(I27:I90)", 18, round(sum(core_aic_final), 1))
    sh.set_formula(91, 10, "=SUM(J27:J90)", 19, round(n_eff_c, 2))
    sh.set_formula(91, 11, "=SUM(K27:K90)", 18, 1064.0)
    sh.set_formula(91, 12, "=MAX(L27:L90)", 18, round(max((v[0] * k_hbm_c + v[2]) / t_star_c * 1000.0 for v in mb_vals.values()), 1))

    sh.add_cf_lt_zero("D27:G90", dxf_id=0, priority=10)
    sh.add_ge_zero_warning("D27:G90")
    return sh


def write_xlsx(path: str, sheets: list[Sheet]):
    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.relationships+xml"/>',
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
        out_path = r"D:\ChenBohao\10-MegaMoe\01-Result\Ascend950DT_MegaMoE_BIU_Perf_Model_v8_3Sheets.xlsx"
    elif len(sys.argv) > 1 and sys.argv[1] and not sys.argv[1].startswith("-"):
        out_path = sys.argv[1]
    else:
        out_path = "/users/cbh/.gemini/antigravity-cli/brain/6283d8d8-7e72-4a90-a590-0251f6d134de/scratch/Ascend950DT_MegaMoE_BIU_Perf_Model_v8_3Sheets.xlsx"
    write_xlsx(out_path, [build_sheet1_bandwidth(), build_sheet2_volume_burst(), build_sheet3_volume_smooth()])
    print("GENERATED:", out_path, os.path.getsize(out_path), "bytes")

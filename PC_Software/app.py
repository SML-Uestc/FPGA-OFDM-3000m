# -*- coding: utf-8 -*-
"""3000 m PRBS31 ILA 批量解调。GUI、CLI、逐帧 CSV 与 HTML 共享同一统计口径。"""
from html import escape
import os
import re
import sys
import csv
import math
import time
import traceback
import datetime
import numpy as np

import engine

APP_NAME = "OFDM 批量解调上位机 · PRBS31"
APP_VER = "v1.8.3"
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
DATA_DIR = os.path.normpath(os.path.join(APP_DIR, "..", "MATLAB"))
DEMO_DIR = os.path.join(APP_DIR, "仿真示例")
CAPTURE_RE = re.compile(r"^1M512_3000m_12_23_PRBS31_(\d+)\.csv$", re.IGNORECASE)
C_BG = "#f4f6f9"
C_HEAD = "#1f4e79"
C_ACC = "#0072BD"

CFG_ITEMS = [
    ("adc_avg", "ADC 平均点数", 49, 7),
    ("timing_lo", "定时搜索下界", -150, 7),
    ("timing_hi", "定时搜索上界", 50, 7),
    ("max_frames", "最大物理帧数/文件", 8, 7),
]


# ---------------------------------------------------------------- 工具
def natkey(path):
    b = os.path.basename(path)
    m = re.search(r"_(\d+)\.csv$", b, re.I)
    if m:
        return (0, os.path.dirname(path), int(m.group(1)))
    return (1, path, 0)


def group_id(name):
    """从文件名取组号（..._12.csv -> 12），结果表窄列显示用。"""
    m = re.search(r"_(\d+)\.csv$", os.path.basename(name), re.I)
    return m.group(1) if m else os.path.basename(name)


def collect_files(folder):
    """与 prbs31_batch.m 一致。单独选文件时也允许自定义名称。"""
    return sorted([os.path.join(folder, f) for f in os.listdir(folder)
                   if CAPTURE_RE.fullmatch(f) and os.path.isfile(os.path.join(folder, f))], key=natkey)


def percent(v):
    return "%.6g%%" % (100.0 * v) if finite(v) else "—"


def seq_text(row):
    return "/".join(str(int(q)) if finite(q) else "-" for q in row["seqs"])


def status_text(row):
    if not row.get("ok"):
        return "读取或同步失败"
    if row["post_errors"]:
        return "序列不符" if row["frame_ok"].all() else "不符及拒收"
    if not row["frame_ok"].all():
        return "部分拒收" if row["frame_ok"].any() else "拒收"
    if row["corrected_words"].any():
        return "已纠正"
    return "通过"


def ber_text(s):
    if not s.get("seq_bits_total"):
        return "无可比帧，PRBS31 误码率不可计算"
    return ("PRBS31 载荷误码率  纠错前 %s → 纠错后 %s  ｜ 误码 %d → %d / %d bit  ｜ 帧号覆盖 %d / 65536"
            % (percent(s["seq_ber_before"]), percent(s["seq_ber"]), s["seq_pre_bit_errors"],
               s["seq_post_bit_errors"], s["seq_bits_total"], s["unique_ids"]))


def warnings_for(s):
    warnings = []
    if s.get("is_demo"):
        warnings.append("仿真示例，数据来自 XSim 波形，仅供功能验证。")
    if s["file_errors"]:
        warnings.append("读取或同步失败 %d 个文件，未计入帧统计。" % s["file_errors"])
    if s["omitted_frames"]:
        warnings.append("%d 帧超出单文件帧数上限，未参与统计。可调大最大物理帧数后重跑。" % s["omitted_frames"])
    if s.get("stopped"):
        warnings.append("批量解调已中止，仅统计已处理的 %d 个文件。" % s["n_file"])
    if s["mismatch_files"]:
        warnings.append("%d 个文件校验通过后仍有 PRBS31 误码，请核对发射端版本及帧号初始化。组号 %s"
                        % (len(s["mismatch_files"]), "、".join(group_id(x) for x in s["mismatch_files"][:12])))
    if s.get("rejected_frames"):
        warnings.append("拒收 %d 帧，缺少可信帧号，已从纠错前后 BER 中排除。" % s["rejected_frames"])
    if s["otr_files"]:
        warnings.append("%d 个文件有 ADC 过量程标志，请检查输入幅度。" % s["otr_files"])
    return warnings


def fmt(v, nd=3):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "-"
    if not np.isfinite(f):
        return "-"
    return ("%." + str(nd) + "f") % f


def finite(v):
    try:
        return bool(np.isfinite(float(v)))
    except (TypeError, ValueError):
        return False


_SUP_TRANS = str.maketrans("0123456789-+", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺")


def sci_sup(v, nd=3):
    """把小数写成 7.315×10⁻⁷ 这样的科学计数（上标指数，nd 位小数）。"""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "-"
    if not np.isfinite(x):
        return "-"
    if x <= 0:
        return "0"
    e = int(math.floor(math.log10(x)))
    m = round(x / (10.0 ** e), nd)
    if m >= 10.0:
        m /= 10.0
        e += 1
    return ("%." + str(nd) + "f") % m + "×10" + str(e).translate(_SUP_TRANS)


# ------------------------------------------------------- 四项关键指标卡片
def kpi_cards(s):
    """把汇总里的四项关键指标整理成卡片，GUI 与 HTML 报告共用同一份。

    返回 [(标题, 主数值, 副标题, 是否告警, 主题色), ...]，顺序固定为
        业务净速率 -> 误码率 -> 传输延时 -> 功耗

    固定为双符号 PRBS31 版本。速率按每帧 512 bit 载荷及 656 bit 物理映射计算。
    误码率只计入 CRC 通过且无不可纠码字的帧。帧周期可实测或由帧结构估算。
      功耗     = 供电电压 × 总电流（界面填写；数据里没有电流采样）
    """
    rate, per = s.get("rate_mbps"), s.get("frame_interval_us")
    busy, gap, duty = s.get("frame_busy_us"), s.get("frame_gap_us"), s.get("duty")
    bits = s.get("bits_per_frame") or 0
    duty_txt = fmt(100.0 * duty, 1) if finite(duty) else "—"
    if finite(s.get("net_rate_kbps")):
        # 业务净速率（标称）= 业务字节×8 / 帧周期；首张卡按这个口径显示
        phys = (1000.0 * rate) if finite(rate) else float("nan")
        sub = ("标称，%d B/帧 ｜ 物理层映射速率 %s kbit/s ｜ %d bit/帧 (Ns=%d) ｜ 帧周期 %s μs ｜ 占空比 %s%%"
               % (int(s.get("payload_size") or 0), fmt(phys, 2), bits,
                  int(s.get("ns") or 1), fmt(per, 1), duty_txt))
        cards = [("业务净速率", "%.2f kbit/s" % s["net_rate_kbps"],
                  sub, False, "#0072BD")]
    else:
        sub = ("%d bit/帧 (Ns=%d) ｜ 帧周期 %s μs ｜ 占空比 %s%%"
               % (bits, int(s.get("ns") or 1), fmt(per, 1), duty_txt))
        cards = [("速率（物理层映射）",
                  ("%.4f Mbps" % rate) if finite(rate) else "—",
                  sub, False, "#0072BD")]

    if s.get("accepted_frames") is not None:
        acc, nfr = int(s["accepted_frames"]), int(s["frames"])
        _bb = s.get("seq_ber_before"); _ba = s.get("seq_ber")
        _bb = float("nan") if _bb is None else float(_bb)
        _ba = float("nan") if _ba is None else float(_ba)
        # 主值 = 误码率（纠错后）；帧通过 / 拒收 / 纠错 / 置信上界放副标题
        if finite(_ba):
            _pct = 100.0 * _ba
            main = ("%.3f%%" % _pct) if (_pct == 0 or _pct >= 0.001) else ("%.3g%%" % _pct)
        else:
            main = "—"
        _nb = s.get("seq_bits_total")
        _ne = s.get("seq_post_bit_errors")
        sub = ("通过 %d/%d ｜ 拒收 %d ｜ 纠正 %d 码字" %
               (acc, nfr, s["rejected_frames"], s["corrected_words"]))
        if _nb:
            sub += "\n纠错前 %s ｜ 纠错后 %d/%d bit" % (percent(_bb), _ne, _nb)
            sub += "\n95%% 上界 %s ｜ 99%% 上界 %s" % (sci_sup(s["seq_ber_ub95"], 2),
                                                        sci_sup(s["seq_ber_ub99"], 2))
        else:
            sub += "\n无可信帧号，未统计 BER"
        bad = (acc < nfr) or (finite(_ba) and _ba > 0) or s["file_errors"] > 0
        cards.append(("PRBS31 纠错后误码率", main, sub, bad, "#D95319"))
    else:
        cards.append(("PRBS31 纠错后误码率", "—", "没有完整帧", True, "#D95319"))

    cards.append(("帧周期",
                  ("%.2f μs" % per) if finite(per) else "—",
                  "占用 %s + 空闲 %s μs ｜ %s"
                  % (fmt(busy, 1), fmt(gap, 1), s.get("interval_src") or "—"),
                  False, "#77AC30"))

    mw, v, ma = s.get("power_mw"), s.get("supply_v"), s.get("supply_ma")
    if finite(mw) and mw > 0:
        pv = ("%.2f W" % (mw / 1000.0)) if mw >= 1000.0 else ("%.0f mW" % mw)
        cards.append(("功耗", pv, "%.2f V × %.0f mA（界面填入）" % (v, ma),
                      False, "#7E2F8E"))
    else:
        cards.append(("功耗", "—", "未采集（填 V / mA 后重跑）",
                      False, "#7E2F8E"))
    return cards


# ---------------------------------------------------------------- 批量跑
def run_batch(files, cfg, out_dir, on_progress=None, should_stop=None, log=None, generate_html=True):
    if not files:
        raise ValueError("未选择 PRBS31 采集文件")
    d = engine.Demod(cfg)
    rows = []
    t0 = time.time()
    pre_used, _ = d.resolve_preamble(os.path.dirname(files[0]), files[0])
    if log:
        log("前导码 %s（%d 点）" % (os.path.basename(pre_used), d.pre.size))
    for i, f in enumerate(files):
        if should_stop and should_stop():
            if log:
                log("用户中止，已处理 %d/%d" % (i, len(files)))
            break
        try:
            r = d.process(f)
        except Exception as e:
            r = {"file": os.path.basename(f), "ok": False,
                 "reason": "%s: %s" % (type(e).__name__, e)}
        rows.append(r)
        if on_progress:
            on_progress(i + 1, len(files), r)
    s = engine.summarize(rows, cfg)
    s["elapsed"] = time.time() - t0
    s["cfg"] = dict(d.cfg)
    s["stopped"] = len(rows) < len(files)
    s["folder"] = os.path.abspath(os.path.dirname(files[0]))
    s["is_demo"] = any(os.path.basename(os.path.abspath(os.path.dirname(f))) == "仿真示例" for f in files)
    s["pre_file"] = d.pre_file
    s["data_locs"] = [int(v) for v in d.data_locs]
    s["pilots"] = [int(v) for v in d.pilots]
    s["levels"] = [float(v) for v in d.levels]
    if out_dir:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        s["detail_csv"] = write_detail_csv(rows, os.path.join(out_dir, "解调明细_PRBS31_%s.csv" % stamp))
        s["frames_csv"] = write_frames_csv(rows, os.path.join(out_dir, "逐帧统计_PRBS31_%s.csv" % stamp))
        if generate_html:
            s["report_html"] = write_html(rows, s, os.path.join(out_dir, "解调报告_PRBS31_%s.html" % stamp))
    return rows, s


# ------------------------------------------------------------ 明细 CSV
def write_detail_csv(rows, path):
    hdr = ["文件名", "状态", "物理帧数", "OFDM符号数", "前导码峰",
           "符号1EVM%", "符号2EVM%", "符号3EVM%", "符号4EVM%",
           "EVM均值%", "留出中位%",
           "定时ADC(符号1)", "定时ADC(符号2)", "CP相关(符号1)", "CP相关(符号2)",
           "前导NCC", "前导峰峰", "帧间隔μs",
           "FEC", "通过帧", "拒收帧", "纠正码字", "不可纠码字", "帧号",
           "CRC失败帧", "PRBS31不符标签", "纠错前BER%", "纠错后BER%", "比较bit", "纠错前错bit",
           "纠错后错bit", "ADC最小值", "ADC最大值", "过量程点数", "纠正位置", "备注"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(hdr)
        for r in rows:
            if not r.get("ok"):
                w.writerow([r.get("file"), "失败"] + [""] * (len(hdr) - 3) + [r.get("reason", "")])
                continue
            e = list(r["evm"]) + [float("nan")] * (4 - len(r["evm"]))
            sh = list(r["shift"]) + [float("nan")] * (4 - len(r["shift"]))
            cp = list(r["cpc"]) + [float("nan")] * (4 - len(r["cpc"]))
            _iv0 = r.get("frame_interval")
            iv = [v for v in np.ravel([] if _iv0 is None else _iv0)
                  if np.isfinite(v) and v > 0]
            nacc = int(np.sum(r["frame_ok"]))
            nrej = r["frames"] - nacc
            corr = int(np.sum(r["corrected_words"]))
            rejw = int(np.sum(r["rejected_words"]))
            positions = ",".join("DATA%d" % (i+1) for i, n in
                                 enumerate(r["corrected_by_symbol"].sum(axis=0)) if n)
            w.writerow([r["file"], status_text(r), r["frames"], r["nsym"], r["peaks"],
                        fmt(e[0], 4), fmt(e[1], 4), fmt(e[2], 4), fmt(e[3], 4),
                        fmt(float(np.mean(r["evm"])), 4),
                        fmt(float(np.median(r["hold"])), 4),
                        fmt(sh[0], 0), fmt(sh[1], 0), fmt(cp[0], 4), fmt(cp[1], 4),
                        fmt(r.get("pre_ncc"), 4), fmt(r.get("pre_pp"), 0),
                        fmt(float(np.median(iv)), 2) if iv else "-",
                        1, nacc, nrej, corr, rejw, seq_text(r), int(np.sum(~r["crc_ok"])),
                        r["sequence_errors"] if nacc else "",
                        100*r["seq_ber_before"] if nacc else "", 100*r["seq_ber"] if nacc else "",
                        r["seq_bits_total"], r["pre_errors"] if nacc else "", r["post_errors"] if nacc else "",
                        r["adc_min"], r["adc_max"], r["otr"], positions,
                        "核对发射序列" if r["post_errors"] else ("拒收帧不计 BER" if nrej else "")])
    return path


def write_frames_csv(rows, path):
    """前 18 列与 MATLAB prbs31_batch 的逐帧表一致，BER 为比值。"""
    hdr = ["Group", "Frame", "Seq", "CRC_OK", "Accepted", "CorrectedWords", "RejectedWords",
           "Compared", "PreBitErrors", "PostBitErrors", "PreBER", "PostBER", "EVM1_pct", "EVM2_pct",
           "ADCMin", "ADCMax", "OTRFile", "ReadError", "File", "CRC_RX", "CRC_Calc",
           "Data1Corrected", "Data2Corrected", "PostLabelErrors", "PayloadHex"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(hdr)
        for r in rows:
            group = group_id(r["file"])
            if not r["ok"]:
                w.writerow([group] + [""] * 16 + [r["reason"], r["file"]] + [""] * 6)
                continue
            for j, valid in enumerate(r["frame_ok"]):
                pre = int(r["pre_bit_errors"][j]) if valid else ""
                post = int(r["post_bit_errors"][j]) if valid else ""
                w.writerow([group, j+1, int(r["seqs"][j]) if valid else "", int(r["crc_ok"][j]),
                            int(valid), r["corrected_words"][j], r["rejected_words"][j], int(valid),
                            pre, post, pre/512 if valid else "", post/512 if valid else "",
                            r["evm"][2*j], r["evm"][2*j+1], r["adc_min"], r["adc_max"], r["otr"],
                            "", r["file"], "%04X" % r["crc_rx"][j], "%04X" % r["crc_calc"][j],
                            *r["corrected_by_symbol"][j], int(r["label_errors"][j]) if valid else "",
                            r["payload_bytes"][j].tobytes().hex().upper() if valid else ""])
    return path


# ------------------------------------------------------------ 极简 SVG
def svg_line(series, w=760, h=240, ylabel="EVM / %", pad_l=56, pad_b=34, title="", ylim=None):
    xs_all = [s["x"] for s in series]
    ys_all = np.concatenate([np.asarray(s["y"], float) for s in series])
    ys_all = ys_all[np.isfinite(ys_all)]
    if ys_all.size == 0:
        return "<p>无数据</p>"
    xmin = min(min(x) for x in xs_all)
    xmax = max(max(x) for x in xs_all)
    if xmax <= xmin:
        xmax = xmin + 1
    lo, hi = float(ys_all.min()), float(ys_all.max())
    if hi - lo < 1e-9:
        hi = lo + 1
    if ylim:
        lo, hi = float(ylim[0]), float(ylim[1])
    else:
        pad = (hi - lo) * 0.12
        lo, hi = lo - pad, hi + pad
    iw, ih = w - pad_l - 16, h - pad_b - 26

    def px(x):
        return pad_l + (x - xmin) / (xmax - xmin) * iw

    def py(y):
        return 26 + ih - (y - lo) / (hi - lo) * ih

    out = ['<svg width="%d" height="%d" viewBox="0 0 %d %d" '
           'xmlns="http://www.w3.org/2000/svg" style="background:#fff">' % (w, h, w, h)]
    out.append('<text x="%d" y="17" font-size="13" fill="#333">%s</text>' % (pad_l, title))
    for k in range(5):
        yy = lo + (hi - lo) * k / 4.0
        Y = py(yy)
        out.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e6e6e6"/>'
                   % (pad_l, Y, pad_l + iw, Y))
        out.append('<text x="%d" y="%.1f" font-size="10" fill="#666" text-anchor="end">%.2f</text>'
                   % (pad_l - 6, Y + 3, yy))
    out.append('<text x="12" y="%.1f" font-size="10" fill="#666" transform="rotate(-90 12,%.1f)">%s</text>'
               % (26 + ih / 2, 26 + ih / 2, ylabel))
    for k in range(5):
        xx = xmin + (xmax - xmin) * k / 4.0
        out.append('<text x="%.1f" y="%d" font-size="10" fill="#666" text-anchor="middle">%s</text>'
                   % (px(xx), h - pad_b + 14, ("%.0f" % xx) if xmax - xmin > 6 else ("%.1f" % xx)))
    cols = ["#0072BD", "#D95319", "#77AC30", "#7E2F8E", "#EDB120"]
    for i, s in enumerate(series):
        pts = " ".join("%.1f,%.1f" % (px(x), py(y))
                       for x, y in zip(s["x"], s["y"]) if np.isfinite(y))
        out.append('<polyline fill="none" stroke="%s" stroke-width="1.4" points="%s"/>'
                   % (cols[i % len(cols)], pts))
        lx = pad_l + 8 + i * 150
        out.append('<rect x="%d" y="%d" width="10" height="10" fill="%s"/>' % (lx, h - 14, cols[i % len(cols)]))
        out.append('<text x="%d" y="%d" font-size="11" fill="#333">%s</text>' % (lx + 15, h - 5, s.get("label", "")))
    out.append("</svg>")
    return "".join(out)


def svg_scatter(pts, levels, w=420, h=420, title="星座图", span=74):
    cx, cy = w / 2.0, h / 2.0 + 8
    sc = (min(w, h) - 60) / (2.0 * span)
    out = ['<svg width="%d" height="%d" viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg" '
           'style="background:#fff">' % (w, h, w, h)]
    out.append('<text x="12" y="18" font-size="13" fill="#333">%s</text>' % title)
    out.append('<rect x="%d" y="%d" width="%d" height="%d" fill="none" stroke="#ccc"/>'
               % (cx - span * sc, cy - span * sc, 2 * span * sc, 2 * span * sc))
    out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#eee"/>'
               % (cx - span * sc, cy, cx + span * sc, cy))
    out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#eee"/>'
               % (cx, cy - span * sc, cx, cy + span * sc))
    for i, (x, y) in enumerate(pts):
        out.append('<circle cx="%.1f" cy="%.1f" r="1.5" fill="#3379b7" fill-opacity="0.5"/>'
                   % (cx + x * sc, cy - y * sc))
    for a in levels:
        for b in levels:
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#D95319" stroke-width="1.4"/>'
                       % (cx + a * sc - 5, cy - b * sc, cx + a * sc + 5, cy - b * sc))
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#D95319" stroke-width="1.4"/>'
                       % (cx + a * sc, cy - b * sc - 5, cx + a * sc, cy - b * sc + 5))
    out.append('<text x="%.1f" y="%d" font-size="10" fill="#666" text-anchor="middle">I</text>'
               % (cx, h - 6))
    out.append('<text x="6" y="%.1f" font-size="10" fill="#666">Q</text>' % (cy - span * sc + 10))
    out.append("</svg>")
    return "".join(out)


def _scatter3_plan(rows, cap):
    """三维散点的抽点方案：只在「帧」轴上抽，子载波尽量全保留。

    早期版本按总点数算步长、却把它用在了子载波轴上，结果汇总组数一多，
    131 个子载波就被砍成 3~44 列，图看着像"数据只有 3 个子载波"。
    这里改为：先按"每帧画全部子载波"倒算最多能留多少帧，再按帧均匀抽样。
    只有单帧点数本身就超预算（子载波数远大于 cap）时，才退而在子载波上抽。
    """
    n = len(rows)
    if n == 0:
        return 1, 1
    ny = max([len(r) for r in rows] + [1])
    rows_cap = max(1, int(cap) // max(ny, 1))
    fstride = max(1, int(math.ceil(n / float(rows_cap))))
    ystride = 1
    if ny > cap:
        ystride = int(math.ceil(ny / float(cap)))
    return fstride, ystride


# ------------------------------------------------------------ HTML 报告
def svg_scatter3(rows, xlabel="第 n 帧", ylabel="子载波索引", zlabel="频谱值",
                 title="", w=430, h=340, az=-37.5, el=30.0, maxpts=2600):
    """静态三维散点（正交投影，视角同 MATLAB view(3)），用于 HTML 报告。"""
    import itertools
    rows = [np.asarray(r, float).ravel() for r in rows]
    if not rows:
        return "<p>无数据</p>"
    n = len(rows)
    ny = max(len(r) for r in rows)
    allv = np.concatenate([r[np.isfinite(r)] for r in rows])
    if allv.size == 0:
        return "<p>无数据</p>"
    raw = float(np.abs(allv).max()) or 1.0
    step = 10 ** int(math.floor(math.log10(raw / 4.5))) if raw > 4.5 else 1
    for cand in (step, step * 2, step * 5, step * 10):
        if raw / cand <= 4.5:
            step = cand
            break
    zmax = float(math.ceil(raw / step) * step)
    zmin = -zmax
    x0, x1 = (1.0, float(n)) if n > 1 else (0.5, 1.5)
    y0, y1 = 0.0, float(max(ny - 1, 1))
    mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    azr, elr = math.radians(az), math.radians(el)
    sa, ca = math.sin(azr), math.cos(azr)
    se, ce = math.sin(elr), math.cos(elr)

    def rot(x, y, z):
        u = -sa * x + ca * y
        v = -se * ca * x - se * sa * y + ce * z
        ww = ce * ca * x + ce * sa * y + se * z
        return u, v, ww

    def nrm(x, y, z):
        return (x - mx) / (x1 - x0), (y - my) / (y1 - y0), z / (zmax - zmin)

    corners = list(itertools.product((x0, x1), (y0, y1), (zmin, zmax)))
    proj = [rot(*nrm(*c)) for c in corners]
    pu = [p[0] for p in proj]
    pv = [p[1] for p in proj]
    pl, pr, pt, pb = 40, 14, 24, 34
    iw, ih = w - pl - pr, h - pt - pb
    s = min(iw / (max(pu) - min(pu) or 1), ih / (max(pv) - min(pv) or 1)) * 0.94
    cxs, cys = pl + iw / 2.0, pt + ih / 2.0
    mu, mv = (max(pu) + min(pu)) / 2.0, (max(pv) + min(pv)) / 2.0

    def P(x, y, z):
        u, v, ww = rot(*nrm(x, y, z))
        return cxs + (u - mu) * s, cys - (v - mv) * s, ww

    out = ['<svg width="%d" height="%d" viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg" '
           'style="background:#fff">' % (w, h, w, h)]
    out.append('<text x="6" y="16" font-size="12" fill="#1f4e79">%s</text>' % title)
    # 网格（三个背面）
    xt = [x0 + (x1 - x0) * i / 4.0 for i in range(5)]
    yt = [y0 + (y1 - y0) * i / 4.0 for i in range(5)]
    zt = [zmin + (zmax - zmin) * i / 4.0 for i in range(5)]

    def seg(A, B, color="#e0e0e0"):
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s"/>'
                   % (A[0], A[1], B[0], B[1], color))

    faces = [("x", x0), ("x", x1), ("y", y0), ("y", y1), ("z", zmin), ("z", zmax)]
    scored = []
    for ax, val in faces:
        ctr = {"x": (val, my, 0.0), "y": (mx, val, 0.0), "z": (mx, my, val)}[ax]
        scored.append((P(*ctr)[2], ax, val))
    scored.sort()
    for _, ax, val in scored[:3]:
        if ax == "z":
            for v in xt:
                seg(P(v, y0, val), P(v, y1, val))
            for v in yt:
                seg(P(x0, v, val), P(x1, v, val))
        elif ax == "y":
            for v in xt:
                seg(P(v, val, zmin), P(v, val, zmax))
            for v in zt:
                seg(P(x0, val, v), P(x1, val, v))
        else:
            for v in yt:
                seg(P(val, v, zmin), P(val, v, zmax))
            for v in zt:
                seg(P(val, y0, v), P(val, y1, v))
    for i, (a, b, c) in enumerate(corners):
        for j, (a2, b2, c2) in enumerate(corners):
            if j > i and (a == a2) + (b == b2) + (c == c2) == 2:
                seg(P(a, b, c), P(a2, b2, c2), "#b0b0b0")
    # 点（按帧抽样，子载波全保留 —— 见 _scatter3_plan）
    total = sum(len(r) for r in rows)
    fstride, ystride = _scatter3_plan(rows, maxpts)
    pal = Scatter3.PALETTE
    nsel = 0
    for i, r in enumerate(rows):
        if i % fstride:
            continue
        nsel += 1
        if n <= len(pal):
            col = pal[i % len(pal)]
        else:
            t = i / float(max(n - 1, 1))
            col = "#%02x%02x%02x" % (int(255 * min(1.0, t * 1.8)),
                                     int(40 + 110 * (1 - abs(t - 0.5) * 2)),
                                     int(255 * min(1.0, (1 - t) * 1.8)))
        for yy in range(0, len(r), ystride):
            v = r[yy]
            if not np.isfinite(v) or abs(v) > zmax:
                continue
            X, Y, _ = P(i + 1.0, yy, v)
            out.append('<circle cx="%.1f" cy="%.1f" r="1.5" fill="%s"/>' % (X, Y, col))
    # 刻度与轴名
    cc = P(mx, my, 0.0)

    def lab(x, y, z, txt, off=11):
        X, Y, _ = P(x, y, z)
        dx, dy = X - cc[0], Y - cc[1]
        d = math.hypot(dx, dy) or 1.0
        out.append('<text x="%.1f" y="%.1f" font-size="9" fill="#666" '
                   'text-anchor="middle">%s</text>'
                   % (X + dx / d * off, Y + dy / d * off + 3, txt))

    for v in xt:
        lab(v, y1, zmin, "%g" % v)
    for v in yt:
        lab(x1, v, zmin, "%g" % v)
    zedge = min(((x0, y0), (x0, y1), (x1, y0), (x1, y1)),
                key=lambda p: P(p[0], p[1], zmin)[0])
    for v in zt:
        lab(zedge[0], zedge[1], v, "%g" % v)
    X, Y, _ = P(mx, y1, zmin)
    out.append('<text x="%.1f" y="%.1f" font-size="10" fill="#333" text-anchor="middle">%s</text>'
               % (X, Y + 20, xlabel))
    X, Y, _ = P(x1, my, zmin)
    out.append('<text x="%.1f" y="%.1f" font-size="10" fill="#333" text-anchor="middle">%s</text>'
               % (X, Y + 20, ylabel))
    X, Y, _ = P(zedge[0], zedge[1], 0.0)
    out.append('<text x="%.1f" y="%.1f" font-size="10" fill="#333" text-anchor="middle" '
               'transform="rotate(-90 %.1f,%.1f)">%s</text>'
               % (X - 26, Y, X - 26, Y, zlabel))
    out.append('</svg>')
    return "".join(out)


def write_html(rows, s, path):
    ok = [r for r in rows if r.get("ok")]
    fx, fy = [], []
    for r in ok:
        for v in r["evm"]:
            if np.isfinite(v):
                fx.append(len(fx) + 1)
                fy.append(v)
    sub = None
    dl = s.get("data_locs") or []
    lv = np.array(s.get("levels") or [-61.0, -20.0, 20.0, 61.0])
    Z = None
    if ok and dl:
        Z = np.concatenate([r["symbols"] for r in ok], axis=0)
        ir = np.argmin(np.abs(Z.real[:, :, None] - lv[None, None, :]), axis=2)
        iq = np.argmin(np.abs(Z.imag[:, :, None] - lv[None, None, :]), axis=2)
        I = lv[ir] + 1j * lv[iq]
        sub = 100 * np.sqrt(((np.abs(Z - I) ** 2).sum(0)) / ((np.abs(I) ** 2).sum(0)))
    h = []
    h.append('<!DOCTYPE html><html><head><meta charset="utf-8"><title>%s %s</title>' % (APP_NAME, APP_VER))
    h.append('<style>body{font-family:"Microsoft YaHei",Arial,sans-serif;margin:24px;color:#222;background:#f7f9fb}'
             'h1{font-size:20px;color:#1f4e79}h2{font-size:15px;margin-top:26px;border-left:4px solid #0072BD;'
             'padding-left:8px;color:#1f4e79}table{border-collapse:collapse;font-size:12px;margin:8px 0;'
             'background:#fff}th,td{border:1px solid #d0d0d0;padding:4px 8px;text-align:right}'
             'th{background:#eaf1f8;text-align:center}td.l{text-align:left}tr:nth-child(even) td{background:#fafcff}'
             '.card{display:inline-block;border:1px solid #d0d0d0;border-radius:8px;padding:10px 16px;'
             'margin:4px 10px 4px 0;font-size:13px;background:#fff;box-shadow:0 1px 2px #0001}'
             '.k{color:#666;font-size:11px}.v{font-size:18px;font-weight:bold;color:#1f4e79}'
             '.warn{color:#C00}.flex{display:flex;gap:16px;flex-wrap:wrap}'
             '.kpicard{border:1px solid #cfd8e3;border-left:5px solid #0072BD;border-radius:8px;'
             'padding:10px 18px;min-width:190px;background:#fff;box-shadow:0 1px 3px #0001}'
             '.kv{font-size:23px;font-weight:bold;color:#1f4e79;line-height:1.3}'
             '.ks{font-size:11px;color:#7a8894}</style></head><body>')
    h.append('<h1>%s %s · 解调报告</h1>' % (APP_NAME, APP_VER))
    h.append('<div class="k">生成时间 %s ｜ 数据目录 %s ｜ 前导码 %s</div>'
             % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                escape(s["folder"]),
                escape(os.path.basename(s.get("pre_file") or ""))))
    cards = [("文件数", "%d / %d" % (s["n_ok"], s["n_file"])),
             ("总帧数", "%d" % s["frames"]),
             ("OFDM 符号数", "%d" % s.get("ofdm_symbols", s["frames"])),
             ("符号数", "%d" % s["symbols"])]
    if s.get("accepted_frames") is not None:
        cards += [("通过帧", "%d / %d" % (s["accepted_frames"], s["frames"])),
                  ("拒收帧", "%d" % s["rejected_frames"]),
                  ("纠正码字", "%d" % s["corrected_words"]),
                  ("不可纠码字", "%d" % s["rejected_words"]),
                  ("CRC 失败帧", str(s["crc_failures"])),
                  ("拒收率", percent(s["reject_rate"])),
                  ("帧号覆盖", "%d / 65536" % s["unique_ids"]),
                  ("PRBS31 比较位数", str(s["seq_bits_total"])),
                  ("误码率(纠错前)", percent(s["seq_ber_before"])),
                  ("误码率(纠错后)", percent(s["seq_ber"])),
                  ("业务净速率 kbit/s", "%.2f" % s.get("net_rate_kbps", float("nan"))),
                  ("物理层映射速率 kbit/s", "%.2f" % (1000.0 * s.get("rate_mbps", float("nan")))),
                  ("FEC", "Hamming (41,34)"),
                  ("FEC 触发组", (", ".join(s.get("fec_trigger_groups") or []) or "无"))]
        if s.get("seq_ber_ub95") is not None:
            cards += [("误码率 95% 上界", sci_sup(s["seq_ber_ub95"])),
                      ("误码率 99% 上界", sci_sup(s.get("seq_ber_ub99", float("nan"))))]
    cards += [("EVM 中位", "%s%%" % fmt(s.get("ev_median"))),
              ("EVM 均值", "%s ± %s%%" % (fmt(s.get("ev_mean")), fmt(s.get("ev_ci")))),
              ("EVM σ", "%s%%" % fmt(s.get("ev_std"))),
              ("耗时", "%.1f s" % s.get("elapsed", 0))]

    # ---- 四项关键指标放在报告最前面 ----
    h.append("<h2>关键指标</h2>")
    for warning in warnings_for(s):
        h.append('<p class="warn">%s</p>' % escape(warning))
    h.append("<p>%s</p>" % escape(ber_text(s)))
    h.append("<div class='flex'>")
    for _k, _v, _s, _bad, _col in kpi_cards(s):
        h.append('<div class="kpicard" style="border-left-color:%s">'
                 '<div class="k">%s</div><div class="kv%s">%s</div>'
                 '<div class="ks">%s</div></div>'
                 % (_col, _k, " warn" if _bad else "", _v, escape(_s).replace("\n", "<br>")))
    h.append("</div>")

    if s.get("accepted_frames") is not None:
        _trig = s.get("fec_triggered") or []
        h.append("<h2>FEC 检错 / 纠错触发记录</h2>")
        if _trig:
            h.append('<div class="k">触发组 %d 个：<b>%s</b>（纠正码字 %d，不可纠码字 %d，拒收帧 %d）</div>'
                     % (len(_trig), ", ".join(s.get("fec_trigger_groups") or []),
                        sum(t["corrected"] for t in _trig), sum(t["rejected"] for t in _trig),
                        sum(t["rejected_frames"] for t in _trig)))
            h.append("<table><tr><th>组</th><th>文件</th><th>纠正码字</th><th>不可纠码字</th>"
                     "<th>拒收帧</th><th>帧号</th><th>触发符号</th></tr>")
            for t in _trig:
                h.append('<tr><td><b>%s</b></td><td class="l">%s</td><td>%d</td><td>%d</td>'
                         '<td>%d</td><td>%s</td><td>%s</td></tr>'
                         % (escape(t["group"]), escape(t["file"]), t["corrected"], t["rejected"],
                            t["rejected_frames"], ",".join(str(x) for x in t["seqs"]) or "-",
                            t["symbols"] or "-"))
            h.append("</table>")
        else:
            h.append('<div class="k">本批 0 组触发（纠正码字 0，不可纠 0，拒收 0）。</div>')

    h.append("<h2>总览</h2><div>")
    for k, v in cards:
        h.append('<div class="card"><div class="k">%s</div><div class="v">%s</div></div>' % (escape(k), escape(v)))
    h.append("</div>")
    if Z is not None:
        h.append("<h2>星座图 / 逐符号 EVM</h2><div class='flex'>")
        Zr_ = Z
        if Zr_.size > 2500 and getattr(Zr_, "ndim", 1) == 2 and Zr_.shape[1] > 0:
            fstep = max(1, Zr_.shape[0] // max(1, 2500 // int(Zr_.shape[1])))
            Zr_ = Zr_[::fstep]
        pts = list(zip(Zr_.real.ravel(), Zr_.imag.ravel()))
        h.append(svg_scatter(pts, lv, title="16-QAM 星座图（%d 点）" % len(pts)))
        if fy:
            h.append(svg_line([{"x": fx, "y": fy, "label": "逐符号 EVM"}], w=520,
                              title="逐符号全数据 EVM（%d 个 OFDM 符号）" % len(fy)))
        h.append("</div>")
    if sub is not None:
        h.append("<h2>子载波 EVM 剖面</h2>")
        h.append(svg_line([{"x": list(dl), "y": list(sub), "label": "子载波 EVM"}],
                          title="逐子载波 EVM（%d 个 OFDM 符号累计）"
                                % s.get("ofdm_symbols", s["frames"])))
    specs = [r["spec_db"] for r in ok if r.get("spec_db") is not None]
    if specs:
        sp = np.mean(np.array(specs), axis=0)
        pv0 = s.get("pilots") or []
        lo_b = (min(pv0) - 1) if pv0 else 10
        hi_b = max(pv0) if pv0 else 151
        sp = sp - np.median(sp[lo_b:hi_b])
        h.append("<h2>频域分布</h2>")
        h.append(svg_line([{"x": list(range(1, len(sp) + 1)), "y": list(sp), "label": "功率谱"}],
                          title="接收信号功率谱（dB，相对带内中值；有效带 bin %d~%d）"
                                % (lo_b + 1, hi_b),
                          ylabel="dB", ylim=(-45.0, 3.0)))
    if Z is not None:
        Zr = Z
        if Zr.shape[0] > 12:                     # 帧太多时均匀抽 12 帧，图才看得清
            pick = np.linspace(0, Zr.shape[0] - 1, 12).astype(int)
            Zr = Zr[pick]
        h.append("<h2>各帧数据频谱分布（三维）</h2><div class='flex'>")
        h.append(svg_scatter3([np.real(Zr[i, :]) for i in range(Zr.shape[0])],
                              title="各帧数据频谱实部分布图", zlabel="频谱实部值"))
        h.append(svg_scatter3([np.imag(Zr[i, :]) for i in range(Zr.shape[0])],
                              title="各帧数据频谱虚部分布图", zlabel="频谱虚部值"))
        h.append("</div>")
    h.append("<h2>逐组明细</h2><table><tr><th>组</th><th>帧数</th><th>通过帧</th>"
             "<th>符号1 EVM%</th><th>符号2 EVM%</th><th>均值%</th>"
             "<th>纠正/不可纠</th><th>定时ADC</th><th>CP相关</th><th>状态</th></tr>")
    for r in rows:
        if not r.get("ok"):
            h.append('<tr><td class="l">%s</td><td colspan="9" class="l warn">失败：%s</td></tr>'
                     % (escape(r.get("file")), escape(r.get("reason", ""))))
            continue
        e = list(r["evm"]) + [float("nan")] * 2
        if r.get("frame_ok") is not None:
            _acc = int(np.sum(r["frame_ok"]))
            _cs = "%d/%d" % (int(np.sum(r["corrected_words"])),
                             int(np.sum(r["rejected_words"])))
            _accs = "%d/%d" % (_acc, r["frames"])
            _warn = _acc < r["frames"] or r["post_errors"] > 0
        else:
            _accs = _cs = "-"
            _warn = False
        h.append('<tr><td class="l">%s</td><td>%d</td><td%s>%s</td><td>%s</td><td>%s</td>'
                 '<td>%s</td><td%s>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                 % (escape(r["file"]), r["frames"], ' class="warn"' if _warn else "", _accs,
                    fmt(e[0], 4), fmt(e[1], 4), fmt(float(np.mean(r["evm"])), 4),
                    ' class="warn"' if _cs not in ("0/0", "-") else "", _cs,
                    "%d/%d" % (r["shift"][0], r["shift"][1] if r.get("nsym", r["frames"]) > 1
                               else r["shift"][0]),
                    "%s/%s" % (fmt(r["cpc"][0], 4), fmt(r["cpc"][1], 4)
                               if r.get("nsym", r["frames"]) > 1 else "-"),
                    status_text(r)))
    h.append("</table>")
    if any(r.get("frame_ok") is not None for r in ok):
        h.append("<h2>帧校验与 PRBS31 载荷比对</h2>")
        h.append("<p>每帧 2 个 OFDM 符号，16 路交织，扩展汉明 (41,34)，CRC16。"
                 "根据校验通过的帧号初始化 PRBS31，跳过 1024 位后比较 512 位载荷。"
                 "拒收帧以 — 标记，误码率及其单侧置信上界只涵盖可比载荷。</p>")
        h.append("<table><tr><th>文件</th><th>帧</th><th>帧号</th><th>纠正码字</th><th>不可纠码字</th>"
                 "<th>CRC_RX</th><th>CRC_Calc</th><th>CRC_OK</th><th>接收</th><th>比较位数</th>"
                 "<th>纠错前错位数</th><th>纠错后错位数</th><th>PRBS31 不符标签</th></tr>")
        for r in ok:
            if r.get("frame_ok") is None:
                continue
            for q in range(int(r["frames"])):
                _sq = int(r["seqs"][q]) if np.isfinite(r["seqs"][q]) else None
                h.append('<tr><td class="l">%s</td><td>%d</td><td>%s</td><td>%d</td><td>%d</td>'
                         '<td>%04X</td><td>%04X</td><td>%s</td><td%s>%s</td><td>%d</td>'
                         '<td>%s</td><td>%s</td><td>%s</td></tr>'
                         % (escape(r["file"]), q + 1,
                            str(_sq) if _sq is not None else "-",
                            int(r["corrected_words"][q]), int(r["rejected_words"][q]),
                            int(r["crc_rx"][q]), int(r["crc_calc"][q]),
                            "OK" if r["crc_ok"][q] else "FAIL",
                            '' if r["frame_ok"][q] else ' class="warn"',
                            "接收" if r["frame_ok"][q] else "拒收",
                            512 if r["frame_ok"][q] else 0, fmt(r["pre_bit_errors"][q], 0),
                            fmt(r["post_bit_errors"][q], 0), fmt(r["label_errors"][q], 0)))
        h.append("</table>")
    h.append("<h2>本次配置</h2><table>")
    for k, v in sorted(s.get("cfg", {}).items()):
        h.append("<tr><th>%s</th><td class='l'>%s</td></tr>" % (escape(k), escape(str(v))))
    h.append("</table></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(h))
    return path


# ================================================================== 绘图
# 纯 tkinter Canvas 实现，避免引入 matplotlib（保持零依赖 / 小体积）
class Chart(object):
    """在 Tk Canvas 上画折线 / 散点，不依赖 matplotlib。"""
    def __init__(self, cv):
        self.cv = cv

    def _axes(self, xmin, xmax, ymin, ymax, title="", xlabel="", ylabel="",
              pad=(62, 26, 34, 44)):
        cv = self.cv
        cv.delete("all")
        W = max(cv.winfo_width(), 320)
        H = max(cv.winfo_height(), 160)
        pl, pr, pt, pb = pad
        iw, ih = W - pl - pr, H - pt - pb
        if iw < 50 or ih < 40:
            return None
        if xmax <= xmin:
            xmax = xmin + 1
        if ymax <= ymin:
            ymax = ymin + 1
        tx = lambda x: pl + (x - xmin) / (xmax - xmin) * iw
        ty = lambda y: pt + ih - (y - ymin) / (ymax - ymin) * ih
        cv.create_text(pl, 6, text=title, anchor="nw", fill="#1f4e79",
                       font=("Microsoft YaHei", 9, "bold"))
        for k in range(5):
            yy = ymin + (ymax - ymin) * k / 4.0
            Y = ty(yy)
            cv.create_line(pl, Y, pl + iw, Y, fill="#e8e8e8")
            cv.create_text(pl - 6, Y, text="%.4g" % yy, anchor="e",
                           fill="#666", font=("Consolas", 8))
        def tf(v, a, b):
            return ("%.0f" % v) if (b - a) > 20 else ("%.4g" % v)
        for k in range(5):
            xx = xmin + (xmax - xmin) * k / 4.0
            X = tx(xx)
            cv.create_text(X, pt + ih + 12, text=tf(xx, xmin, xmax), fill="#666",
                           font=("Consolas", 8))
        cv.create_rectangle(pl, pt, pl + iw, pt + ih, outline="#c0c0c0")
        cv.create_text(pl + iw / 2, H - 10, text=xlabel, fill="#444",
                       font=("Microsoft YaHei", 8))
        cv.create_text(12, pt + ih / 2, text=ylabel, angle=90, fill="#444",
                       font=("Microsoft YaHei", 8))
        return tx, ty, pl, pt, iw, ih

    # ---------- 折线 ----------
    def line(self, series, title="", xlabel="", ylabel="", ylim=None, xlim=None,
             hlines=(), vlines=(), legend=True):
        xs = np.concatenate([np.asarray(s["x"], float) for s in series])
        ys = np.concatenate([np.asarray(s["y"], float) for s in series])
        ok = np.isfinite(xs) & np.isfinite(ys)
        if not ok.any():
            return
        xs, ys = xs[ok], ys[ok]
        lo, hi = (ylim if ylim else (ys.min(), ys.max()))
        if hi - lo < 1e-9:
            hi = lo + 1
        a = self._axes(xs.min(), xs.max(), lo, hi, title, xlabel, ylabel)
        if a is None:
            return
        tx, ty, pl, pt, iw, ih = a
        cv = self.cv
        cols = ["#0072BD", "#D95319", "#77AC30", "#7E2F8E"]
        for hv in hlines:
            cv.create_line(pl, ty(hv[0]), pl + iw, ty(hv[0]), fill=hv[1], dash=(4, 3))
        for vv in vlines:
            cv.create_line(tx(vv[0]), pt, tx(vv[0]), pt + ih, fill=vv[1], dash=(2, 4))
        for i, s in enumerate(series):
            pts = [(tx(x), ty(min(max(y, lo), hi)))
                   for x, y in zip(s["x"], s["y"]) if np.isfinite(y)]
            if len(pts) > 1:
                cv.create_line(*[c for p in pts for c in p], fill=cols[i % 4], width=1.5)
            if s.get("markers") and len(pts) <= 60:
                for (X, Y) in pts:
                    cv.create_oval(X - 2.5, Y - 2.5, X + 2.5, Y + 2.5,
                                   outline=cols[i % 4], fill="white")
        if legend and len(series) > 1:
            y0 = pt + 4
            for i, s in enumerate(series):
                cv.create_rectangle(pl + 8, y0 + i * 15, pl + 20, y0 + i * 15 + 9,
                                    fill=cols[i % 4], outline="")
                cv.create_text(pl + 24, y0 + i * 15 + 4, text=s.get("label", ""),
                               anchor="w", fill="#333", font=("Microsoft YaHei", 8))

    # ---------- 星座散点 ----------
    def constellation(self, Z, levels, span=74, maxpts=4000):
        cv = self.cv
        cv.delete("all")
        W = max(cv.winfo_width(), 320)
        H = max(cv.winfo_height(), 240)
        side = min(W - 90, H - 52)
        cx, cy = W / 2.0, 24 + side / 2.0
        sc = side / (2.0 * span)
        cv.create_rectangle(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2,
                            outline="#c0c0c0")
        for g in (-80, -61, -20, 20, 61, 80):
            cv.create_line(cx + g * sc, cy - side / 2, cx + g * sc, cy + side / 2,
                           fill="#f2f2f2")
            cv.create_line(cx - side / 2, cy - g * sc, cx + side / 2, cy - g * sc,
                           fill="#f2f2f2")
        cv.create_line(cx - side / 2, cy, cx + side / 2, cy, fill="#dcdcdc")
        cv.create_line(cx, cy - side / 2, cx, cy + side / 2, fill="#dcdcdc")
        n = Z.size
        # 按整行抽样，保留每个 OFDM 符号的全部数据子载波。
        if n > maxpts and getattr(Z, "ndim", 1) == 2 and Z.shape[1] > 0:
            fstep = max(1, Z.shape[0] // max(1, maxpts // int(Z.shape[1])))
            zz = Z[::fstep].ravel()
        else:
            zz = np.asarray(Z).ravel()
        for z in zz:
            X = cx + z.real * sc
            Y = cy - z.imag * sc
            if abs(z.real) > span or abs(z.imag) > span:
                continue
            cv.create_oval(X - 1.8, Y - 1.8, X + 1.8, Y + 1.8,
                           outline="#3379b7", fill="#3379b7", width=0)
        for a in levels:
            for b in levels:
                X, Y = cx + a * sc, cy - b * sc
                cv.create_line(X - 5, Y, X + 5, Y, fill="#D95319", width=2)
                cv.create_line(X, Y - 5, X, Y + 5, fill="#D95319", width=2)
        cv.create_text(cx, H - 10, text="I", fill="#444", font=("Microsoft YaHei", 8))
        cv.create_text(14, cy, text="Q", angle=90, fill="#444", font=("Microsoft YaHei", 8))
        cv.create_text(cx + side / 2 + 8, cy, text="+%d" % span, anchor="w",
                       fill="#999", font=("Consolas", 7))
        cv.create_text(W - 14, H - 26, text="%d / %d 点" % (zz.size, n),
                       anchor="e", fill="#888", font=("Consolas", 8))
        cv.create_text(20, 8, anchor="nw", fill="#1f4e79",
                       font=("Microsoft YaHei", 9, "bold"), text="16-QAM 星座图")


# ================================================================== 三维散点
class Scatter3(object):
    """Tk Canvas 上的三维散点（正交投影，默认视角同 MATLAB view(3)）。

    与 MATLAB 脚本里「各帧数据频谱实部/虚部分布图」等价：
      x = 第 n 帧，y = 子载波索引，z = 频谱实部(或虚部)值，按帧着色。
    鼠标左键拖动可旋转，双击恢复默认视角。
    """

    PALETTE = ["#0072BD", "#D95319", "#77AC30", "#7E2F8E", "#EDB120", "#4DBEEE"]

    def __init__(self, cv, title="", zlabel="", xlabel="第 n 帧", ylabel="子载波索引",
                 az=-37.5, el=30.0, maxpts=6000):
        self.cv = cv
        self.title = title
        self.zlabel = zlabel
        self.xlabel = xlabel
        self.ylabel = ylabel
        self.az, self.el = az, el
        self.az0, self.el0 = az, el
        self.maxpts = maxpts
        self.rows = []
        self._drag = None
        self._fast = False
        cv.bind("<ButtonPress-1>", self._on_press)
        cv.bind("<B1-Motion>", self._on_move)
        cv.bind("<ButtonRelease-1>", self._on_release)
        cv.bind("<Double-Button-1>", lambda e: self.reset_view())
        cv.bind("<Configure>", lambda e: self.draw())

    # ---------------- 数据 ----------------
    def set_data(self, rows, title=None, zlabel=None):
        self.rows = [np.asarray(r, dtype=float).ravel() for r in rows]
        if title:
            self.title = title
        if zlabel:
            self.zlabel = zlabel
        self.draw()

    def reset_view(self):
        self.az, self.el = self.az0, self.el0
        self.draw()

    def set_view(self, az, el):
        """切到指定视角（俯视 / 沿帧轴看 / 沿子载波轴看）。"""
        self.az, self.el = float(az), max(-89.0, min(89.0, float(el)))
        self.draw()

    # ---------------- 交互 ----------------
    def _on_press(self, ev):
        self._drag = (ev.x, ev.y, self.az, self.el)

    def _on_move(self, ev):
        if not self._drag:
            return
        x0, y0, az0, el0 = self._drag
        self.az = az0 - (ev.x - x0) * 0.6
        self.el = max(-89.0, min(89.0, el0 - (ev.y - y0) * 0.6))
        self._fast = True
        self.draw()

    def _on_release(self, ev):
        self._drag = None
        self._fast = False
        self.draw()

    # ---------------- 投影 ----------------
    def _rot(self, x, y, z):
        az = math.radians(self.az)
        el = math.radians(self.el)
        sa, ca = math.sin(az), math.cos(az)
        se, ce = math.sin(el), math.cos(el)
        u = -sa * x + ca * y
        v = -se * ca * x - se * sa * y + ce * z
        w = ce * ca * x + ce * sa * y + se * z
        return u, v, w

    def _color(self, i, n):
        pal = self.PALETTE
        if n <= len(pal):
            return pal[i % len(pal)]
        t = i / float(max(n - 1, 1))
        r = int(255 * min(1.0, t * 1.8))
        b = int(255 * min(1.0, (1.0 - t) * 1.8))
        g = int(40 + 110 * (1.0 - abs(t - 0.5) * 2.0))
        return "#%02x%02x%02x" % (r, g, b)

    # ---------------- 绘制 ----------------
    def draw(self):
        cv = self.cv
        cv.delete("all")
        W = max(cv.winfo_width(), 200)
        H = max(cv.winfo_height(), 150)
        if W < 140 or H < 130 or not self.rows:
            return
        n = len(self.rows)
        ny = max(len(r) for r in self.rows)
        allv = np.concatenate([r[np.isfinite(r)] for r in self.rows])
        if allv.size == 0:
            return
        # z 轴上界取整，刻度变成 -60/-40/-20/0/20/40/60 这类整数
        raw = float(np.abs(allv).max())
        if raw <= 0:
            raw = 1.0
        step = 10 ** int(math.floor(math.log10(raw / 4.5))) if raw > 4.5 else 1
        for cand in (step, step * 2, step * 5, step * 10):
            if raw / cand <= 4.5:
                step = cand
                break
        zmax = float(math.ceil(raw / step) * step)
        zmin = -zmax
        x0, x1 = (1.0, float(n)) if n > 1 else (0.5, 1.5)
        y0, y1 = 0.0, float(max(ny - 1, 1))
        mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0

        def nx(v):
            return (v - mx) / (x1 - x0)

        def nyf(v):
            return (v - my) / (y1 - y0)

        def nz(v):
            return v / (zmax - zmin)

        pl, pr, pt, pb = 52, 34, 30, 40
        iw, ih = W - pl - pr, H - pt - pb
        if iw < 60 or ih < 60:
            return
        corners = [(a, b, c) for a in (x0, x1) for b in (y0, y1) for c in (zmin, zmax)]
        pu = []
        pv = []
        pw = []
        for (a, b, c) in corners:
            u, v, w = self._rot(nx(a), nyf(b), nz(c))
            pu.append(u)
            pv.append(v)
            pw.append(w)
        uspan = max(pu) - min(pu) or 1.0
        vspan = max(pv) - min(pv) or 1.0
        s = min(iw / uspan, ih / vspan) * 0.94
        cxs = pl + iw / 2.0
        cys = pt + ih / 2.0
        mu = (max(pu) + min(pu)) / 2.0
        mv = (max(pv) + min(pv)) / 2.0

        def P(x, y, z):
            u, v, w = self._rot(nx(x), nyf(y), nz(z))
            return cxs + (u - mu) * s, cys - (v - mv) * s, w

        # 刻度
        def ticks(a, b, k=5):
            """等分取整刻度（去重后按序返回）。"""
            if b <= a:
                b = a + 1
            out = []
            for i in range(k):
                iv = int(round(a + (b - a) * i / (k - 1.0)))
                if iv not in out:
                    out.append(iv)
            return out

        xt = ticks(x0, x1, 7) if n > 6 else [float(i) for i in range(1, n + 1)]
        yt = ticks(y0, y1, 5)
        zt = [zmin + (zmax - zmin) * i / 4.0 for i in range(5)]

        faces = [("x", x0, (("y", yt), ("z", zt))), ("x", x1, (("y", yt), ("z", zt))),
                 ("y", y0, (("x", xt), ("z", zt))), ("y", y1, (("x", xt), ("z", zt))),
                 ("z", zmin, (("x", xt), ("y", yt))), ("z", zmax, (("x", xt), ("y", yt)))]
        scored = []
        for f in faces:
            ax, val, _ = f
            ctr = {"x": (val, my, 0.0), "y": (mx, val, 0.0), "z": (mx, my, val)}[ax]
            scored.append((P(*ctr)[2], f))
        scored.sort(key=lambda t: t[0])
        back = [f for _, f in scored[:3]]

        # 背面网格
        for ax, val, pairs in back:
            for (a1, v1) in pairs:
                for vv in v1:
                    if ax == "z":
                        if a1 == "x":
                            A, B = P(vv, y0, val), P(vv, y1, val)
                        else:
                            A, B = P(x0, vv, val), P(x1, vv, val)
                    elif ax == "y":
                        if a1 == "x":
                            A, B = P(vv, val, zmin), P(vv, val, zmax)
                        else:
                            A, B = P(x0, val, vv), P(x1, val, vv)
                    else:
                        if a1 == "y":
                            A, B = P(val, vv, zmin), P(val, vv, zmax)
                        else:
                            A, B = P(val, y0, vv), P(val, y1, vv)
                    cv.create_line(A[0], A[1], B[0], B[1], fill="#ececec")
        # 立方体棱
        edges = []
        for i, (a, b, c) in enumerate(corners):
            for j, (a2, b2, c2) in enumerate(corners):
                if j > i and (a == a2) + (b == b2) + (c == c2) == 2:
                    edges.append((i, j))
        for i, j in edges:
            A = P(*corners[i])
            B = P(*corners[j])
            cv.create_line(A[0], A[1], B[0], B[1], fill="#b8b8b8")

        # 数据点（按帧抽样，子载波全保留 —— 见 _scatter3_plan）
        total = sum(len(r) for r in self.rows)
        cap = max(600, self.maxpts // 3) if self._fast else self.maxpts
        fstride, ystride = _scatter3_plan(self.rows, cap)
        drawn = 0
        nsel = 0
        for i, r in enumerate(self.rows):
            if i % fstride:
                continue
            nsel += 1
            col = self._color(i, n)
            for yy in range(0, len(r), ystride):
                v = r[yy]
                if not np.isfinite(v) or abs(v) > zmax:
                    continue
                X, Y, _ = P(i + 1.0, yy, v)
                cv.create_oval(X - 1.5, Y - 1.5, X + 1.5, Y + 1.5,
                               outline=col, fill=col, width=0)
                drawn += 1

        # 刻度标签：沿各自轴的屏幕垂线外移，避免相邻轴的刻度挤在同一个角上
        cc = P(mx, my, 0.0)

        def norm2(dx, dy, ref):
            d = math.hypot(dx, dy) or 1.0
            nx_, ny_ = dx / d, dy / d
            if (nx_ * ref[0] + ny_ * ref[1]) < 0:
                nx_, ny_ = -nx_, -ny_
            return nx_, ny_

        def axis_label(edge_fn, values, off=13):
            p0 = edge_fn(0.0)
            p1 = edge_fn(1.0)
            if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 8:
                return None                     # 该轴正对视线，刻度会挤成一团
            nx_, ny_ = norm2(-(p1[1] - p0[1]), p1[0] - p0[0],
                             (p0[0] - cc[0], p0[1] - cc[1]))
            for frac, txt in values:
                X, Y, _ = edge_fn(frac)
                cv.create_text(X + nx_ * off, Y + ny_ * off, text=txt,
                               fill="#666", font=("Consolas", 7))
            return (p0[0] + p1[0]) / 2.0 + nx_ * (off + 12), \
                   (p0[1] + p1[1]) / 2.0 + ny_ * (off + 12), nx_, ny_

        yf = y0 if P(x0, y0, zmin)[2] > P(x0, y1, zmin)[2] else y1
        xf = x0 if P(x0, y0, zmin)[2] > P(x1, y0, zmin)[2] else x1
        # x 轴（帧）
        r = axis_label(lambda t: P(x0 + (x1 - x0) * t, yf, zmin),
                       [((v - x0) / (x1 - x0), "%g" % v) for v in xt])
        if r:
            cv.create_text(r[0], r[1] + 6, text=self.xlabel, fill="#444",
                           font=("Microsoft YaHei", 7))
        # y 轴（子载波）
        r = axis_label(lambda t: P(xf, y0 + (y1 - y0) * t, zmin),
                       [((v - y0) / (y1 - y0), "%g" % v) for v in yt])
        if r:
            cv.create_text(r[0], r[1] + 6, text=self.ylabel, fill="#444",
                           font=("Microsoft YaHei", 7))
        # z 轴（数值）
        zedge = min([(x0, y0), (x0, y1), (x1, y0), (x1, y1)],
                    key=lambda p: P(p[0], p[1], zmin)[0])
        r = axis_label(lambda t: P(zedge[0], zedge[1], zmin + (zmax - zmin) * t),
                       [((v - zmin) / (zmax - zmin), "%g" % v) for v in zt], off=11)
        if r:
            cv.create_text(r[0] + r[2] * 14, r[1] + r[3] * 14, text=self.zlabel,
                           angle=90, fill="#444", font=("Microsoft YaHei", 7))
        # 标题 / 图例 / 点数
        cv.create_text(6, 4, anchor="nw", text=self.title, fill="#1f4e79",
                       font=("Microsoft YaHei", 9, "bold"))
        if n <= 6:
            for i in range(n):
                y = 20 + i * 12
                cv.create_oval(W - 56, y - 3, W - 50, y + 3,
                               outline=self._color(i, n), fill=self._color(i, n), width=0)
                cv.create_text(W - 46, y, anchor="w", text="帧%d" % (i + 1),
                               fill="#555", font=("Consolas", 7))
        else:
            cv.create_text(W - 6, 6, anchor="ne", fill="#888", font=("Consolas", 7),
                           text="颜色 蓝→红 = 帧序（共 %d 帧）" % n)
        note = "画 %d/%d 点" % (drawn, total)
        if fstride > 1:
            note += "（抽 %d/%d 帧，子载波全画）" % (nsel, n)
        cv.create_text(W - 6, H - 6, anchor="se", fill="#999",
                       font=("Consolas", 7),
                       text=note + "  拖动旋转，双击复位")


def launch_gui(a=None):
    if a and (a.ila or (a.folder and not a.ethernet and not a.decode)):
        return launch_ila(a)
    import ethernet_gui
    ethernet_gui.launch(sys.modules[__name__], a)


def launch_ila(a=None, parent=None):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    root = tk.Toplevel(parent) if parent else tk.Tk()
    root.title("ILA CSV  |  %s %s" % (APP_NAME, APP_VER))
    root.geometry("%dx%d" % (min(1300, root.winfo_screenwidth()-40), min(960, root.winfo_screenheight()-95)))
    root.minsize(1000, 675)
    root.configure(bg=C_BG)
    try:
        st = ttk.Style()
        st.theme_use("vista")
        st.configure("Card.TLabelframe", background=C_BG)
        st.configure("Card.TLabelframe.Label", foreground=C_HEAD, font=("Microsoft YaHei", 9, "bold"))
        st.configure("TLabel", background=C_BG)
        st.configure("TCheckbutton", background=C_BG)
        st.configure("Run.TButton", font=("Microsoft YaHei", 10, "bold"))
        st.configure("Treeview", rowheight=22, font=("Consolas", 9))
        st.configure("Treeview.Heading", font=("Microsoft YaHei", 9, "bold"))
    except Exception:
        pass

    state = {"files": [], "folder": "", "rows": [], "summary": None, "manual": False,
             "stop": False, "running": False, "cur": None}

    # ---------------- 顶部标题栏 ----------------
    head = tk.Frame(root, bg=C_HEAD, height=52)
    head.pack(fill="x")
    head.pack_propagate(False)
    tk.Label(head, text="  %s  %s" % (APP_NAME, APP_VER), bg=C_HEAD, fg="white",
             font=("Microsoft YaHei", 13, "bold")).pack(side="left", pady=10)
    tk.Label(head, text="3000 m · 双符号 · CRC16 · 汉明纠错 · 16 路交织  ",
             bg=C_HEAD, fg="#cfe0f0", font=("Microsoft YaHei", 9)).pack(side="right")

    body = tk.Frame(root, bg=C_BG)
    body.pack(fill="both", expand=True, padx=10, pady=8)

    # ---------------- 关键指标条：速率 / 误码率 / 传输延时 / 功耗 ----------------
    kbar = tk.Frame(body, bg=C_BG)
    kbar.pack(fill="x", pady=(0, 4))
    kpi_lb = {}
    for i, (key, title, col) in enumerate((("rate", "速率", "#0072BD"),
                                           ("ber", "PRBS31 纠错后误码率", "#D95319"),
                                           ("delay", "帧周期", "#77AC30"),
                                           ("power", "功耗", "#7E2F8E"))):
        card = tk.Frame(kbar, bg="white", highlightbackground="#d5dde5",
                        highlightthickness=1)
        card.grid(row=0, column=i, sticky="nsew", padx=(0, 6))
        tk.Frame(card, bg=col, width=4).pack(side="left", fill="y")
        inner = tk.Frame(card, bg="white")
        inner.pack(side="left", fill="both", expand=True, padx=(9, 10), pady=4)
        tlb = tk.Label(inner, text=title, bg="white", fg="#5a6b7c",
                       font=("Microsoft YaHei", 9), anchor="w")
        tlb.pack(fill="x")
        vlb = tk.Label(inner, text="—", bg="white", fg=col,
                       font=("Microsoft YaHei", 15, "bold"), anchor="w")
        vlb.pack(fill="x")
        slb = tk.Label(inner, text="运行后显示", bg="white", fg="#8a97a3",
                       font=("Microsoft YaHei", 8), anchor="w", justify="left",
                       wraplength=250)
        slb.pack(fill="x")
        kpi_lb[key] = (vlb, slb, col, tlb)
    for i in range(4):
        kbar.columnconfigure(i, weight=1, uniform="kpi")

    def kpi_reset():
        for key in ("rate", "ber", "delay", "power"):
            vlb, slb, col, tlb = kpi_lb[key]
            vlb.config(text="—", fg=col)
            slb.config(text="运行后显示")

    def kpi_update(s):
        for key, (title, val, sub, bad, col) in zip(
                ("rate", "ber", "delay", "power"), kpi_cards(s)):
            vlb, slb, c0, tlb = kpi_lb[key]
            tlb.config(text=title)
            vlb.config(text=val, fg="#C00000" if bad else c0)
            slb.config(text=sub)

    # 功耗参数：数据里没有电流采样，所以由用户填 V 与 mA
    prow = tk.Frame(body, bg=C_BG)
    prow.pack(fill="x", pady=(0, 6))
    ttk.Label(prow, text="功耗参数").pack(side="left", padx=(2, 8))
    v_sv = tk.StringVar(value="%g" % engine.DEFAULTS["supply_v"])
    v_ma = tk.StringVar(value=("%g" % engine.DEFAULTS["supply_ma"])
                        if engine.DEFAULTS["supply_ma"] else "")
    ttk.Label(prow, text="供电电压").pack(side="left")
    ttk.Entry(prow, textvariable=v_sv, width=6, font=("Consolas", 10)).pack(
        side="left", padx=(3, 2))
    ttk.Label(prow, text="V    ×    总电流").pack(side="left", padx=(0, 2))
    ttk.Entry(prow, textvariable=v_ma, width=6, font=("Consolas", 10)).pack(
        side="left", padx=(3, 2))
    ttk.Label(prow, text="mA").pack(side="left", padx=(0, 10))
    ttk.Label(prow, text="（电流留空时不计算功耗，单帧采集按 1551 μs 估算标称速率）",
              foreground="#888").pack(side="left")

    # 上下可拖拽分栏：上面参数、下面绘图（拖动分隔条可放大图形区）
    pw = ttk.Panedwindow(body, orient="vertical")
    pw.pack(fill="both", expand=True)
    topbox = tk.Frame(pw, bg=C_BG)
    botbox = tk.Frame(pw, bg=C_BG)
    try:
        pw.add(topbox, weight=1)
        pw.add(botbox, weight=3)
    except Exception:
        pw.add(topbox)
        pw.add(botbox)
    # 让图形区默认占大头（拖动分隔条可调）；分栏位置取参数区的实际需求高度
    def _fit_sash(*_):
        try:
            need = topbox.winfo_reqheight()
            pw.sashpos(0, max(180, need))
        except Exception:
            pass
    botbox.bind("<Map>", _fit_sash)
    for _t in (120, 400, 900, 1600):
        root.after(_t, _fit_sash)

    # ---------------- ① 数据源 ----------------
    f1 = ttk.LabelFrame(topbox, text=" ① 数据源 ", style="Card.TLabelframe")
    f1.pack(fill="x", pady=(0, 6))
    v_folder = tk.StringVar()
    ttk.Label(f1, text="数据文件夹").grid(row=0, column=0, sticky="w", padx=(8, 4), pady=6)
    ttk.Entry(f1, textvariable=v_folder, width=88).grid(row=0, column=1, padx=4, sticky="we")
    ttk.Button(f1, text="浏览文件夹…", width=13, command=lambda: pick_folder()).grid(row=0, column=2, padx=4)
    ttk.Button(f1, text="选择文件…", width=11, command=lambda: pick_files()).grid(row=0, column=3, padx=4)
    if os.path.isdir(DEMO_DIR):
        ttk.Button(f1, text="载入仿真示例", width=13, command=lambda: use_folder(DEMO_DIR)).grid(row=0, column=4, padx=(0,8))
    lb_files = ttk.Label(f1, text="未选择数据", foreground="#888")
    lb_files.grid(row=1, column=0, columnspan=4, sticky="w", padx=8, pady=(0, 6))
    f1.columnconfigure(1, weight=1)

    # ---------------- ② 配置 ----------------
    f2 = ttk.LabelFrame(topbox, text=" ② PRBS31 解调配置 · FFT 512 · CP 64 · 前导 250 · 采样率 50 MS/s ", style="Card.TLabelframe")
    f2.pack(fill="x", pady=(0, 6))
    vars_ = {}
    v_pre = tk.StringVar()
    vars_["pre_file"] = v_pre
    v_pilots = tk.StringVar(value=engine.DEFAULTS["pilots"])
    vars_["pilots"] = v_pilots

    r = 0
    ttk.Label(f2, text="前导码 txt").grid(row=r, column=0, sticky="e", padx=(8, 4), pady=3)
    ttk.Entry(f2, textvariable=v_pre).grid(row=r, column=1, columnspan=5, sticky="we", padx=4)
    ttk.Button(f2, text="浏览…", width=7, command=lambda: pick_pre()).grid(row=r, column=6, padx=(0, 8))
    r += 1
    ttk.Label(f2, text="导频位置").grid(row=r, column=0, sticky="e", padx=(8, 4), pady=3)
    e_pil = ttk.Entry(f2, textvariable=v_pilots, state="readonly", font=("Consolas", 10))
    e_pil.grid(row=r, column=1, columnspan=4, sticky="we", padx=4)
    ttk.Label(f2, text="跳过 1024 位，每帧比对 512 位载荷",
              foreground="#888").grid(row=r, column=5, columnspan=2, sticky="w")
    r += 1
    for i, (key, label, dv, wd) in enumerate(CFG_ITEMS):
        c = 0 if i % 2 == 0 else 3
        rr = r + i // 2
        ttk.Label(f2, text=label).grid(row=rr, column=c, sticky="e", padx=(8, 4), pady=3)
        v = tk.StringVar(value=str(dv))
        vars_[key] = v
        ttk.Entry(f2, textvariable=v, width=wd, font=("Consolas", 10)).grid(
            row=rr, column=c + 1, sticky="w", padx=4)
    for c in (1, 4):
        f2.columnconfigure(c, weight=1)

    # ---------------- ③ 输出 + 运行 ----------------
    f3 = ttk.LabelFrame(topbox, text=" ③ 输出与运行 ", style="Card.TLabelframe")
    f3.pack(fill="x", pady=(0, 6))
    v_out = tk.StringVar()
    v_html = tk.BooleanVar(value=True)
    ttk.Label(f3, text="输出目录").grid(row=0, column=0, sticky="e", padx=(8, 4), pady=5)
    ttk.Entry(f3, textvariable=v_out).grid(row=0, column=1, sticky="we", padx=4)
    ttk.Button(f3, text="浏览…", width=7, command=lambda: pick_out()).grid(row=0, column=2, padx=4)
    ttk.Checkbutton(f3, text="生成 HTML 报告", variable=v_html).grid(row=0, column=3, padx=(8, 2))
    ttk.Label(f3, text="（留空=数据目录）", foreground="#888").grid(
        row=0, column=4, sticky="w", padx=(2, 10))
    f3.columnconfigure(1, weight=1)

    runbar = tk.Frame(topbox, bg=C_BG)
    runbar.pack(fill="x", pady=(0, 6))
    btn_run = ttk.Button(runbar, text="▶  开始批量解调", style="Run.TButton", width=18)
    btn_run.pack(side="left")
    btn_stop = ttk.Button(runbar, text="■ 停止", width=8, state="disabled")
    btn_stop.pack(side="left", padx=8)
    pb = ttk.Progressbar(runbar, length=460, mode="determinate")
    pb.pack(side="left", padx=8)
    lb_prog = ttk.Label(runbar, text="就绪")
    lb_prog.pack(side="left")

    # ---------------- ④ 绘图对象选择（所有页共用） ----------------
    selbar = tk.Frame(botbox, bg=C_BG)
    selbar.pack(fill="x", pady=(0, 4))
    ttk.Label(selbar, text="绘图对象").pack(side="left", padx=(2, 4))
    v_sel = tk.StringVar()
    cb_sel = ttk.Combobox(selbar, textvariable=v_sel, state="readonly", width=40)
    cb_sel.pack(side="left")
    lb_sum = ttk.Label(selbar, text="（运行后显示统计）", foreground=C_HEAD,
                       font=("Microsoft YaHei", 9, "bold"))
    lb_sum.pack(side="left", padx=10)
    lb_fec = ttk.Label(botbox, text="", foreground="#D95319",
                       font=("Microsoft YaHei", 9, "bold"))
    lb_fec.pack(anchor="w", padx=4)

    # ---------------- ⑤ Notebook ----------------
    nb = ttk.Notebook(botbox)
    nb.pack(fill="both", expand=True)

    # --- 结果表 ---
    tab1 = tk.Frame(nb, bg="white")
    nb.add(tab1, text="  结果表  ")
    cols = ("组", "帧号", "通过/帧", "EVM1%", "EVM2%", "均值%", "纠正", "不可纠", "CRC失败",
            "前错bit", "后错bit", "计入bit", "定时", "CP相关", "状态")
    wrap1 = tk.Frame(tab1, bg="white")
    wrap1.pack(fill="both", expand=True)
    tv = ttk.Treeview(wrap1, columns=cols, show="headings", height=6)
    for c in cols:
        tv.heading(c, text=c)
        width = {"组":65, "帧号":100, "状态":100, "纠正":55, "定时":55}.get(c,72)
        tv.column(c, width=width, minwidth=width, anchor="center")
    hs = ttk.Scrollbar(wrap1, orient="horizontal", command=tv.xview)
    tv.configure(xscrollcommand=hs.set)
    hs.pack(side="bottom", fill="x")
    vs = ttk.Scrollbar(wrap1, orient="vertical", command=tv.yview)
    tv.configure(yscrollcommand=vs.set)
    tv.pack(side="left", fill="both", expand=True)
    vs.pack(side="right", fill="y")

    # --- 星座图 ---
    tab2 = tk.Frame(nb, bg="white")
    nb.add(tab2, text="  星座图  ")
    lb_con = ttk.Label(tab2, text="解调完成后显示；可在「结果表」页切换查看单组或全部",
                       background="white", foreground="#888")
    lb_con.pack(anchor="w", padx=8, pady=4)
    cv_con = tk.Canvas(tab2, bg="white", highlightthickness=0, height=170)
    cv_con.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    # --- 频域 ---
    tab3 = tk.Frame(nb, bg="white")
    nb.add(tab3, text="  频域分布  ")
    lb_spec = ttk.Label(tab3, text="", background="white", foreground="#888")
    lb_spec.pack(anchor="w", padx=8, pady=4)
    cv_spec = tk.Canvas(tab3, bg="white", highlightthickness=0, height=110)
    cv_spec.pack(fill="both", expand=True, padx=6)
    cv_sub = tk.Canvas(tab3, bg="white", highlightthickness=0, height=110)
    cv_sub.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    # --- 三维分布 ---
    tab35 = tk.Frame(nb, bg="white")
    nb.add(tab35, text="  三维分布  ")
    top35 = tk.Frame(tab35, bg="white")
    top35.pack(fill="x", padx=8, pady=(3, 0))
    ttk.Label(top35, text="视角", background="white").pack(side="left", padx=(0, 6))
    lb_s3 = ttk.Label(tab35, text="", background="white", foreground="#888")
    lb_s3.pack(anchor="w", padx=8, pady=(2, 0))
    s3box = tk.Frame(tab35, bg="white")
    s3box.pack(fill="both", expand=True, padx=4)
    cv_re = tk.Canvas(s3box, bg="white", highlightthickness=0, height=170)
    cv_re.pack(side="left", fill="both", expand=True)
    cv_im = tk.Canvas(s3box, bg="white", highlightthickness=0, height=170)
    cv_im.pack(side="left", fill="both", expand=True)

    def s3_view(az, el, tip=""):
        sc_re.set_view(az, el)
        sc_im.set_view(az, el)
        if tip:
            lb_s3.config(text=tip)

    for _txt, _az, _el, _tip in (
            ("默认 3D", -37.5, 30.0, "MATLAB view(3) 默认视角：看整体分布与帧间结构"),
            ("沿帧轴看", 0.0, 0.0,
             "横轴=子载波索引、纵轴=幅度：同一电平应是一条不倾斜、不弯曲的水平直线，"
             "线越细越好（厚度≈噪声），整带缓弯=残余信道曲率，整带倾斜=残余定时/相位误差"),
            ("沿子载波轴看", -90.0, 0.0,
             "横轴=第 n 帧、纵轴=幅度：各帧的条带应落在同一高度；高低错开=帧间直流/相位偏移"),
            ("俯视", -90.0, 89.0,
             "俯视只剩(帧, 子载波)网格，纵向幅度信息被完全投影掉 —— 这个角度看不出解调质量")):
        ttk.Button(top35, text=_txt, width=13,
                   command=lambda a=_az, b=_el, t=_tip: s3_view(a, b, t)).pack(side="left", padx=2)

    # --- 日志 ---
    tab4 = tk.Frame(nb, bg="white")
    nb.add(tab4, text="  日志  ")
    from payload_compare import ComparisonTab, ila_frame
    compare_page = tk.Frame(nb, bg="white", padx=6, pady=5)
    nb.add(compare_page, text="  数据对比  ")
    compare = ComparisonTab(compare_page)
    frame_map = []
    txt = tk.Text(tab4, height=4, wrap="none", font=("Consolas", 9), bg="#fbfbfb")
    txt.pack(fill="both", expand=True, padx=6, pady=6)

    def log(msg):
        txt.insert("end", msg + "\n")
        txt.see("end")
        root.update_idletasks()

    ch_con = Chart(cv_con)
    ch_spec = Chart(cv_spec)
    ch_sub = Chart(cv_sub)
    sc_re = Scatter3(cv_re, title="各帧数据频谱实部分布图", zlabel="频谱实部值")
    sc_im = Scatter3(cv_im, title="各帧数据频谱虚部分布图", zlabel="频谱虚部值")

    def current_symbols():
        """按「绘图对象」选择取符号矩阵（返回 Z、说明文字、对应记录）。"""
        ok = [r for r in state["rows"] if r.get("ok")]
        if not ok:
            return None, None, None
        if v_sel.get().startswith("全部") or not v_sel.get():
            Z = np.concatenate([r["symbols"] for r in ok], axis=0)
            return Z, "全部 %d 组 / %d 个 OFDM 符号" % (len(ok), Z.shape[0]), ok
        for r in ok:
            if r["file"] == v_sel.get():
                return r["symbols"], "%s（%d 帧 / %d 个 OFDM 符号）" % (
                    r["file"], r["frames"], r.get("nsym", r["frames"])), [r]
        return None, None, None

    def draw_all(*_):
        s = state["summary"]
        if not s:
            return
        lv = np.array(s.get("levels") or [-61, -20, 20, 61])
        Z, tag, rows_sel = current_symbols()
        if Z is None:
            return
        # 星座
        ch_con.constellation(Z, lv)
        ir0 = np.argmin(np.abs(Z.real[:, :, None] - lv[None, None, :]), axis=2)
        iq0 = np.argmin(np.abs(Z.imag[:, :, None] - lv[None, None, :]), axis=2)
        I0 = lv[ir0] + 1j * lv[iq0]
        ev_all = 100 * np.sqrt(((np.abs(Z - I0) ** 2).sum()) / ((np.abs(I0) ** 2).sum()))
        lb_con.config(text="%s ｜ %d 个符号 ｜ EVM %.3f%% ｜ 橙色十字=理想星座点 ｜ "
                           "纵轴 Q、横轴 I，电平 ±20 / ±61" % (tag, Z.size, ev_all))
        # 频域：功率谱（当前选择范围内各帧平均） + 逐子载波 EVM
        specs = [r["spec_db"] for r in (rows_sel or [])
                 if r.get("spec_db") is not None]
        if specs:
            sp = np.mean(np.array(specs), axis=0)
            pv0 = s.get("pilots") or []
            lo_b = (min(pv0) - 1) if pv0 else 10
            hi_b = max(pv0) if pv0 else 151
            sp = sp - np.median(sp[lo_b:hi_b])
            ch_spec.line([{"x": list(range(1, len(sp) + 1)), "y": list(sp), "label": "功率谱"}],
                         title="接收信号功率谱（dB，相对带内中值）",
                         xlabel="FFT bin", ylabel="dB", ylim=(-45.0, 3.0),
                         vlines=[(v, "#f0c0c0") for v in s.get("pilots", [])],
                         legend=False)
            lb_spec.config(text="有效带 bin %d~%d ｜ 红虚线=导频位置 ｜ "
                                "带外即噪声底，差距越大说明带外抑制越好" % (lo_b + 1, hi_b))
        # 子载波 EVM
        lv2 = np.array(s.get("levels") or [-61, -20, 20, 61])
        ir = np.argmin(np.abs(Z.real[:, :, None] - lv2[None, None, :]), axis=2)
        iq = np.argmin(np.abs(Z.imag[:, :, None] - lv2[None, None, :]), axis=2)
        I = lv2[ir] + 1j * lv2[iq]
        sub = 100 * np.sqrt(((np.abs(Z - I) ** 2).sum(0)) / ((np.abs(I) ** 2).sum(0)))
        ch_sub.line([{"x": s.get("data_locs", list(range(len(sub)))), "y": list(sub),
                      "label": "子载波 EVM", "markers": True}],
                    title="逐子载波 EVM（%s）" % tag, xlabel="FFT bin", ylabel="EVM / %",
                    legend=False)
        # 三维分布（各帧实部/虚部）
        sc_re.set_data([np.real(Z[i, :]) for i in range(Z.shape[0])])
        sc_im.set_data([np.imag(Z[i, :]) for i in range(Z.shape[0])])
        lb_s3.config(text="%s ｜ %d 个 OFDM 符号 × %d 子载波 ｜ 相当于 MATLAB 的 f_ds_H 实部/虚部；"
                          "左键拖动可旋转，双击复位视角" % (tag, Z.shape[0], Z.shape[1]))
        # 汇总标签
        lb_sum.config(text="文件 %d/%d ｜ 通过 %d/%d 帧 ｜ 帧号覆盖 %d/65536 ｜ 平均 EVM %s%%"
                      % (s["n_ok"], s["n_file"], s["accepted_frames"], s["frames"],
                         s["unique_ids"], fmt(s.get("ev_mean"), 4)))
        groups = s["fec_trigger_groups"]
        info = "FEC 触发组 " + ("、".join(groups[:15]) or "无")
        notes = warnings_for(s)
        lb_fec.config(text=" ｜ ".join(notes + [info]), wraplength=max(950, root.winfo_width()-50),
                      foreground="#b33f10" if notes else C_HEAD)

    def on_sel(*_):
        state["cur"] = v_sel.get()
        source = v_sel.get()
        index = next((i for i,(row,j) in enumerate(frame_map) if row["file"] == source), 0)
        compare.follow(index)
        draw_all()

    cb_sel.bind("<<ComboboxSelected>>", on_sel)
    for cv in (cv_con, cv_spec, cv_sub):
        cv.bind("<Configure>", lambda e: draw_all())

    # ---------------- 选择器回调 ----------------
    def refresh_files():
        n = len(state["files"])
        if n:
            demo = os.path.basename(state["folder"]) == "仿真示例"
            lb_files.config(text=("%s已选择 %d 个 CSV   %s  …  %s"
                            % ("【仿真波形】 " if demo else "", n, os.path.basename(state["files"][0]),
                               os.path.basename(state["files"][-1]))), foreground="#b45a16" if demo else "#007556")
        else:
            lb_files.config(text="等待采集  1M512_3000m_12_23_PRBS31_数字.csv   ｜   自定义文件名请用“选择文件”", foreground="#777")

    def detect_pre(d):
        pre = os.path.join(d, engine.PRE_NAME)
        local = os.path.join(APP_DIR, engine.PRE_NAME)
        v_pre.set(pre if os.path.isfile(pre) else (local if os.path.isfile(local) else ""))

    def use_folder(d):
        if state["running"]:
            return
        d = os.path.normpath(d)
        v_folder.set(d)
        state.update(folder=d, files=collect_files(d), manual=False)
        detect_pre(d)
        refresh_files()

    def pick_folder():
        if state["running"]:
            return
        d = filedialog.askdirectory(title="选择 PRBS31 采集目录", initialdir=state["folder"] or APP_DIR)
        if d:
            use_folder(d)

    def pick_files():
        if state["running"]:
            return
        fs = filedialog.askopenfilenames(title="选择 PRBS31 的 ILA CSV", initialdir=state["folder"] or APP_DIR,
                                         filetypes=[("CSV", "*.csv"), ("所有文件", "*.*")])
        if not fs:
            return
        state["manual"] = True
        state["files"] = sorted(list(fs), key=natkey)
        state["folder"] = os.path.dirname(state["files"][0])
        v_folder.set(state["folder"])
        detect_pre(state["folder"])
        refresh_files()

    def pick_pre():
        f = filedialog.askopenfilename(title="选择前导码 txt",
                                       filetypes=[("TXT", "*.txt"), ("所有", "*.*")])
        if f:
            v_pre.set(f)

    def pick_out():
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            v_out.set(d)

    # ---------------- 运行 ----------------
    def do_run():
        if state["running"]:
            return
        folder = os.path.normpath(v_folder.get().strip().strip('"'))
        if not os.path.isdir(folder):
            messagebox.showwarning(APP_NAME, "请先选择有效的 PRBS31 采集目录")
            return
        if folder != state["folder"]:
            use_folder(folder)
        elif not state["manual"]:
            state["files"] = collect_files(folder)
            refresh_files()
        if not state["files"]:
            messagebox.showwarning(APP_NAME, "未找到 1M512_3000m_12_23_PRBS31_数字.csv。\n自定义文件名请用“选择文件”，也可先载入仿真示例。")
            return
        cfg = {}
        try:
            for k, v in vars_.items():
                value = v.get().strip()
                if k in ("pilots", "pre_file"):
                    cfg[k] = value
                else:
                    cfg[k] = int(value) if value else engine.DEFAULTS[k]
            engine.Demod(cfg)
        except (ValueError, TypeError) as exc:
            messagebox.showwarning(APP_NAME, "请检查解调配置\n%s" % exc)
            return
        # 功耗参数（界面上手填；填 0 / 留空表示未采集）
        for key, var in (("supply_v", v_sv), ("supply_ma", v_ma)):
            try:
                cfg[key] = float(var.get().strip() or 0)
            except ValueError:
                cfg[key] = 0.0
        out = v_out.get().strip() or state["folder"]
        generate_html = v_html.get()
        files = list(state["files"])
        compare.reset()
        frame_map.clear()
        state.update(stop=False, rows=[], summary=None)
        cb_sel.set("")
        cb_sel.config(values=[])
        state["running"] = True
        btn_run.config(state="disabled")
        btn_stop.config(state="normal")
        tv.delete(*tv.get_children())
        txt.delete("1.0", "end")
        for cv in (cv_con, cv_spec, cv_sub):
            cv.delete("all")
        lb_sum.config(text="")
        lb_fec.config(text="")
        kpi_reset()
        pb.config(maximum=len(state["files"]), value=0)
        nb.select(0)
        log("PRBS31 双符号解调，处理 %d 个文件。帧号来自解码结果，与文件组号独立。" % len(files))
        log("导频位置 %s" % cfg.get("pilots"))

        def prog(i, n, r):
            pb.config(value=i)
            lb_prog.config(text="%d / %d" % (i, n))
            if r.get("ok"):
                e = r["evm"]
                acc = int(np.sum(r["frame_ok"]))
                tag = "bad" if acc < r["frames"] or r["post_errors"] else ("corr" if np.sum(r["corrected_words"]) else "ev")
                tv.insert("", "end", tags=(tag,), values=(
                    group_id(r["file"]), seq_text(r), "%d/%d" % (acc, r["frames"]),
                    fmt(e[0], 4), fmt(e[1], 4), fmt(float(np.mean(e)), 4),
                    int(np.sum(r["corrected_words"])), int(np.sum(r["rejected_words"])),
                    int(np.sum(~r["crc_ok"])), r["pre_errors"] if acc else "-", r["post_errors"] if acc else "-",
                    r["seq_bits_total"], r["shift"][0], fmt(r["cpc"][0], 4), status_text(r)))
            else:
                tv.insert("", "end", tags=("bad",), values=[group_id(r["file"])] + ["-"] * (len(cols)-2) + ["失败"])
                log("  [失败] %s  %s" % (r["file"], r.get("reason", "")))

        def work():
            try:
                rows, s = run_batch(files, cfg, out, generate_html=generate_html,
                                    on_progress=lambda i, n, r: root.after(0, lambda: prog(i, n, r)),
                                    should_stop=lambda: state["stop"],
                                    log=lambda m: root.after(0, lambda: log(m)))
                state["rows"], state["summary"] = rows, s

                def done():
                    lb_prog.config(text="%s %d/%d 文件，%.1fs"
                                   % ("已停止" if state["stop"] else "完成", s["n_file"], len(files), s["elapsed"]))
                    log("")
                    log("===== 汇总 =====")
                    log("文件 %d/%d ；帧 %d ；OFDM 符号 %d ；符号 %d"
                        % (s["n_ok"], s["n_file"], s["frames"],
                           s.get("ofdm_symbols", s["frames"]), s["symbols"]))
                    if s.get("accepted_frames") is not None:
                        log("FEC=%d：通过 %d/%d 帧，拒收 %d；纠正码字 %d，不可纠 %d"
                            % (int(s.get("fec") or 0), s["accepted_frames"], s["frames"],
                               s["rejected_frames"], s["corrected_words"], s["rejected_words"]))
                        if s.get("fec_trigger_groups"):
                            log("FEC 检错/纠错触发组：%s"
                                % "、".join(s["fec_trigger_groups"]))
                            for _t in (s.get("fec_triggered") or []):
                                log("   组 %s：纠正码字 %d，不可纠 %d，拒收帧 %d，帧号 %s，触发符号 %s"
                                    % (_t["group"], _t["corrected"], _t["rejected"],
                                       _t["rejected_frames"],
                                       ",".join(str(x) for x in _t["seqs"]) or "-",
                                       _t["symbols"] or "-"))
                        log(ber_text(s))
                        if s.get("seq_ber_ub95") is not None:
                            log("误码数 %d/%d bit ｜ 95%% 上界 < %s，99%% 上界 < %s（单侧 Clopper-Pearson）"
                                % (int(s.get("seq_post_bit_errors") or 0), int(s.get("seq_bits_total") or 0),
                                   sci_sup(s["seq_ber_ub95"]), sci_sup(s.get("seq_ber_ub99", float("nan")))))
                    for note in warnings_for(s):
                        log(note)
                    log("EVM 中位 %s%% ；均值 %s ± %s%% ；σ %s%% ；范围 %s ~ %s%%"
                        % (fmt(s.get("ev_median")), fmt(s.get("ev_mean")), fmt(s.get("ev_ci")),
                           fmt(s.get("ev_std")), fmt(s.get("ev_min")), fmt(s.get("ev_max"))))
                    log("")
                    log("===== 关键指标 =====")
                    for _t, _v, _sub, _bad, _c in kpi_cards(s):
                        log("  【%s】%s    %s" % (_t, _v, _sub))
                    ok = [r for r in rows if r.get("ok")]
                    cb_sel.config(values=["全部（汇总 %d 帧 / %d 个OFDM符号）"
                                          % (s["frames"], s.get("ofdm_symbols", s["frames"]))] +
                                         [r["file"] for r in ok])
                    if cb_sel["values"]:
                        cb_sel.current(0)
                    if s.get("detail_csv"):
                        log("逐组明细  %s" % s["detail_csv"])
                        log("逐帧统计  %s" % s["frames_csv"])
                    if s.get("report_html"):
                        log("报告：%s" % s["report_html"])
                    state["running"] = False
                    btn_run.config(state="normal")
                    btn_stop.config(state="disabled")
                    kpi_update(s)
                    frame_map.extend((r,j) for r in ok for j in range(r["frames"]))
                    def get_frame(i):
                        r,j = frame_map[i]
                        return ila_frame(r,j,group_id(r["file"]))
                    compare.reset(len(frame_map),get_frame)
                    draw_all()
                    nb.select(0 if ok else tab4)
                    if s.get("report_html") and not (a and a.auto):
                        try:
                            os.startfile(s["report_html"])
                        except Exception:
                            pass
                root.after(0, done)
            except Exception:
                err = traceback.format_exc()

                def fail():
                    log(err)
                    messagebox.showerror(APP_NAME, err)
                    btn_run.config(state="normal")
                    btn_stop.config(state="disabled")
                root.after(0, fail)
                state["running"] = False

        import threading
        threading.Thread(target=work, daemon=True).start()

    btn_run.config(command=do_run)
    btn_stop.config(command=lambda: (state.update({"stop": True}), log("正在停止…")))
    tv.tag_configure("bad", background="#ffe5e5")
    tv.tag_configure("corr", background="#fff0ca")
    log("按校验通过的 16 位帧号重建 PRBS31，拒收帧单独统计。")
    log("前导码留空时自动使用配套的 250 点前导码。")

    # ---------------- 命令行预填 ----------------
    if a is not None:
        if a.folder and os.path.isdir(a.folder):
            use_folder(a.folder)
        elif not a.folder and os.path.isdir(DATA_DIR):
            use_folder(DATA_DIR)
        if a.pilots:
            v_pilots.set(a.pilots)
        if a.pre:
            v_pre.set(a.pre)
        if a.out:
            v_out.set(a.out)
        if a.adc_avg is not None:
            vars_["adc_avg"].set(str(a.adc_avg))
        if a.supply_v is not None:
            v_sv.set(str(a.supply_v))
        if a.supply_ma is not None:
            v_ma.set(str(a.supply_ma))
        if a.auto and state["files"]:
            root.after(600, do_run)

    if parent:
        def close_ila():
            if state["running"]:
                state["stop"] = True
                root.after(150, close_ila)
            else:
                root.destroy()
        root.protocol("WM_DELETE_WINDOW", close_ila)
        return root
    root.mainloop()


# ---------------------------------------------------------------- CLI
def launch_cli(a):
    folder = a.folder
    if not folder or not os.path.isdir(folder):
        print("用法：app.exe --cli <数据文件夹> [--out 输出目录]")
        return 2
    files = collect_files(folder)
    if not files:
        print("目录里没有 1M512_3000m_12_23_PRBS31_数字.csv 文件  %s" % folder)
        return 1
    cfg = {"pilots": a.pilots} if a.pilots else {}
    if a.pre:
        cfg["pre_file"] = a.pre
    for k, v in (("fft_len", a.fft), ("cp_len", a.cp), ("adc_avg", a.adc_avg),
                 ("ns", a.ns), ("fec", a.fec),
                 ("supply_v", a.supply_v), ("supply_ma", a.supply_ma)):
        if v is not None and v != "":
            cfg[k] = float(v) if k.startswith("supply") else int(v)
    out = a.out or folder
    print("%s %s ｜ 命令行批量解调" % (APP_NAME, APP_VER))
    print("数据：%s（%d 个文件）" % (folder, len(files)))
    print("输出：%s" % out)
    print("-" * 74)
    try:
        rows, s = run_batch(files, cfg, out,
                            on_progress=lambda i, n, r: print("  %d/%d %s %s" % (
                                i, n, r["file"], status_text(r)), flush=True))
    except (OSError, ValueError) as e:
        print("解调失败  %s" % e)
        return 2
    print("")
    print("=" * 74)
    print("文件 %d/%d ；帧 %d ；OFDM 符号 %d ；符号 %d"
          % (s["n_ok"], s["n_file"], s["frames"],
             s.get("ofdm_symbols", s["frames"]), s["symbols"]))
    if s.get("accepted_frames") is not None:
        print("FEC=%d：通过 %d/%d 帧，拒收 %d；纠正码字 %d，不可纠 %d"
              % (int(s.get("fec") or 0), s["accepted_frames"], s["frames"],
                 s["rejected_frames"], s["corrected_words"], s["rejected_words"]))
        if s.get("fec_trigger_groups"):
            print("FEC 检错/纠错触发组：%s" % "、".join(s["fec_trigger_groups"]))
            for _t in (s.get("fec_triggered") or []):
                print("   组 %s：纠正码字 %d，不可纠 %d，拒收帧 %d，帧号 %s，触发符号 %s"
                      % (_t["group"], _t["corrected"], _t["rejected"], _t["rejected_frames"],
                         ",".join(str(x) for x in _t["seqs"]) or "-", _t["symbols"] or "-"))
        print(ber_text(s))
        if s.get("seq_ber_ub95") is not None:
            print("误码数 %d/%d bit ｜ 95%% 上界 < %s，99%% 上界 < %s（单侧 Clopper-Pearson）"
                  % (int(s.get("seq_post_bit_errors") or 0), int(s.get("seq_bits_total") or 0),
                     sci_sup(s["seq_ber_ub95"]), sci_sup(s.get("seq_ber_ub99", float("nan")))))
    for note in warnings_for(s):
        print(note)
    print("EVM 中位 %s%% ；均值 %s ± %s%% ；σ %s%% ；范围 %s ~ %s%%"
          % (fmt(s.get("ev_median")), fmt(s.get("ev_mean")), fmt(s.get("ev_ci")),
             fmt(s.get("ev_std")), fmt(s.get("ev_min")), fmt(s.get("ev_max"))))
    print("-" * 74)
    print("关键指标：")
    for _t, _v, _sub, _bad, _c in kpi_cards(s):
        print("  【%s】%s    %s" % (_t, _v, _sub))
    print("逐组明细  %s" % s.get("detail_csv"))
    print("逐帧统计  %s" % s.get("frames_csv"))
    print("报告：%s" % s.get("report_html"))
    return 0 if s["n_ok"] == s["n_file"] and s["frames"] else 1


def main():
    import argparse
    ap = argparse.ArgumentParser(
        prog="OFDM批量解调上位机",
        description="3000m PRBS31 双符号批量解调，按帧号重建 512 bit 参考载荷。")
    ap.add_argument("folder", nargs="?", default=None, help="数据文件夹（GUI 可预填，配合 --auto 直接开跑）")
    ap.add_argument("--cli", action="store_true", help="命令行模式，不打开界面")
    ap.add_argument("--auto", action="store_true", help="界面启动后自动开始解调")
    ap.add_argument("--out", default=None, help="输出目录（明细 CSV / HTML 报告）")
    ap.add_argument("--pilots", default=None, help="导频位置，逗号分隔 1-based")
    ap.add_argument("--pre", default=None, help="前导码 txt（不指定则自动挑选）")
    ap.add_argument("--fft", choices=[512], type=int, help="固定为 512")
    ap.add_argument("--cp", choices=[64], type=int, help="固定为 64")
    ap.add_argument("--ns", choices=[2], type=int, help="固定每帧 2 个 OFDM 符号")
    ap.add_argument("--fec", choices=[1], type=int, help="固定启用 CRC16、汉明编码、16 路交织")
    ap.add_argument("--adc-avg", default=None, type=int, help="ADC 平均点数")
    ap.add_argument("--supply-v", default=None, type=float, help="供电电压 V（算功耗用）")
    ap.add_argument("--supply-ma", default=None, type=float, help="总电流 mA（算功耗用，不填则功耗显示 —）")
    ap.add_argument("--ila", action="store_true", help="打开原 ILA CSV 批量解调")
    ap.add_argument("--tx-us",type=float,help="同步测量的同一帧发端起始时间，微秒")
    ap.add_argument("--rx-us",type=float,help="同步测量的同一帧接收完成时间，微秒")
    ap.add_argument("--ethernet",action="store_true",help="打开以太网采集面板")
    ap.add_argument("--decode",metavar="FILE",help="离线解调 OF10 二进制文件")
    ap.add_argument("--listen",metavar="LOCAL_IP",help="网卡本机 IPv4 地址，加入 OF10 组播")
    ap.add_argument("--seconds",type=float,default=0,help="首包后采集秒数，0 为持续采集")
    a = ap.parse_args()
    if a.cli or os.path.basename(sys.executable).lower() in ("ofdm_cli.exe", "ofdm批量解调_命令行版.exe"):
        if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="replace")
        if a.listen or a.decode:
            import of10, offline, threading, signal
            stop = threading.Event()
            signal.signal(signal.SIGINT, lambda *_: stop.set())
            try:
                if a.listen:
                    s = of10.capture(a.out or os.getcwd(),a.listen,stop,
                        lambda s:print("接收 %d 包  %.2f Mbps  缺包 %d  FPGA 丢弃 %d 点" %
                        (s["received"],s["mbps"],s["missing"],s["fpga_dropped"]),flush=True),a.seconds)
                    print(s["path"])
                else:
                    s = offline.analyse(a.decode,a.out,stop=stop,
                                        supply_v=a.supply_v, supply_ma=a.supply_ma,
                                        tx_us=a.tx_us,rx_us=a.rx_us)
                    print(offline.summary_text(s))
                    print(s["result_dir"])
                    if not s["frames"] or s["stopped"]:
                        sys.exit(1)
            except Exception as ex:
                print("处理失败  %s"%ex)
                sys.exit(2)
            return
        sys.exit(launch_cli(a))
    launch_gui(a)


if __name__ == "__main__":
    main()

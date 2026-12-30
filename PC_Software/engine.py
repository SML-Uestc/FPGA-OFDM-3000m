# -*- coding: utf-8 -*-
"""
engine.py —— 1M512 / 3000m Ns=2 OFDM 解调引擎（纯 numpy 实现，不依赖 scipy / MATLAB）

协议（Ns=2，3000m 2Ns pre250 版）：
    1 MS/s: 前导码 250 | CP 64 + DATA1 512 | CP 64 + DATA2 512 | 空闲 149
           -> 帧有效段 1402 点，帧周期 1551 点（1551 µs）
    每个前导码定位 Ns=2 个连续的 CP+OFDM 数据符号（DATA1 / DATA2）。

对应 MATLAB 版 prbs31_analyse.m、decode_prbs31.m 和 prbs31_ber.m
    前导码相关定位（整条记录找峰 + 0.4×max 阈值 + 归一化相关 rho>=0.55）
    -> 每帧含 Ns 个 CP+OFDM 符号 -> 49 点 ADC 中心平均 -> ±N 点精定时（每个符号单独精调）
    -> 512 点 FFT -> 导频三次样条插值均衡 -> 16-QAM 判决
    -> 解交织、扩展汉明纠错、CRC16、按已通过的帧号重建 PRBS31。
"""
import os
import re
import sys
import math
import numpy as np

# ---------------------------------------------------------------- 默认配置
DEFAULTS = {
    "scale": 50,                      # 1M 符号对应的 ADC 采样点数（fs_DAC=1MHz, fs_ADC=50MHz）
    "fft_len": 512,                   # 数据段 FFT 长度
    "cp_len": 64,                     # 循环前缀长度
    "adc_avg": 49,                    # ADC 中心平均窗长度（奇数；1=不平均）
    "timing_lo": -150,                # 精定时搜索范围（ADC 点，相对粗同步）
    "timing_hi": 50,
    "ns": 2,                          # 每个前导码后面的 OFDM 数据符号数（Ns=2：DATA1+DATA2）
    "fec": 1,                         # 固定 CRC16 + Hamming(41,34) + 16 路交织
    "max_frames": 8,                  # 单文件最多解几个物理帧（1 个物理帧 = 1 前导 + Ns 个符号）
    "pilots": "11,20,29,46,64,81,99",
    "levels": "-61,-20,20,61",        # 16-QAM 理想电平
    "fpga_levels": "-61,-20,61,20",   # FPGA map.v 的判决顺序（用于还原 0..15 标签）
    "pre_file": "",                   # 前导码 txt；留空则自动在数据目录里找
    # ---- 关键指标相关（速率 / 帧间隔 / 功耗）----
    "frame_gap": 149,                 # 帧尾空闲符号数；只在实测不到帧间隔时用于估帧周期
    "supply_v": 5.0,                  # 供电电压 V（换算功耗用）
    "supply_ma": 0.0,                 # 总电流 mA；<=0 表示未采集，功耗显示「—」
}


PRE_NAME = "preamble_data_band_10to99_pre250.txt"
BUNDLED_PRE = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), PRE_NAME)
PAYLOAD_BITS = 512

def load_preamble(path):
    """读取 16 进制前导码 txt，返回有符号浮点序列。"""
    vals = []
    with open(path, "r") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            for tok in s.replace(",", " ").split():
                vals.append(int(tok, 16))
    v = np.array(vals, dtype=np.int64)
    if v.size != 250 or np.any((v < 0) | (v > 255)) or np.ptp(v) == 0:
        raise ValueError("PRBS31 前导码应为 250 个十六进制字节，请检查 TXT")
    return np.where(v > 127, v - 256, v).astype(np.float64)


def cubic_notaknot(x, y, xq):
    """MATLAB interp1(x,y,xq,'spline') 的等价实现（not-a-knot 端点条件）。"""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    n = x.size
    xq = np.atleast_1d(np.asarray(xq, float))
    if n == 2:
        return np.interp(xq, x, y)
    h = np.diff(x)
    dy = np.diff(y)
    A = np.zeros((n, n))
    b = np.zeros(n)
    for i in range(1, n - 1):
        A[i, i - 1] = h[i - 1]
        A[i, i] = 2.0 * (h[i - 1] + h[i])
        A[i, i + 1] = h[i]
        b[i] = 6.0 * (dy[i] / h[i] - dy[i - 1] / h[i - 1])
    A[0, :3] = [h[1], -(h[0] + h[1]), h[0]]
    A[n - 1, n - 3:] = [h[n - 2], -(h[n - 2] + h[n - 3]), h[n - 3]]
    M = np.linalg.solve(A, b)
    idx = np.clip(np.searchsorted(x, xq) - 1, 0, n - 2)
    hi = h[idx]
    t = (xq - x[idx]) / hi
    a0 = 1.0 - t
    a1 = t
    return (a0 * y[idx] + a1 * y[idx + 1] +
            ((a0 ** 3 - a0) * M[idx] + (a1 ** 3 - a1) * M[idx + 1]) * hi * hi / 6.0)


def movmean_shrink(x, half):
    """MATLAB movmean(x,[half half])：端点处窗口收缩并按实际点数归一。"""
    n = x.size
    cs = np.concatenate([[0.0], np.cumsum(x)])
    cn = np.concatenate([[0.0], np.cumsum(np.ones(n))])
    i = np.arange(n)
    lo = np.maximum(0, i - half)
    hi = np.minimum(n - 1, i + half)
    return (cs[hi + 1] - cs[lo]) / (cn[hi + 1] - cn[lo])


def findpeaks(x, min_height, min_dist):
    """等价于 findpeaks(x,'MinPeakHeight',..,'MinPeakDistance',..)。"""
    if x.size < 3:
        return np.array([], dtype=int)
    cand = np.where((x[1:-1] > x[:-2]) & (x[1:-1] >= x[2:]))[0] + 1
    cand = cand[x[cand] >= min_height]
    if cand.size == 0:
        return cand
    order = cand[np.argsort(-x[cand])]
    keep = []
    for i in order:
        if all(abs(int(i) - int(j)) >= min_dist for j in keep):
            keep.append(int(i))
    return np.array(sorted(keep), dtype=int)


def read_ila(path):
    """Vivado ILA，第 4 列为过量程标志，第 5 列为无符号 10 bit ADC。"""
    with open(path, "rb") as f:
        lines = f.read().splitlines()
    if len(lines) >= 2 and b"radix" in lines[1].lower():
        lines = lines[2:]
    elif lines and not lines[0].split(b",", 1)[0].strip().isdigit():
        lines = lines[1:]
    if len(lines) < 1000:
        raise ValueError("CSV 采样点数不足")
    try:
        columns = [line.split(b",", 5)[3:5] for line in lines]
        adc = np.array([row[1] for row in columns], dtype=np.float64)
        flags = sum(row[0].strip() not in (b"0", b"00", b"0.0") for row in columns)
    except (ValueError, IndexError):
        raise ValueError("ILA CSV 每行至少需要 5 列且第 5 列必须为 ADC 采样值")
    if not np.all((adc >= 0) & (adc <= 1023) & (adc == np.floor(adc))):
        raise ValueError("第 5 列须为 0 至 1023 的无符号 10 位 ADC 整数")
    return adc, flags


def read_adc_csv(path):
    return read_ila(path)[0]


# ---------------------------------------------------------------- 解调主体
class Demod(object):
    def __init__(self, cfg=None):
        c = dict(DEFAULTS)
        if cfg:
            c.update({k: v for k, v in cfg.items() if v is not None})
        self.cfg = c
        self.scale = int(c["scale"])
        self.fft_len = int(c["fft_len"])
        self.cp_len = int(c["cp_len"])
        self.ns = int(c.get("ns") if c.get("ns") not in (None, "") else DEFAULTS["ns"])
        if self.ns != 2 or int(c["fec"]) != 1 or self.fft_len != 512 or self.cp_len != 64 or self.scale not in (50, 10):
            raise ValueError("需要 Ns=2、FEC=1、FFT=512、CP=64 和受支持的输入采样率")
        if self.scale == 10 and int(c["adc_avg"]) != 1:
            raise ValueError("10 MS/s 输入已在 FPGA 上完成 49 点求和，不应重复平均")
        if int(c["max_frames"]) < 1 or int(c["adc_avg"]) < 1:
            raise ValueError("帧数上限和 ADC 平均点数必须为正数")
        self.adc_avg = int(c["adc_avg"])
        if self.adc_avg % 2 == 0:
            raise ValueError("ADC 平均点数应为奇数，推荐使用 49")
        self.half = (self.adc_avg - 1) // 2
        self.off_lo = int(c["timing_lo"])
        self.off_hi = int(c["timing_hi"])
        if self.off_lo > self.off_hi or max(abs(self.off_lo), abs(self.off_hi)) > 2048:
            raise ValueError("请检查定时范围，上下界须在 ±2048 个 ADC 点以内")
        self.offsets = np.arange(self.off_lo, self.off_hi + 1)
        self.pilots = np.array([int(v) for v in str(c["pilots"]).replace(";", ",").split(",") if v.strip()])
        self.levels = np.array([float(v) for v in str(c["levels"]).replace(";", ",").split(",") if v.strip()])
        self.fpga_levels = np.array([float(v) for v in str(c["fpga_levels"]).replace(";", ",").split(",") if v.strip()])
        if self.pilots.tolist() != [11, 20, 29, 46, 64, 81, 99]:
            raise ValueError("导频位置须与 3000m PRBS31 发射端一致")
        lo, hi = int(self.pilots.min()), int(self.pilots.max())
        self.data_locs = np.array([k for k in range(lo, hi + 1) if k not in set(self.pilots.tolist())])
        self.train = np.arange(0, self.data_locs.size, 2)
        self.hold = np.arange(1, self.data_locs.size, 2)
        # 对应 MATLAB timing_scores。所有候选 FFT 窗口共享样条权重。
        self.weights = np.array([cubic_notaknot(self.pilots, v, self.data_locs)
                                 for v in np.eye(self.pilots.size)])
        self.pre = None
        self.pre_file = ""

    # ---- 前导码：显式指定，或自动在数据目录里找 ----
    def set_preamble(self, path=None, data_dir=None):
        cand = None
        if path:
            if not os.path.isfile(path):
                raise IOError("找不到指定的前导码文件 %s" % path)
            cand = path
        elif data_dir and os.path.isfile(os.path.join(data_dir, PRE_NAME)):
            cand = os.path.join(data_dir, PRE_NAME)
        else:
            cand = BUNDLED_PRE
        self.pre = load_preamble(cand)
        self.pre_file = cand
        return self.pre

    def resolve_preamble(self, data_dir, sample_csv=None):
        """优先使用显式指定的文件，其次是当前协议的同名文件，最后使用随程序附带的版本。"""
        self.set_preamble(self.cfg.get("pre_file") or None, data_dir)
        return self.pre_file, None

    def _timing_scores(self, samples):
        """按训练子载波 EVM 搜索精定时，留出子载波独立统计。"""
        F = np.fft.fft(samples - samples.mean(axis=1, keepdims=True), axis=1)
        h = F[:, self.pilots - 1] / (127 + 127j)
        valid = np.all(np.isfinite(h) & (np.abs(h) >= 1e-10), axis=1)
        scores = np.full(len(samples), np.inf)
        if not valid.any():
            return scores
        h = h[valid]
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            log_h = np.log(np.abs(h)) + 1j * np.unwrap(np.angle(h), axis=1)
            gain = np.exp(log_h @ self.weights[:, self.train])
            z = F[valid][:, self.data_locs[self.train] - 1] / gain
            ideal = self._decide(z).reshape(z.shape)
            q = 100 * np.sqrt((np.abs(z - ideal)**2).sum(1) / (np.abs(ideal)**2).sum(1))
            q[~np.isfinite(q) | np.any(~np.isfinite(gain) | (np.abs(gain) < 1e-10), axis=1)] = np.inf
        scores[valid] = q
        return scores

    def _equalize(self, samples, ret_F=False):
        F = np.fft.fft(samples - np.mean(samples))
        h = F[self.pilots - 1] / (127 + 127j)
        if (not np.all(np.isfinite(h))) or np.any(np.abs(h) < 1e-10):
            z = np.full(self.data_locs.size, np.nan, dtype=complex)
        else:
            log_h = np.log(np.abs(h)) + 1j * np.unwrap(np.angle(h))
            z = F[self.data_locs - 1] / np.exp(log_h @ self.weights)
        return (z, F) if ret_F else z

    def _decide(self, z):
        z = np.asarray(z).ravel()
        ir = np.argmin(np.abs(z.real[:, None] - self.levels[None, :]), axis=1)
        iq = np.argmin(np.abs(z.imag[:, None] - self.levels[None, :]), axis=1)
        return self.levels[ir] + 1j * self.levels[iq]

    def _evm(self, z):
        z = np.asarray(z).ravel()
        if z.size == 0 or not np.all(np.isfinite(z)):
            return float("nan")
        ideal = self._decide(z)
        return 100.0 * np.linalg.norm(z - ideal) / np.linalg.norm(ideal)

    def _labels(self, z):
        ir = np.argmin(np.abs(z.real[:, None] - self.fpga_levels[None, :]), axis=1)
        iq = np.argmin(np.abs(z.imag[:, None] - self.fpga_levels[None, :]), axis=1)
        return 4 * ir + iq

    # ---------------------------------------------------------- 单文件处理
    def process(self, csv_path):
        out = {"file": os.path.basename(csv_path), "ok": False, "reason": ""}
        try:
            x, otr = read_ila(csv_path)
        except Exception as e:
            out["reason"] = "读取失败: %s" % e
            return out
        return self.process_samples(x, otr, csv_path)

    def process_samples(self, x, otr=0, csv_path="UDP.of10"):
        out = dict(file=os.path.basename(csv_path), ok=False, reason="",
                   adc_min=int(x.min()), adc_max=int(x.max()), otr=int(otr))
        if self.pre is None:
            self.set_preamble(self.cfg.get("pre_file") or None, os.path.dirname(csv_path))
        pre = self.pre
        L = pre.size
        ref = pre - pre.mean()
        ns = self.ns
        span = self.cp_len + self.fft_len
        frame_active = L + ns * span          # 前导码 + Ns 个 (CP+DATA) 的有效段长度

        # ---- 1) 降采样相位搜索：整条记录找峰，只留装得下 Ns 个符号的峰 ----
        #      (对应新 MATLAB：findpeaks([0 c 0], MinPeakDistance=FRAME_ACTIVE)
        #       + c>=0.4*max(c) + 归一化相关 rho>=0.55)
        best = None
        for ph0 in range(self.scale):
            d1 = x[ph0::self.scale]
            if d1.size < frame_active:
                continue
            c = np.abs(np.convolve(d1 - d1.mean(), ref[::-1], "valid"))
            pad = np.concatenate(([0.0], c, [0.0]))
            pks = findpeaks(pad, -np.inf, min(frame_active, c.size))
            s = pks - 1                      # numpy c 的 0-based 下标（= 前导码起点在 d1 的 0-based 下标）
            if s.size == 0:
                continue
            s = s[(c[s] >= 0.4 * c.max()) & (s + frame_active <= d1.size)]
            if s.size == 0:
                continue
            W = d1[s[:, None] + np.arange(L)]
            Wc = W - W.mean(axis=1, keepdims=True)
            den = np.linalg.norm(ref) * np.sqrt((Wc ** 2).sum(axis=1))
            rho = np.abs(Wc @ ref) / np.maximum(den, 1e-12)
            s = s[rho >= 0.55]
            if s.size and (best is None or float(c[s].max()) > best[0]):
                best = (float(c[s].max()), ph0, d1, c, np.sort(s))
        if best is None:
            out["reason"] = "没找到完整双符号帧（前导码相关峰不足/不完整）"
            return out

        max_peak, ph0, data_1M, corr_abs, starts = best
        out["peaks"] = int(starts.size)
        out["phase"] = int(ph0 + 1)

        if starts.size > int(self.cfg["max_frames"]):
            out["omitted_frames"] = int(starts.size) - int(self.cfg["max_frames"])
            starts = starts[:int(self.cfg["max_frames"])]
        nf = int(starts.size)                   # 物理帧数（= 前导码个数）
        nsym = nf * ns                          # OFDM 数据符号数（DATA1/DATA2 ...）
        frame_index = np.repeat(np.arange(nf), ns)
        symbol_index = np.tile(np.arange(ns), nf)

        # 每个 OFDM 符号的数据段（1M 网格，0-based）
        dstart = starts[frame_index] + L + symbol_index * span + self.cp_len
        data_ds = data_1M[dstart[:, None] + np.arange(self.fft_len)].astype(float)

        # 粗 FFT 起点（50 MS/s 的 x 中 0-based）
        coarse = (starts[frame_index] + L + symbol_index * span + self.cp_len) * self.scale + ph0

        avg = movmean_shrink(x, self.half) if self.half else x
        N = x.size
        evm_bef = np.full(nsym, np.nan)
        evm_aft = np.full(nsym, np.nan)
        held_aft = np.full(nsym, np.nan)
        shift = np.zeros(nsym, int)
        cpc = np.full(nsym, np.nan)
        pw = []
        pilot_h = []
        Z = []
        for fi in range(nsym):
            # 未平均粗同步的 EVM（baseline）
            evm_bef[fi] = self._evm(self._equalize(data_ds[fi]))
            trial = int(coarse[fi]) + self.offsets
            valid = ((trial >= self.cp_len * self.scale + self.half) &
                     (trial + (self.fft_len - 1) * self.scale + self.half < N))
            scores = np.full(trial.shape, np.inf)
            if valid.any():
                windows = trial[valid, None] + np.arange(self.fft_len) * self.scale
                scores[valid] = self._timing_scores(avg[windows])
            best_i = int(scores.argmin())
            best_o = int(self.offsets[best_i])
            if not np.isfinite(scores[best_i]):
                out["reason"] = "第 %d 个 OFDM 符号没有可用的 FFT 窗口" % (fi + 1)
                return out
            shift[fi] = best_o
            fft0 = int(coarse[fi]) + best_o
            idx = fft0 + np.arange(self.fft_len) * self.scale
            data_ds[fi] = avg[idx]
            cp_idx = fft0 + np.arange(-self.cp_len, 0) * self.scale
            z, F = self._equalize(data_ds[fi], ret_F=True)
            evm_aft[fi] = self._evm(z)
            held_aft[fi] = self._evm(z[self.hold])
            pw.append(np.abs(F) ** 2)
            hp = F[self.pilots - 1] / (127 + 127j)
            pilot_h.append(np.abs(hp))
            tail = idx[-self.cp_len:]
            if tail.min() >= 0 and cp_idx.min() >= 0:
                cc = np.corrcoef(x[cp_idx], x[tail])
                cpc[fi] = cc[0, 1]
            Z.append(z)
        Z = np.array(Z)

        # 频谱（符号平均）与信道幅频响应（导频点，相对第一个导频）
        spec_db = None
        if pw:
            pm = np.mean(np.array(pw), axis=0)[:self.fft_len // 2]
            spec_db = 10.0 * np.log10(np.maximum(pm, 1e-12) / np.max(pm))
        pilot_db = None
        if pilot_h:
            hh = np.mean(np.array(pilot_h), axis=0)
            if np.all(np.isfinite(hh)) and hh[0] > 0:
                pilot_db = 20.0 * np.log10(np.maximum(hh, 1e-12) / hh[0])

        # 每帧两个 OFDM 符号，按传输顺序拼接 164 个 16-QAM 标签。
        lab = np.array([self._labels(z) for z in Z])
        nbin = self.data_locs.size
        out.update(ok=True, frames=nf, nsym=nsym, ns=ns, nbin=int(nbin),
                   start_sample=starts*self.scale+ph0,
                   frame_len=int(self.fft_len), cp_len=int(self.cp_len), pre_len=int(L),
                   frame_interval=np.diff(starts).astype(float) if starts.size >= 2 else np.zeros(0),
                   evm_before=evm_bef, evm=evm_aft, hold=held_aft,
                   shift=shift, cpc=cpc, symbols=Z, labels=lab,
                   pre_ncc=float(np.corrcoef(data_1M[starts[0]:starts[0] + L], pre)[0, 1]),
                   pre_pp=float(np.ptp(x[starts[0] * self.scale:(starts[0] + L) * self.scale])),
                   spec_db=spec_db, pilot_db=pilot_db)

        if self.scale == 10:
            # Keep both individual FFTs until the streaming writer has split this block.
            out["symbol_power"] = np.asarray(pw)[:, :self.fft_len // 2]
        dec = decode_tx_1223(lab)
        out.update(fec=1, payload_size=dec["payload_size"],
                   frame_ok=dec["ok"], crc_ok=dec["crc_ok"], seqs=dec["seq"],
                   corrected_words=dec["corrected_words"],
                   corrected_by_symbol=dec["corrected_by_symbol"],
                   rejected_words=dec["rejected_words"],
                   crc_rx=dec["crc_rx"], crc_calc=dec["crc_calc"],
                   pre_payload_bytes=np.packbits(dec["pre_payload"], axis=1),
                   payload_bytes=dec["payload"])
        out.update(prbs31_payload_check(dec))
        return out

    # --------------------------------------------------------- 批量 + 汇总
    def batch(self, files, progress=None):
        rows = []
        for i, f in enumerate(files):
            r = self.process(f)
            rows.append(r)
            if progress:
                progress(i + 1, len(files), r)
        return rows


def summarize(rows, cfg=None):
    """把每文件的结果汇总成总体指标。

    口径（Ns=2）：
        物理帧  = 一个前导码 + Ns 个 OFDM 数据符号（DATA1/DATA2）
        符号数  = OFDM 数据符号数 × nbin（QAM 符号总数）
        速率    = 每帧比特数 (nbin×4×Ns) / 帧周期
        误码率  = PRBS31 载荷误比特数 / (通过帧数 × 512 bit)
                  拒收帧（CRC 失败/不可纠）不计入；置信上界用单侧 Clopper-Pearson
        传输延时 = 相邻两帧前导码峰的实测间隔（1M 符号 = 1 µs）
        功耗    = 供电电压 × 总电流（用户填入；没填=未采集）
    """
    ev, hold = [], []
    ivs = []
    frames = 0            # 物理帧数（前导码个数）
    ofdm = 0              # OFDM 数据符号数（= frames × Ns）
    syms = 0              # QAM 符号数（= ofdm × nbin）
    nbin = None
    pre_len = cp_len = fft_len = 0
    ns = None
    has_fec = False
    fec_on = None
    payload_size = 0
    acc_frames = rej_frames = corr_words = rej_words = 0
    seq_err_fec = 0
    pre_bit_err = post_bit_err = 0
    for r in rows:
        if not r.get("ok"):
            continue
        nbin = r["nbin"]
        pre_len, cp_len, fft_len = r["pre_len"], r["cp_len"], r["frame_len"]
        frames += r["frames"]
        nsym = int(r.get("nsym", r["frames"] * (r.get("ns") or 1)))
        ofdm += nsym
        ns = r.get("ns", ns)
        syms += nsym * r["nbin"]
        ev.extend([v for v in r["evm"] if np.isfinite(v)])
        hold.extend([v for v in r["hold"] if np.isfinite(v)])
        if r.get("frame_ok") is not None:
            has_fec = True
            fec_on = bool(r.get("fec"))
            payload_size = int(r.get("payload_size") or 0)
            acc_frames += int(np.sum(r["frame_ok"]))
            rej_frames += int(r["frames"]) - int(np.sum(r["frame_ok"]))
            corr_words += int(np.sum(r["corrected_words"]))
            rej_words += int(np.sum(r["rejected_words"]))
            # 误码率只统计通过帧（frame_ok=True）——拒收帧（CRC 失败 / 不可纠）不计入
            _fo = np.asarray(r["frame_ok"], bool)
            _le = np.asarray(r.get("label_errors", []))
            _pe = np.asarray(r.get("pre_bit_errors", []))
            _po = np.asarray(r.get("post_bit_errors", []))
            if _le.size == _fo.size:
                seq_err_fec += int(_le[_fo].sum())
            if _pe.size == _fo.size:
                pre_bit_err += int(_pe[_fo].sum())
            if _po.size == _fo.size:
                post_bit_err += int(_po[_fo].sum())
        for v in np.ravel(r.get("frame_interval") if r.get("frame_interval") is not None else []):
            if np.isfinite(v) and v > 0:
                ivs.append(float(v))
    ev = np.array(ev, float)
    hold = np.array(hold, float)
    ivs = np.array(ivs, float)
    if ns is None:
        c0 = dict(DEFAULTS)
        c0.update({k: v for k, v in (cfg or {}).items() if v is not None})
        ns = int(c0.get("ns") or 1)
    ns = int(ns)
    s = {"n_file": len(rows), "n_ok": sum(1 for r in rows if r.get("ok")),
         "frames": frames, "ofdm_symbols": ofdm, "ns": ns,
         "nbin": nbin or 0, "symbols": syms,
         "file_errors": sum(1 for r in rows if not r.get("ok")),
         "crc_failures": sum(int(np.count_nonzero(~r["crc_ok"])) for r in rows if r.get("ok")),
         "otr_files": sum(int(r.get("otr", 0) > 0) for r in rows),
         "omitted_frames": sum(r.get("omitted_frames", 0) for r in rows),
         "mismatch_files": [r["file"] for r in rows if r.get("post_errors", 0) > 0],
         "sequence_method": "prbs31_frame_seed_skip1024"}

    # ---------------- 关键指标：速率 / 帧间隔(传输延时) / 功耗 ----------------
    c = dict(DEFAULTS)
    c.update({k: v for k, v in (cfg or {}).items() if v is not None})
    busy = float(pre_len + ns * (cp_len + fft_len))   # 一帧真正占用的 1M 符号数（前导 + Ns 个符号）
    if ivs.size:
        per = float(np.median(ivs))                   # 帧周期：实测（前导码峰间距）
        per_src = "实测"
    else:
        per = busy + float(c.get("frame_gap") or 0)   # 只有 1 帧时退回理论值
        per_src = "理论"
    bits = int((nbin or 0) * 4 * ns)                  # 每物理帧的载荷比特（Ns 个 OFDM 符号）
    s.update(bits_per_frame=bits, ns_ofdm=int(ns),
             frame_interval_us=per, interval_src=per_src,
             interval_n=int(ivs.size),
             interval_std=float(ivs.std()) if ivs.size else float("nan"),
             frame_busy_us=busy,
             frame_gap_us=max(0.0, per - busy),
             duty=(busy / per) if per > 0 else float("nan"),
             rate_mbps=(bits / per) if per > 0 else float("nan"),
             rate_nogap_mbps=(bits / busy) if busy > 0 else float("nan"))
    if not frames:
        s.update(rate_mbps=float("nan"), frame_interval_us=float("nan"), interval_src="无完整帧")
    if has_fec:
        _sl = 2 * payload_size
        _sb = 4 * _sl
        seqs = [int(q) for r in rows if r.get("ok") for q in r["seqs"] if np.isfinite(q)]
        s.update(compared_frames=acc_frames, excluded_frames=rej_frames,
                 unique_ids=len(set(seqs)), reject_rate=rej_frames / float(frames))
        s.update(fec=int(bool(fec_on)), payload_size=int(payload_size),
                 accepted_frames=int(acc_frames), rejected_frames=int(rej_frames),
                 corrected_words=int(corr_words), rejected_words=int(rej_words),
                 sequence_errors=int(seq_err_fec),
                 sequence_ser=(seq_err_fec / float(acc_frames * _sl)) if (acc_frames and _sl) else float("nan"),
                 seq_ber_before=(pre_bit_err / float(acc_frames * _sb)) if (acc_frames and _sb) else float("nan"),
                 seq_ber=(post_bit_err / float(acc_frames * _sb)) if (acc_frames and _sb) else float("nan"),
                 seq_pre_bit_errors=int(pre_bit_err), seq_post_bit_errors=int(post_bit_err),
                 payload_bits_per_frame=int(payload_size * 8),
                 net_rate_kbps=(payload_size * 8 * 1000.0 / per) if per > 0 else float("nan"))
        # 误码率分母：只算通过帧的比特数（拒收帧不计入）
        _sbits = int(acc_frames * _sb)
        s["seq_bits_total"] = _sbits
        if _sbits > 0:
            # 单侧 Clopper-Pearson 上界（任意误码数 k）：
            #   0 错: 1 - alpha^(1/n)；k>0: 解 I_{1-p}(n-k, k+1) = alpha
            s["seq_ber_ub95"] = clopper_pearson_upper(post_bit_err, _sbits, 0.95)
            s["seq_ber_ub99"] = clopper_pearson_upper(post_bit_err, _sbits, 0.99)
        # ---- 哪几组触发了 FEC 检错 / 纠错（纠正码字>0 或 不可纠码字>0 或 有拒收帧）----
        trig = []
        for r in rows:
            if not r.get("ok") or r.get("frame_ok") is None:
                continue
            cw = int(np.sum(r.get("corrected_words", [])))
            rj = int(np.sum(r.get("rejected_words", [])))
            nrejf = int(np.sum(~np.asarray(r.get("frame_ok", []), bool)))
            if cw or rj or nrejf:
                mm = re.search(r"_(\d+)\.csv$", r.get("file", ""))
                gid = mm.group(1) if mm else r.get("file", "")
                syms = ""
                cbs = r.get("corrected_by_symbol")
                if cbs is not None:
                    tt = np.asarray(cbs).sum(axis=0)
                    syms = ",".join("DATA%d" % (k + 1) for k in range(tt.size) if tt[k] > 0)
                seqs = [int(x) for x in np.asarray(r.get("seqs", [])) if np.isfinite(x)]
                trig.append({"group": gid, "file": r.get("file", ""),
                             "corrected": cw, "rejected": rj,
                             "rejected_frames": nrejf,
                             "symbols": syms, "seqs": seqs})
        s["fec_triggered"] = trig
        s["fec_trigger_groups"] = [t["group"] for t in trig]
    v = float(c.get("supply_v") or 0.0)
    ma = float(c.get("supply_ma") or 0.0)
    s.update(supply_v=v, supply_ma=ma,
             power_mw=(v * ma) if (v > 0 and ma > 0) else float("nan"))

    if ev.size:
        s.update(ev_min=float(ev.min()), ev_p10=float(np.percentile(ev, 10)),
                 ev_median=float(np.median(ev)), ev_mean=float(ev.mean()),
                 ev_p90=float(np.percentile(ev, 90)), ev_max=float(ev.max()),
                 ev_std=float(ev.std()),
                 ev_ci=float(1.96 * ev.std() / math.sqrt(ev.size)),
                 hold_median=float(np.median(hold)) if hold.size else float("nan"))
    return s

# =====================================================================
# CRC16、扩展汉明译码和与 prbs31_ber.m 一致的帧内参考统计
# =====================================================================
def _crc16_ccitt_false(data):
    """CCITT-FALSE: poly 0x1021, init 0xFFFF, MSB-first, 无输出异或。"""
    crc = 0xFFFF
    for v in data:
        crc ^= (int(v) << 8) & 0xFFFF
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) & 0xFFFF) ^ 0x1021
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def decode_tx_1223(decisions):
    """解交织、扩展汉明译码及 CRC16 校验。每两行 82 个标签构成一帧。"""
    d = np.asarray(decisions)
    if not (d.ndim == 2 and d.shape[1] == 82 and d.shape[0] % 2 == 0 and d.shape[0] > 0):
        raise ValueError("decode_tx_1223: 需要 (偶数行, 82列) 的标签矩阵")
    if np.any(d < 0) or np.any(d > 15):
        raise ValueError("decode_tx_1223: 标签必须在 0..15")
    nf = d.shape[0] // 2
    payload_size = 64
    n_labels = 2 * payload_size
    nbits = 4 * n_labels
    data_pos = np.array([i for i in range(40)
                         if (i + 1) not in (1, 2, 4, 8, 16, 32)])

    pre = np.zeros((nf, nbits), np.uint8)
    post = np.zeros((nf, nbits), np.uint8)
    ok = np.zeros(nf, bool)
    crc_ok = np.zeros(nf, bool)
    corrected = np.zeros(nf, int)
    rejected = np.zeros(nf, int)
    seq = np.full(nf, np.nan)
    crc_rx = np.zeros(nf, int)
    crc_calc = np.zeros(nf, int)
    payload = [None] * nf
    corr_sym = np.zeros((nf, 2), int)      # 纠正位落在 DATA1 / DATA2 的个数

    for f in range(nf):
        labels = d[2 * f:2 * f + 2].reshape(-1).astype(np.int64)
        # 每个标签 4 bit，MSB 在前
        b = ((labels[:, None] >> np.array([3, 2, 1, 0])) & 1).astype(np.uint8).reshape(-1)
        w = b.reshape(41, 16).T.copy()          # 16 个码字 × 41 列（列主序与 MATLAB 一致）
        pre[f] = w[:, data_pos].reshape(-1)[16:-16]
        for r in range(16):
            s = 0
            for p in np.nonzero(w[r, :40])[0]:
                s ^= int(p) + 1                  # 1-based 列号异或
            odd = int(w[r].sum()) & 1
            if s > 40 or (odd == 0 and s != 0):
                rejected[f] += 1
            elif odd:
                if s == 0:
                    s = 41                       # 整体校验位
                w[r, s - 1] ^= 1
                corrected[f] += 1
                # 位序：b 长 656 = DATA1 的 82 个标签×4bit + DATA2 的 82 个；w[r,c]=b[c*16+r]
                _bit = (s - 1) * 16 + r
                _sym = (_bit // 4) // 82
                if _sym < 2:
                    corr_sym[f, _sym] += 1
        b = w[:, data_pos].reshape(-1)
        post[f] = b[16:-16]
        ba = np.packbits(b)                          # 4-bit 标签 → 字节，高位在前
        crc = _crc16_ccitt_false(ba[:-2])
        crc_rx[f] = int(ba[-2]) * 256 + int(ba[-1])
        crc_calc[f] = int(crc)
        crc_ok[f] = (crc_rx[f] == crc_calc[f])
        ok[f] = bool(crc_ok[f] and rejected[f] == 0)
        if ok[f]:
            seq[f] = int(ba[0]) * 256 + int(ba[1])
            payload[f] = np.array(ba[2:-2], dtype=np.uint8)

    return {"nf": nf, "payload_size": payload_size, "ok": ok, "crc_ok": crc_ok,
            "corrected_words": corrected, "rejected_words": rejected, "seq": seq,
            "crc_rx": crc_rx, "crc_calc": crc_calc, "payload": payload,
            "corrected_by_symbol": corr_sym,
            "pre_payload": pre, "post_payload": post}


def prbs31_payload(seq):
    """与 data_gen.v 和 prbs31_payload.m 一致。每帧独立初始化，MSB 先行。"""
    if not 0 <= seq <= 65535 or int(seq) != seq:
        raise ValueError("帧号必须为 0..65535 的整数")
    bits = [int(b) for b in format(0x7FFF0000 | int(seq), "031b")]
    for i in range(31, 1024 + PAYLOAD_BITS):
        bits.append(bits[i - 31] ^ bits[i - 28])
    return np.array(bits[1024:], dtype=np.uint8)


def prbs31_payload_check(dec):
    """用纠错后且通过校验的帧号同时生成纠错前后的参考。拒收帧无参考。"""
    valid = dec["ok"]
    before, after, labels = [np.full(len(valid), np.nan) for _ in range(3)]
    for i in np.flatnonzero(valid):
        ref = prbs31_payload(dec["seq"][i])
        before[i] = np.count_nonzero(dec["pre_payload"][i] != ref)
        err = dec["post_payload"][i] != ref
        after[i] = np.count_nonzero(err)
        labels[i] = np.count_nonzero(err.reshape(-1, 4).any(axis=1))
    nbits = int(np.count_nonzero(valid)) * PAYLOAD_BITS
    pre = int(before[valid].sum())
    post = int(after[valid].sum())
    lab = int(labels[valid].sum())
    return dict(pre_bit_errors=before, post_bit_errors=after, label_errors=labels,
                seq_bits_total=nbits, pre_errors=pre, post_errors=post, sequence_errors=lab,
                sequence_ser=4.0 * lab / nbits if nbits else float("nan"),
                seq_ber_before=pre / nbits if nbits else float("nan"),
                seq_ber=post / nbits if nbits else float("nan"))


# =====================================================================
# 二项分布单侧置信上界：Clopper-Pearson（精确二项界）
# =====================================================================
def _betacf(a, b, x):
    """正则化不完全 Beta 的连分式（Numerical Recipes 6.4 betacf）。"""
    MAXIT = 300
    EPS = 3.0e-16
    FPMIN = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < EPS:
            break
    return h


def _betai(a, b, x):
    """正则化不完全 Beta 函数 I_x(a,b)。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                  + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def clopper_pearson_upper(k, n, conf=0.95):
    """二项比例的单侧 Clopper-Pearson 置信上界。

    解 P(X <= k | p_upper) = 1-conf（X~Binomial(n, p)）；
    k=0 时即 1 - alpha^(1/n)（alpha=1-conf），等价于常用 3/n 近似；
    这里对任意 k（含 k>0）都用精确二项 Beta 分位解，纯数值（不用工具箱）。
    """
    k = int(k); n = int(n)
    alpha = 1.0 - float(conf)
    if n <= 0:
        return float("nan")
    if k < 0:
        k = 0
    if k >= n:
        return 1.0
    if k == 0:
        return -math.expm1(math.log(alpha) / n)
    # P(X<=k | p) = I_{1-p}(n-k, k+1) 随 p 单调下降；二分求 = alpha 的根
    lo, hi = float(k) / n, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if _betai(n - k, k + 1, 1.0 - mid) > alpha:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-16 * max(1e-300, hi):
            break
    return float(hi)

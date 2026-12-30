# MATLAB 解调与误码验证

主入口 [data_analyse_3000m.m](data_analyse_3000m.m) 使用仓库自带的八帧 FPGA 仿真波形。运行环境需要 Signal Processing Toolbox 中的 `findpeaks`。从仓库根目录运行下列命令。`setup_matlab` 为本次会话加载解调函数。旧版中文 MATLAB 按 GBK 读文件时，脚本会自动在 `MATLAB/build/gbk/` 中生成兼容副本。更新仓库后重新运行该脚本。

```matlab
setup_matlab;
verify_prbs31
data_analyse_3000m
disp(result.FrameReport)
disp(result.SequenceReport)
```

- `verify_prbs31` 检查 8 帧 DAC 回环、12 帧回绕向量、帧号和载荷单错、同码字双错、连续 16 位注错以及模拟 ILA CSV。控制台应出现 `DAC_PASS`、`BER_PASS`、`CSV_PASS` 和 `WAVEFORM_PASS`。
- `result.BER` 使用独立的 `mapper_bits.txt` 作为映射参考。默认 DAC 回环含 5248 个映射位。`result.SequenceBER` 是纠错后业务载荷的误码率，默认回环含 4096 个业务位。
- `gen_preamble_band.m` 是生成工具，会在当前工作目录写出前导模板。常规运行直接读取已有文件。修改前导时，应同步更新发射 RTL、MATLAB 与上位机的三个模板，再运行 `tools/verify.py`。

## 读取 50 MS/s ILA 数据

```matlab
folder = fullfile(pwd,'PC_Software','仿真示例');
p = fullfile(folder,'1M512_3000m_12_23_PRBS31_2.csv');
r = prbs31_analyse(p,false);
[summary,details] = prbs31_batch(folder);
disp(details(:,{'Group','Seq','CRC_OK','PostBitErrors'}))
```

输入文件为两行表头的 ILA CSV，第五列为 10 位无符号 ADC 码。组号只是文件名的一部分。按文件编号筛选可使用 `prbs31_batch(folder,2,7)`，第四个参数可传入尚不存在的结果 CSV 路径。

实测时按通过校验的帧号重建参考。若有独立发送记录，可用 `prbs31_analyse(p,false,[],txSeq)` 传入与捕获顺序一致的已知发送帧号，未知行填 `NaN`。附带独立参考时，可以分析拒收帧的残余错误。拒收状态保持不变。没有可比较帧时 BER 为 `NaN`。

## 可选的旧 ILA 采集

仅在原有接收工程具备 `ad_data_2_IBUF` 和 `ad_otr_2_IBUF` 探针、ILA 深度至少 131072 时使用。将 MATLAB 加到 PATH，或在加载 Tcl 前用 `set ::env(OFDM_MATLAB) {实际的 matlab.exe 路径}` 指定。由 Vivado Hardware Manager 打开接收设备后，在仓库根目录的 Tcl 控制台执行以下命令。

```tcl
source MATLAB/capture_gap_frames.tcl
capture_status
capture_gap_frames 30
```

以太网接收工程使用 `.of10`，通过 [Python 上位机](../PC_Software/操作说明.md)采集和解调，无需执行 ILA 采集脚本。

# FPGA-OFDM-3000m

面向 3000 m 四芯铠装缆线的井地上行通信实验系统。发送 FPGA 产生可按帧号重建的 PRBS31 载荷，接收 FPGA 通过千兆以太网输出预处理后的 ADC 采样值。电脑负责定时、均衡、纠错、误码统计和可视化。

**第一次使用，建议先在电脑上解调随仓库提供的 3 帧实缆记录。** 这一步无需开发板、Vivado 或 MATLAB。看到帧号依次为 `65535 → 0 → 1`，即可核对帧号回绕、CRC 和 PRBS31 参考重建。

[快速验证](#快速验证) · [硬件与仿真](Documents/FPGA.md) · [上位机操作](PC_Software/操作说明.md) · [帧格式和统计口径](Documents/Protocol.md) · [验收记录](Documents/Validation.md)

## 快速验证

以下命令从仓库根目录运行，使用 Windows PowerShell。已有本地副本时用 `git pull --ff-only` 更新。首次从 Git 仓库获取时用 `git clone <仓库地址>`，再进入克隆目录。解压源代码 ZIP 也可直接运行，但 ZIP 不带 Git 历史。

安装自带 Tcl/Tk 的 64 位 Python，推荐 Python 3.12。新建虚拟环境并安装 NumPy。已有兼容环境可直接用对应的 `python`。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe PC_Software/cli.py --decode Test_Data/real_wrap.of10 --out results
```

打开 `results/解调_real_wrap_*/解调报告.html`，或查看同目录的 `逐帧统计.csv`。这段记录截自 3000 m 实缆测试，含 73 个 OF10 记录。预期结果为 **3 帧通过、6 个 OFDM 数据符号、载荷比较 1536 bit、纠错前后均 0 位差异、平均 EVM 约 1.3036%**。它只用于复现解调流程，不能代表整批试验的误码率。

### 打开图形上位机

```powershell
.\.venv\Scripts\python.exe PC_Software/app.py
```

1. 在“选择记录”中打开 `Test_Data/real_wrap.of10`，选择可写的保存目录，点击“开始离线解调”。
2. 点击某条逐帧结果，查看星座、频域分布和三维分布。打开“数据对比”，左图是根据通过校验的帧号重建的 64 字节发送参考，右图是实际解调载荷。
3. 点击“仿真示例”可载入另一份 XSim 数据。该仿真有意暂停了 FIFO 读取以检验恢复逻辑，预期的板端计数见[样例说明](Test_Data/README.md)。

### 一键离线自检

```powershell
.\.venv\Scripts\python.exe tools/verify.py
```

默认只读本地样例，在临时目录生成报告。末行应为 `ALL REQUESTED CHECKS PASSED`。自检包含真实帧号回绕、两种采样文件、656 个单比特注错位置、双错拒收、数据对比导出和分块边界。请保留 Python 断言。

| 扩展检查 | 附加参数 | 运行条件 |
|---|---|---|
| UDP 单播和组播回环 | `--loopback` | 使用本机回环接口，短时写入约 41 MB |
| 两个 Tk 界面、表格及图形 | `--gui` | Windows 桌面会话，使用本机模拟发送端 |
| 对比本次 XSim 输出 | `--rtl` | 先按[硬件与仿真](Documents/FPGA.md)运行两端仿真 |

可组合参数。虚拟环境中也可先执行 `$env:Path = "$PWD\.venv\Scripts;" + $env:Path`，下文的 `python` 即指该环境。

## 哪些文件用于哪一步

| 目录 | 内容与入口 |
|---|---|
| [FPGA_TX](FPGA_TX) | 固定双符号发射端，`build.tcl` 重建项目和 BIT，`sim/` 提供独立位级参考与测试台 |
| [FPGA_RX](FPGA_RX) | 接收端 RTL、时钟约束、ADC 预处理、异步 FIFO、RGMII 与 UDP，入口 `project.tcl` |
| [MATLAB](MATLAB) | XSim DAC 回环和 50 MS/s ILA CSV 解调，入口 `data_analyse_3000m.m` |
| [PC_Software](PC_Software) | Python/Tk 上位机 v1.8.3，`app.py` 为图形界面，`cli.py` 为命令行 |
| [Test_Data](Test_Data) | 实缆 PRBS31 回绕样例与预期结果 |
| [tools](tools) | `verify.py` 自动化验收，`build_windows.ps1` 可选 Windows 打包 |
| [Documents](Documents) | FPGA 工程重建、试验条件、协议及验证记录 |

## 硬件和数据链路

```text
帧号 → PRBS31 → CRC16 → 16 路缩短扩展汉明码与交织 → 16QAM
     → 导频与共轭映射 → 512 点 IFFT → 前导、双 CP、双符号 → DAC
     → 差分驱动 → 3000 m 四芯铠装缆线 → 接收调理 → 10 位 ADC
     → 49 点滑动求和 → 5 倍抽取 → FIFO → GE_0 千兆网
     → OF10 文件 → 同步、均衡、译码、逐位比对 → HTML 和 CSV
```

- FPGA 工程目标为 `xc7a100tfgg484-2`，验证环境为 Vivado 2022.2。两端板卡的引脚分配不同，烧录前应分别核对 XDC、器件型号、时钟及板上电压条件。
- 发送端基带采样率为 1 MS/s。每帧包含 250 点前导、两段 64 点 CP、两个 512 点数据符号和 149 点空闲。每 1551 μs 发送 512 位有效载荷，标称业务净速率约 330.11 kbit/s。
- 接收端从 50 MS/s 抽取至 10 MS/s。接收 FPGA 实现采样和网络传输，完整 OFDM 解调在上位机离线执行。
- 使用 GE_0 千兆网口直连电脑。电脑有线接口可设为 `192.168.1.102/24`，FPGA 源地址为 `192.168.1.10`，目的组播地址为 `239.255.30.1`，UDP 端口为 `5001`。请在对应网卡中选择该本机地址。

### 实际采集和离线解调

先按[硬件说明](Documents/FPGA.md)完成接线与编程。推荐使用图形界面的“检测连接”和“保存后自动解调”。命令行也可以分两步进行。

```powershell
python PC_Software/cli.py --listen 192.168.1.102 --seconds 10 --out results
# 将文件名换成上一条命令实际输出的 .of10 文件
python PC_Software/cli.py --decode "results/RX_实际文件名.of10" --out results
```

采集从首个有效记录开始计时，未接入板卡时会等待。使用 Ctrl+C 停止命令行采集。原始数据约 20.5 MB/s，另需预留解调报告空间。避免两个进程同时占用采集端口。

### MATLAB 解调与自检

需要 MATLAB 和 Signal Processing Toolbox。进入仓库根目录后在 MATLAB 中执行以下命令。

```matlab
setup_matlab;
verify_prbs31
data_analyse_3000m
disp(result.FrameReport)
[summary, details] = prbs31_batch(fullfile(pwd,'PC_Software','仿真示例'));
disp(summary)
```

`setup_matlab` 自动为旧版中文 MATLAB 准备本地编码副本，不修改源文件。默认回环应恢复帧号 0～7，5248 个映射位和 4096 个载荷位均一致。批量示例的文件组号为 2、7，帧号为 6、1。`.of10` 用上位机解调。`capture_gap_frames.tcl` 供带对应 ADC 探针的旧 ILA 接收工程使用，当前以太网接收工程无需该脚本。详见 [MATLAB 说明](MATLAB/README.md)。

## 可选的 Windows 打包

打包使用独立环境，已验证的组合是 Python 3.7.3、NumPy 1.19.2、PyInstaller 5.13.2。直接运行源码不需要 PyInstaller。切换到匹配的打包环境后执行下面的命令。

```powershell
python -m pip install PyInstaller==5.13.2
.\tools\build_windows.ps1
```

`PC_Software/dist/` 下的 `ofdm_gui.exe` 与 `ofdm_cli.exe` 共用示例和说明文件。分发时保留整个目录。使用新版 PyInstaller 时需先验证两份 `.spec` 的兼容性。

## 版本与发布范围

代码仓库保留可重建源文件、IP 参数、测试向量和短样例。构建缓存、可执行文件、BIT 文件、整批实缆记录和论文不纳入 Git。公开或分享前请阅读[发布说明](NOTICE.md)。项目不需要个人电脑的固定盘符、账号或 GitHub 凭据。

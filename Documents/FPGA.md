# 从源文件重建收发两端

## 开始前

本工程在 64 位 Windows、Vivado 2022.2 和器件 `xc7a100tfgg484-2` 下验证。保证 Vivado、XSim、Python 和 NumPy 在同一个 PowerShell 环境中可用。建议克隆到简短、无空格的英文路径。Vivado 生成的 IP 目录较深，长路径可能超过 Windows 路径限制。

从仓库根目录运行下面的命令。若用虚拟环境，请先将它的 `Scripts` 目录加到当前会话的 PATH。

```powershell
$env:Path = "$PWD\.venv\Scripts;" + $env:Path
Get-Command vivado.bat, xvlog.bat, xvhdl.bat, xelab.bat, xsim.bat, python
python -c "import numpy; print(numpy.__version__)"
```

收发工程分别在自己的 `build/` 目录生成工程、仿真和布线输出。重新运行构建脚本会重建相应的生成工程。应在 `rtl/`、`constraints/` 和 `ip/` 下维护源文件，修改后重新构建。不要同时在 GUI 和批处理中打开同一生成工程。

## 构建 BIT

```powershell
vivado -mode batch -source FPGA_TX/build.tcl
if ($LASTEXITCODE) { throw 'TX build failed' }
vivado -mode batch -source FPGA_RX/project.tcl
if ($LASTEXITCODE) { throw 'RX build failed' }
```

| 工程 | 生成文件 | 完成标志 |
|---|---|---|
| 发送端 | `FPGA_TX/build/bitstream/top.bit`、`top.ltx` | `TX_RELEASE_PASS` |
| 接收端 | `FPGA_RX/build/Rec_ad_UDP_10M_180_COMP.bit` | `BUILD_OK` |

发送端先调用 `create.tcl`，把四个 XCI 和 `bram_512.coe` 放入保持相对引用的生成目录，再生成 Frame_RAM、IFFT、fifo_generator_0 和 ila_0。`bitstream.tcl` 读取已生成的 IP，完成顶层综合、布局、布线和时序检查。无需复制其他电脑的 IP 产品或 Vivado 缓存。工程文件是 `FPGA_TX/build/ofdm-v6-2/ofdm-v6.xpr`，最终 BIT 以表中独立构建的路径为准。

可选复核命令 `vivado -mode batch -source FPGA_TX/inspect_timing.tcl` 读取本次布线检查点，在 `FPGA_TX/build/bitstream/` 下输出 `bus_skew.rpt`、时钟交互与 DAC 时序报告。

接收端的工程文件是 `FPGA_RX/build/Rec_ad_UDP_10M_180_COMP/Rec_ad_UDP_10M_180_COMP.xpr`。`project.tcl` 同时生成 ADC 输入建立、保持和时钟域交叉检查报告。`ad_10.sv` 在 50 MHz 内部时钟下降沿锁存 ADC 值，送往 ADC 的时钟另外提前 3.125 ns。该补偿值针对当前时钟与引脚配置。

## 不接开发板也能运行的 RTL 仿真

从刚克隆的源码开始，只需生成发送 IP、运行测试台和上位机检查。若刚完成发送端 BIT 构建，可跳过首条命令。

```powershell
vivado -mode batch -source FPGA_TX/create.tcl
if ($LASTEXITCODE) { throw 'IP creation failed' }
.\FPGA_TX\unit_test.ps1
.\FPGA_TX\simulate.ps1
.\FPGA_RX\simulate.ps1 -DacFile .\FPGA_TX\build\sim\da_out_sim_real_ip.txt
python tools/verify.py --rtl
```

1. `unit_test.ps1` 对编码器施加反压、复位和帧号回绕。关注 `ENCODER_PASS` 与 `PRBS_WRAP_PASS`。
2. `FPGA_TX/simulate.ps1` 使用本地 Vivado 生成的仿真模型。测试台逐点检查 CP、数据段和空闲段，独立 Python 参考核对映射位、载荷和 CRC。预期 `TX_PASS` 和 `DAC_LOOPBACK_PASS`。
3. `FPGA_RX/simulate.ps1` 把前 3 帧 DAC 数据转为合成的 50 MS/s ADC 激励。核心测试故意暂停 FIFO 读取，生成 `xsim.of10`。顶层测试另检查时钟、DDR 字节序和 FCS，生成 `top180.of10`。未指定 `-DacFile` 时使用仓库内 `MATLAB/da_out_sim_real_ip.txt`，可单独验证接收端。
4. `--rtl` 将本次 DAC 波形、映射向量、帧号回绕向量及接收端二进制输出与随附样例对照，并解调本次生成的 `top180.of10`。它不需要实物电缆。

## 上板前核对

- TX 对应 [top.xdc](../FPGA_TX/constraints/top.xdc)，RX 对应 [ad_10.xdc](../FPGA_RX/constraints/ad_10.xdc)。两块板的外部时钟和转换器接口应按各自约束核对，不能互换 BIT。
- 接收端使用 GE_0 的 RGMII 发送通道，PHY 按原板设计提供 TX 时钟偏移。ADC 输入外部延时按 0～7 ns 约束，DAC 输出建立和保持预算各为 20 ns。换板或更换器件后需要重新核对。
- 发送板加载 `top.bit`。需要观察发射 ILA 时，使用同次生成的 `top.ltx`。接收板加载 `Rec_ad_UDP_10M_180_COMP.bit`，无需探针文件。
- 配好实际 DAC、差分驱动、电缆、接收调理和 ADC。以太网传送采样数据，独立于井地模拟传输链路。上位机按[操作说明](../PC_Software/操作说明.md)选择网卡并检测数据。
- 仿真只检验数字行为和合成激励。时序报告针对当前约束，模拟前端、板级相位及实缆性能需要实物验证。

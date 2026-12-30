function gen_preamble_band()
%GEN_PREAMBLE_BAND  生成 250 点限带前导码（20.0 ~ 188.0 kHz），3000 m 版 / pre250 / gap150
%
%   3000 m 版（方案 A）：数据带收到 512 点 FFT 的 bin 11..99 = 19.53 ~ 191.41 kHz。
%     前导码是一段 1 MS/s 的原始时间序列，直接送 DAC，长度 = N 个采样点。
%     频域 bin 的实际频率 = k * (1e6 / N)：
%        N = 250 时 bin 间隔 4.000 kHz，所以必须按频率换算 bin 号：
%        LO = 5  -> 20.0 kHz      HI = 47 -> 188.0 kHz
%        前导码占据 20.0 ~ 188.0 kHz，落在数据带（19.53 ~ 191.41 kHz）之内，
%        带内能量占比接近 100%。
%     只把前导码长度从 400 改成 250，其余（数据带、7 导频、CP 64、gap 150）不变。
%
%   序列：采用 CAZAC（Zadoff-Chu 类）chirp，奇数长度和偶数长度分别用对应公式。
%     单位幅度 -> 带内频谱完全平坦。
%
%   输出格式（必须与工程约定一致，RTL 用 $readmemh 读取）：
%     250 行、大写两字节十六进制、只用 LF 换行、共 250*3 = 750 字节；
%     字节按有符号 8 位解释，DAC 码 = (128 - byte) mod 256。
%
%   用法：切到本文件所在目录，直接运行
%       gen_preamble_band
%
%   注意：下面三处的文件名必须与 DST 严格一致，否则收发相关峰对不上
%       (1) RTL      da_send_fifo.v  的 $readmemh('<DST>', preamble_rom)
%                    同时 PREAMBLE_LEN 必须改成 250
%       (2) 采集侧   prepare_gap_captures.m  的 refFile，以及 numel(ref)==250 的断言
%       (3) 解调侧   data_analyse_*.m 里加载前导码的 fullfile(script_dir,'<DST>')
%     另外：本文件长度变了以后，帧周期 = 250 + 64 + 512 + 150 = 976 个 1M 符号。

N   = 250;                                  % 前导码长度 = IFFT 点数
Fs  = 1e6;                                  % DAC 采样率 1 MS/s（每个 DAC 样点 1 us）
LO  = 5;                                    %  20.000 kHz
HI  = 47;                                   % 188.000 kHz（3000 m 带顶 bin 99）
M   = HI - LO + 1;                          % 43（奇数 -> 走奇数长度 CAZAC 分支）
DST = 'preamble_data_band_10to99_pre250.txt';

assert(HI < N/2, 'HI 必须小于 N/2，否则正频与负频镜像会重叠。');
assert(LO >= 1,  'LO 至少为 1，0 号 bin 是直流，必须留空。');
assert(M >= 2,   '可用 bin 数太少，请检查 LO / HI。');

m = (0:M-1).';
if mod(M,2)==0
    zc = exp(-1j*pi*mod(m.^2,     2*M)/M);  % 偶数长度
else
    zc = exp(-1j*pi*mod(m.*(m+1), 2*M)/M);  % 奇数长度 CAZAC
end

X = zeros(N,1);
X(LO+1:HI+1)     = zc;
X(N-HI+1:N-LO+1) = conj(zc(end:-1:1));      % Hermite 对称 -> 实序列
y = real(ifft(X));
y = y * (127 / max(abs(y)));

%% 量化并写文件（二进制模式，防止 Windows 把 \n 换成 \r\n）
q = round(y);
q(q >  127) =  127;
q(q < -128) = -128;
u = uint8(mod(q, 256));

fid = fopen(DST, 'wb');
if fid < 0
    error('无法写入 %s', DST);
end
fprintf(fid, '%02X\n', u);
fclose(fid);

%% 自检
P  = abs(fft(y)).^2;
P  = P / sum(P);
inband = sum(P([LO+1:HI+1, N-HI+1:N-LO+1]));

ac   = conv(y, flipud(y));                  % 非周期自相关，中心在 N
ac   = ac / max(abs(ac));
mask = true(size(ac));
mask(N-4:N+4) = false;                      % 主瓣约 4 个采样点宽
pslr = 20*log10(max(abs(ac(mask))));

info = dir(DST);
fprintf('已写出 %s\n', DST);
fprintf('  长度 %d 点 = %.1f us ；文件 %d 行 / %d 字节\n', N, N/Fs*1e6, N, info.bytes);
fprintf('  bin %d..%d -> %.3f ~ %.3f kHz（bin 间隔 %.3f kHz）\n', ...
    LO, HI, LO*1000/N, HI*1000/N, 1000/N);
fprintf('  rms = %.2f LSB，peak = %d，峰均比 = %.2f dB\n', ...
    sqrt(mean(y.^2)), max(abs(y)), 20*log10(max(abs(y))/sqrt(mean(y.^2))));
fprintf('  带内能量占比 = %.6f %%\n', inband*100);
fprintf('  自相关旁瓣（主瓣外最大）= %.2f dB\n', pslr);
end

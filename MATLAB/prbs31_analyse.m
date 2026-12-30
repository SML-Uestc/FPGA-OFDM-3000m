function [result,baseline_result] = prbs31_analyse(file_path,showPlots,tx_symbols_reference,referenceSeq)
% PRBS31 two-symbol receiver. Input is a DAC TXT or an ILA ADC CSV.
% tx_symbols_reference: independent TX labels, 82 per symbol.
% referenceSeq: independent TX frame IDs in capture order, NaN if unknown.
script_dir=fileparts(mfilename('fullpath'));
if nargin<1 || isempty(file_path), file_path='da_out_sim_real_ip.txt'; end
if nargin<2, showPlots=true; end
if nargin<3, tx_symbols_reference=[]; end
if nargin<4, referenceSeq=[]; end
file_path=char(file_path);
[folder_part,~,ext] = fileparts(file_path);
if isempty(folder_part), file_path=fullfile(script_dir,file_path); end
assert(isfile(file_path),'找不到指定的文件 %s',file_path);
fprintf('输入文件 %s\n',file_path);
%% 发射端协议，采样点数均以 1 MS/s 计
DA_freq = 1;
frame_len = 512;
CP_LEN = 64;
PREAMBLE_LEN = 250;
Ns = 2;
gap_len = 149;   % XSim 实际输出帧周期为 1551 点
SYMBOL_SPAN = CP_LEN + frame_len;
FRAME_ACTIVE = PREAMBLE_LEN + Ns*SYMBOL_SPAN;
FRAME_PERIOD = FRAME_ACTIVE + gap_len;
is_sim = strcmpi(ext,'.txt');
if is_sim
    % top_tb 导出每行一个无符号十进制 DAC 字节。还原 8 位 128 - fifo_dout。
    dac = dlmread(file_path);
    assert(size(dac,2)==1 && all(dac>=0 & dac<=255 & dac==fix(dac)), ...
        '需要单列十进制 DAC 字节。');
    data_org = 128-double(dac);
    scale = 1;
    adc_average_length = 1;
    enable_precision = false;
    precision_offsets_adc = 0;
    disp('Vivado DAC 数字回环，1 MS/s，不做 ADC 平均与定时微调。');
elseif strcmpi(ext,'.csv')
    data_import = importdata(file_path,',',2);
    assert(isstruct(data_import) && isfield(data_import,'data') && size(data_import.data,2)>=5, ...
        '需要两行表头、第 5 列为 ADC 的 ILA CSV。');
    data_org = double(data_import.data(:,5));
    assert(all(data_org>=0 & data_org<=1023 & data_org==fix(data_org)), ...
        'Expected unsigned 10-bit ADC samples in column 5.');
    scale = 50;
    adc_average_length = 49;
    enable_precision = true;
    precision_offsets_adc = -150:50;
    disp('ILA ADC 输入，50 MS/s，分别精调两个符号。');
else
    error('请输入 Vivado DAC TXT 或 ILA CSV。');
end
sample_count = numel(data_org);
fs = DA_freq*1e6*scale;
assert(all(isfinite(data_org)),'输入样点含非有限数值。');
%% === 修正：1. 直接从物理文件加载前导码 ===
disp('1. 正在加载本地物理前导码 (严格对齐 FPGA)...');

% 1. 读取你给 FPGA 烧录的那个 txt 文件
fileID = fopen(fullfile(script_dir,'preamble_data_band_10to99_pre250.txt'), 'r');
if fileID == -1
    error('找不到 preamble_data_band_10to99_pre250.txt，请确保文件在当前目录下！');
end
hex_data = textscan(fileID, '%s');
fclose(fileID);

% 2. 16进制转10进制 (0~255)
preamble_raw = hex2dec(hex_data{1});

% 3. 【关键】还原 8-bit 补码 (有符号数还原)
% 因为你在生成脚本里用了 preamble_hex(preamble_hex < 0) + 256
% 所以这里我们要把大于 127 的数减去 256 还原回负数
local_preamble = preamble_raw;
local_preamble(local_preamble > 127) = local_preamble(local_preamble > 127) - 256;

% 4. 确保是行向量
local_preamble = local_preamble(:).';

disp(['-> 成功加载物理前导码，最大值：', num2str(max(local_preamble)), '，最小值：', num2str(min(local_preamble))]);
assert(numel(local_preamble)==PREAMBLE_LEN,'本地前导码长度错误。');

%% 先在整条记录中找峰，再丢弃没有完整 DATA2 的帧，避免把截断峰的旁瓣当成前导码
ref = local_preamble-mean(local_preamble);
max_peak_val = 0;
best_phase = 1;
best_data_1M = [];
best_corr_abs = [];
for phase = 1:scale
    x = data_org(phase:scale:end).';
    if numel(x)<FRAME_ACTIVE, continue; end
    c = abs(conv(x-mean(x),fliplr(ref),'valid'));
    [~,loc] = findpeaks([0 c 0],'MinPeakDistance',min(FRAME_ACTIVE,numel(c)));
    loc = loc(:)-1;  % 完整前导码的起点
    loc = loc(reshape(c(loc),[],1)>=0.4*max(c) & loc+FRAME_ACTIVE-1<=numel(x));
    if isempty(loc), continue; end
    windows = x(loc+(0:PREAMBLE_LEN-1));
    centered = windows-mean(windows,2);
    rho = abs(centered*ref.') ./ (norm(ref)*sqrt(sum(centered.^2,2)));
    loc = loc(rho>=0.55);
    if ~isempty(loc) && max(c(loc))>max_peak_val
        max_peak_val = max(c(loc));
        best_phase = phase;
        best_data_1M = x;
        best_corr_abs = [zeros(1,PREAMBLE_LEN-1) c];
        peak_locs = sort(loc)+PREAMBLE_LEN-1;
    end
end
if isempty(best_data_1M)
    error('OFDM:NoCompleteFrame','未找到同时包含前导码、CP1、DATA1、CP2 和 DATA2 的完整帧。');
end
data_1M = best_data_1M;
corr_abs = best_corr_abs;
num_frames = numel(peak_locs);
row = num_frames*Ns;
frame_index = ceil((1:row).'/Ns);
symbol_index = repmat((1:Ns).',num_frames,1);
% peak_locs 是前导码末点。cp_base 是每个 CP 首点之前的样点。
cp_base = reshape(peak_locs(frame_index),[],1) + (symbol_index-1)*SYMBOL_SPAN;
data_ds = data_1M(cp_base+CP_LEN+(1:frame_len));
V0 = zeros(row,1);
fprintf('最佳采样相位 %d，完整物理帧 %d，OFDM 符号 %d\n',best_phase,num_frames,row);
if showPlots
    figure(100);
    plot(corr_abs); hold on; plot(peak_locs,corr_abs(peak_locs),'ro');
    title('互相关峰值与保留的完整双符号帧'); xlabel('1 MHz 采样点'); grid on;
end
%% ADC 中心平均、精同步与留出子载波验证
validateattributes(adc_average_length,{'numeric'},{'scalar','integer','positive','finite'});
assert(mod(adc_average_length,2)==1,'ADC 平均窗长度必须为奇数。');
half_window = (adc_average_length-1)/2;
data_adc_avg = double(data_org);
if half_window>0
    data_adc_avg = movmean(data_adc_avg,[half_window half_window]);
end
precision_pilots=[11 20 29 46 64 81 99];
precision_data_locs=setdiff(11:99,precision_pilots);
train_cols=1:2:numel(precision_data_locs);
holdout_cols=2:2:numel(precision_data_locs);
coarse_data_ds=data_ds; % 保存未平均的粗同步样点，作为基线
coarse_fft_start_adc=(cp_base+CP_LEN)*scale+best_phase;
precision_fft_start_adc=coarse_fft_start_adc;
precision_shift_adc=zeros(row,1);
EVM_before_percent=NaN(row,1); EVM_after_percent=NaN(row,1);
heldout_EVM_before_percent=NaN(row,1); heldout_EVM_after_percent=NaN(row,1);
precision_cp_correlation=NaN(row,1);

for precision_frame=1:row
    z0=precision_equalize(coarse_data_ds(precision_frame,:),precision_pilots,precision_data_locs);
    EVM_before_percent(precision_frame)=precision_evm(z0);
    heldout_EVM_before_percent(precision_frame)=precision_evm(z0(holdout_cols));

    offsets=unique([0 precision_offsets_adc(:).']);
    if ~enable_precision, offsets=0; end
    assert(all(isfinite(offsets) & offsets==fix(offsets)), 'ADC 偏移应为整数。');
    % Score all legal windows together, using only the training carriers.
    starts=coarse_fft_start_adc(precision_frame)+offsets(:);
    valid=starts-CP_LEN*scale-half_window>=1 & ...
        starts+(frame_len-1)*scale+half_window<=numel(data_org);
    scores=inf(numel(starts),1);
    if any(valid)
        trialIndices=starts(valid)+(0:frame_len-1)*scale;
        samples=reshape(data_adc_avg(trialIndices),[],frame_len);
        scores(valid)=timing_scores(samples,precision_pilots,precision_data_locs(train_cols));
    end
    [best_score,best_index]=min(scores);
    precision_shift_adc(precision_frame)=offsets(best_index);
    assert(isfinite(best_score),'第 %d 个 OFDM 符号未找到平均窗完整且导频有效的 FFT 窗口。',precision_frame);

    precision_fft_start_adc(precision_frame)=coarse_fft_start_adc(precision_frame)+precision_shift_adc(precision_frame);
    indices=precision_fft_start_adc(precision_frame)+(0:frame_len-1)*scale;
    data_ds(precision_frame,:)=data_adc_avg(indices).';
    cp_indices=precision_fft_start_adc(precision_frame)+(-CP_LEN:-1)*scale;
    V0(precision_frame)=mean(data_adc_avg(cp_indices));
    zrefined=precision_equalize(data_ds(precision_frame,:),precision_pilots,precision_data_locs);
    EVM_after_percent(precision_frame)=precision_evm(zrefined);
    heldout_EVM_after_percent(precision_frame)=precision_evm(zrefined(holdout_cols));
    tail_indices=indices(end-CP_LEN+1:end);
    cp_pair=corrcoef(data_org(cp_indices),data_org(tail_indices));
    precision_cp_correlation(precision_frame)=cp_pair(1,2);
end
if showPlots
    fprintf('\n===== 未平均粗同步 -> %d 点 ADC 平均及定时选择（同一幅相均衡器）=====\n',adc_average_length);
    for precision_frame=1:row
        fprintf('第%d帧 DATA%d，移动%d ADC点；全数据EVM %.4f%% -> %.4f%%；留出子载波EVM %.4f%% -> %.4f%%\n', ...
            frame_index(precision_frame),symbol_index(precision_frame),precision_shift_adc(precision_frame), ...
            EVM_before_percent(precision_frame),EVM_after_percent(precision_frame), ...
            heldout_EVM_before_percent(precision_frame),heldout_EVM_after_percent(precision_frame));
    end
    fprintf('留出子载波不参与定时选择；EVM 按最近理想星座点计算。\n');
    
    %% 时域与频域检查
    p=1;
    figure(p);
    subplot(3,1,1); plot(data_org); title('原始数据');
    for s=1:Ns
        subplot(3,1,1+s); plot(data_ds(s,:)); title(sprintf('首帧 DATA%d',s));
    end
    p=p+1;
end
%% 生成频谱；处理导频；生成星座图
%%%%%%%% 数据帧的频谱，该频谱的实部和虚部生成的星座图质量决定解码质量 %%%%%%%%
data_dropV0 = data_ds - V0; % 减去直流分量
f_ds = fft(data_dropV0, [], 2);

%%% ==================================================================== %%%
%%% 核心融合：梳状多导频 (Comb Pilots) 信道估计与样条插值均衡
%%% ==================================================================== %%%
disp('4. 正在执行 7 导频信道估计与三次样条插值均衡...');

pilot_locs = precision_pilots;
tx_pilot = 127 + 127i;
if showPlots
    pilot_freq = (pilot_locs - 1) * DA_freq * 1e6 / frame_len;
    pilot_rel_dB_all = zeros(row, length(pilot_locs));
    
    fprintf('\n===== 均衡前原始导频检查 =====\n');
    
    for r = 1:row
        % 当前帧的原始 FFT 导频
        rx_pilots = f_ds(r, pilot_locs);
    
        % 原始 FFT 幅度
        rx_amp = abs(rx_pilots);
    
        % 按发送导频 127+j127 计算信道估计
        H_pilots = rx_pilots ./ tx_pilot;
        H_amp = abs(H_pilots);
    
        % 相对第一个导频的幅度
        rel_dB = 20*log10(H_amp ./ H_amp(1));
        pilot_rel_dB_all(r, :) = rel_dB;
    
        fprintf('\n第 %d 帧 DATA%d\n',frame_index(r),symbol_index(r));
        fprintf('导频位置：       ');
        fprintf('%8d ', pilot_locs);
        fprintf('\n');
    
        fprintf('FFT 原始幅度：    ');
        fprintf('%8.3f ', rx_amp);
        fprintf('\n');
    
        fprintf('|H_pilot|：       ');
        fprintf('%8.3f ', H_amp);
        fprintf('\n');
    
        fprintf('相对第一个导频： ');
        fprintf('%8.3f ', rel_dB);
        fprintf(' dB\n');
    end
    
    % 2. 逐帧进行信道估计和样条插值均衡
    
    %% === FFT 窗口偏移敏感性检查 ===
    % 对第一帧 DATA1测试 -8 到 +8 个 1 MHz 采样点的 FFT 窗口偏移。
    % 若相对导频曲线随偏移显著变化，说明同步窗口仍需优化。
    offset_list = -8:8;
    offset_rel_dB = NaN(length(offset_list), length(pilot_locs));
    
    if row > 0 && ~isempty(peak_locs)
        fn_test = 1;
        % 保留原偏移检查图，以精调后真实ADC起点为零。
        for q=1:length(offset_list)
            test_start=precision_fft_start_adc(fn_test)+offset_list(q)*scale;
            test_indices=test_start+(0:frame_len-1)*scale;
            if test_indices(1)>half_window && test_indices(end)+half_window<=numel(data_org)
                frame_test=data_adc_avg(test_indices).';
                F_test=fft(frame_test-mean(frame_test));
                H_test=F_test(pilot_locs)./tx_pilot;
                offset_rel_dB(q,:)=20*log10(abs(H_test)./abs(H_test(1)));
            end
        end
    
        fprintf('\nFFT 窗口偏移检查（第一帧 DATA1，相对第一个导频，dB）：\n');
        fprintf('offset: ');
        fprintf('%8d ', offset_list);
        fprintf('\n');
        for k = 2:length(pilot_locs)
            fprintf('pilot %d: ', pilot_locs(k));
            fprintf('%8.3f ', offset_rel_dB(:, k));
            fprintf('\n');
        end
    
        figure(p);
        plot(offset_list, offset_rel_dB(:, 2:end), '-o', 'LineWidth', 1.2);
        xlabel('FFT 窗口偏移 / 1 MHz samples');
        ylabel('相对第一个导频幅度 / dB');
        title('FFT 窗口偏移对导频幅度的影响');
        legend(arrayfun(@(n) sprintf('导频 %d', n), pilot_locs(2:end), ...
            'UniformOutput', false), 'Location', 'best');
        grid on;
        p = p + 1;
    end
    
    
    
    %% === 均衡前导频相对幅频响应图 ===
    figure(p);
    plot(pilot_freq / 1e3, pilot_rel_dB_all.', '-o', 'LineWidth', 1.5);
    xlabel('频率 / kHz');
    ylabel('相对第一个导频幅度 / dB');
    title('均衡前导频相对幅频响应');
    grid on;
    if row > 1
        legend(arrayfun(@(n) sprintf('帧%d DATA%d',frame_index(n),symbol_index(n)), 1:row, ...
            'UniformOutput', false), 'Location', 'best');
    end
    p = p + 1;
end
f_ds_eq = f_ds;
for r = 1:row
    rx_pilots = f_ds(r, pilot_locs);
    H_pilots = rx_pilots ./ tx_pilot;
    xq = pilot_locs(1):pilot_locs(end);

    H_est = pilot_channel(pilot_locs,H_pilots,xq);

    f_ds_eq(r, xq) = f_ds(r, xq) ./ H_est;
end
f_ds = f_ds_eq; % 用均衡后的干净数据覆盖原数据

data_locs = precision_data_locs;
f_ds_H = f_ds(:, data_locs);
%% === 计算每个数据子载波的 EVM ===

ideal_levels = [-61, -20, 20, 61];

num_subcarriers = size(f_ds_H, 2);
evm_subcarrier = zeros(1, num_subcarriers);
evm_subcarrier_percent = zeros(1, num_subcarriers);
evm_subcarrier_dB = zeros(1, num_subcarriers);

for n = 1:num_subcarriers

    rx_symbols = f_ds_H(:, n);

    % 最近的理想实部和虚部电平
    [~, idx_re] = min(abs(real(rx_symbols) - ideal_levels), [], 2);
    [~, idx_im] = min(abs(imag(rx_symbols) - ideal_levels), [], 2);

    ideal_symbols = ...
        ideal_levels(idx_re).' + ...
        1i * ideal_levels(idx_im).';

    % 当前子载波的误差矢量
    error_vector = rx_symbols - ideal_symbols;

    % RMS EVM
    evm_rms = sqrt( ...
        sum(abs(error_vector).^2) / ...
        sum(abs(ideal_symbols).^2));

    evm_subcarrier(n) = evm_rms;
    evm_subcarrier_percent(n) = 100 * evm_rms;
    evm_subcarrier_dB(n) = 20 * log10(evm_rms);
end
if showPlots
    % ---- 逐帧子载波 EVM（单点判决误差 = 只有 1 个样点的 RMS EVM）----
    evm_subcarrier_frame_percent = nan(row, num_subcarriers);
    for fr = 1:row
        for n = 1:num_subcarriers
            rx1 = f_ds_H(fr, n);
            [~, ir1] = min(abs(real(rx1) - ideal_levels));
            [~, ii1] = min(abs(imag(rx1) - ideal_levels));
            id1 = ideal_levels(ir1) + 1i * ideal_levels(ii1);
            evm_subcarrier_frame_percent(fr, n) = 100 * abs(rx1 - id1) / abs(id1);
        end
    end
    
    fprintf('\n===== 每个子载波的 EVM（共 %d 个 OFDM 符号）=====\n', row);
    hdr = '子载波';
    for fr = 1:row
        hdr = [hdr sprintf('   F%d-D%d(%%)', frame_index(fr),symbol_index(fr))];
    end
    hdr = [hdr '    RMS(%)'];
    fprintf('%s\n', hdr);
    for n = 1:num_subcarriers
        fprintf('%6d', data_locs(n));
        for fr = 1:row
            fprintf(' %9.3f', evm_subcarrier_frame_percent(fr, n));
        end
        fprintf(' %9.3f\n', evm_subcarrier_percent(n));
    end
    if row >= 2
        dsp = max(evm_subcarrier_frame_percent, [], 1) - min(evm_subcarrier_frame_percent, [], 1);
        fprintf('符号间差异：中位 %.3f pp，最大 %.3f pp（@bin %d）\n', ...
            median(dsp), max(dsp), data_locs(find(dsp == max(dsp), 1)));
    end
    
    figure(p);
    plot(data_locs, evm_subcarrier_percent, '-o', ...
        'LineWidth', 1.3);
    xlabel('FFT 子载波索引');
    ylabel('EVM RMS / %');
    title('每个数据子载波的 EVM');
    grid on;
    p = p + 1;
end
f_ds_re = real(f_ds_H);
f_ds_im = imag(f_ds_H);
if showPlots
    %% 同一坐标范围对照两个符号
    figure(p);
    for s=1:Ns
        subplot(1,Ns,s);
        points = f_ds_H(symbol_index==s,:);
        scatter(real(points(:)),imag(points(:)),14,'filled'); hold on;
        [ii,qq] = meshgrid(ideal_levels);
        plot(ii(:),qq(:),'k+');
        axis equal; axis([-90 90 -90 90]); grid on;
        xlabel('I'); ylabel('Q');
        title(sprintf('DATA%d  EVM %.3f%%',s,mean(EVM_after_percent(symbol_index==s))));
    end
    p=p+1;
end
data_len=size(f_ds_H,2);
if showPlots
    figure(p)
    
    % 1. 生成颜色表：每一帧分配一个独特的 RGB 颜色
    % lines(row) 会返回一个 row 行 3 列的矩阵，每一行是一个颜色
    my_colors = lines(row);
    
    % --- 左侧：实部图 ---
    subplot(121)
    for r = 1:row
        % 关键修改：加入 my_colors(r,:) 指定颜色
        % 40 是点的大小，'o' 是空心圆
        scatter3(r*ones(1,data_len), 1:data_len, f_ds_re(r,:), 40, my_colors(r,:), 'o');
        hold on;
    end
    xlabel('OFDM 符号序号'); ylabel('子载波索引'); zlabel('频谱实部值');
    title('各符号数据频谱实部分布图');
    grid on; view(3); % 开启网格并设置标准 3D 视角
    
    % --- 右侧：虚部图 ---
    subplot(122)
    for r = 1:row
        % 同理修改颜色
        scatter3(r*ones(1,data_len), 1:data_len, f_ds_im(r,:), 40, my_colors(r,:), 'o');
        hold on;
    end
    xlabel('OFDM 符号序号'); ylabel('子载波索引'); zlabel('频谱虚部值');
    title('各符号数据频谱虚部分布图');
    grid on; view(3);
    
    p = p + 1;
end
%% 按 FPGA map.v 解映射，每个复符号输出 0~15
% 两位标签 00/01/10/11 对应幅度 -61/-20/+61/+20；实部为高两位。
fpga_levels = [-61 -20 61 20];
[~,re_index] = min(abs(f_ds_re(:)-fpga_levels),[],2);
[~,im_index] = min(abs(f_ds_im(:)-fpga_levels),[],2);
demoded = reshape(4*(re_index-1)+(im_index-1),size(f_ds_H));

if showPlots
    %% === 构造数据、导频和帧尾的独立掩码 ===
    
    demoded_full = NaN(row, 256);
    
    % 只把实际数据写入有效数据位置
    demoded_full(:, data_locs) = demoded;
    
    % 独立建立位置掩码
    pilot_mask_full = false(row, 256);
    tail_mask_full  = false(row, 256);
    data_mask_full  = false(row, 256);
    
    pilot_mask_full(:, pilot_locs) = true;
    tail_mask_full(Ns:Ns:end, 256) = true;
    data_mask_full(:, data_locs) = true;
    
    % 展平
    demoded_r = demoded_full.';
    demoded_r = demoded_r(:);
    
    pilot_mask_r = pilot_mask_full.';
    pilot_mask_r = pilot_mask_r(:);
    
    tail_mask_r = tail_mask_full.';
    tail_mask_r = tail_mask_r(:);
    
    data_mask_r = data_mask_full.';
    data_mask_r = data_mask_r(:);
    
    % 用于画图的显示值
    demod_plot = demoded_r;
    
    % 导频和帧尾只在绘图时设置显示值
    demod_plot(pilot_mask_r) = 7;
    demod_plot(tail_mask_r)  = 15;
    
    demod_x = 1:length(demod_plot);
    
    % 必须依据掩码判断类型，不能依据数值 7 或 15
    idx_pilot = find(pilot_mask_r);
    idx_ftail = find(tail_mask_r);
    idx_data  = find(data_mask_r & ~isnan(demoded_r));
    %%
    figure(p)
    scatter(demod_x(idx_data), demod_plot(idx_data), ...
        40, 'o', 'MarkerEdgeColor', [0 0.447 0.741]);
    hold on
    scatter(demod_x(idx_pilot), demod_plot(idx_pilot), ...
        90, 'r', 'd', 'filled');
    hold on
    scatter(demod_x(idx_ftail), demod_plot(idx_ftail), ...
        90, 'g', 'v', 'filled');
    
    legend('有效数据', '导频位置标识(非实测)', '帧尾位置标识(非实测)');
    xlabel('解调后波形时间轴');
    ylabel('解调十进制值');
    title('解交织前的 16-QAM 标签与导频位置');
    grid on;
    p = p+1;
end
%% 物理帧译码。先合并 DATA1 和 DATA2，再按位解交织，不能逐符号译码。
bits_per_symbol = 4;
total_symbols = numel(demoded);
total_bits = total_symbols*bits_per_symbol;
total_bits_per_frame = Ns*data_len*bits_per_symbol;
assert(total_bits_per_frame==656 && row==2*num_frames,'与发射端的双符号帧尺寸不符。');
total_points_per_frame = FRAME_PERIOD;
frame_time_s = FRAME_PERIOD/(DA_freq*1e6);
trans_rate_Mbps = total_bits_per_frame/frame_time_s/1e6;
payload_size=64;
net_rate_kbps = payload_size*8/frame_time_s/1e3;
%% 仅对独立映射参考计算译码前 BER/SER，不用译码结果反推发送数据。
% 随附的 mapper_bits.txt 来自同一次 XSim 的 FPGA 映射器输入，每行一帧。
% 按前导位置选对应行。其他采集文件只能用显式给出的独立发送参考。
mapper_path=fullfile(script_dir,'mapper_bits.txt');
if isempty(tx_symbols_reference) && is_sim && ...
        strcmpi(file_path,fullfile(script_dir,'da_out_sim_real_ip.txt')) && isfile(mapper_path)
    ref_lines = regexp(strtrim(fileread(mapper_path)),'\s+','split');
    ref_start = peak_locs(:)-PREAMBLE_LEN;  % 从 0 开始的前导起点
    if all(cellfun(@(x)numel(x)==656 && all(x=='0' | x=='1'),ref_lines)) && ...
            sample_count==numel(ref_lines)*FRAME_PERIOD && all(mod(ref_start,FRAME_PERIOD)==0)
        ref_bits = double(char(ref_lines(1+ref_start/FRAME_PERIOD)))-double('0');
        tx_symbols_reference = reshape([8 4 2 1]*reshape(ref_bits.',4,[]),data_len,row).';
    else
        warning('OFDM:ReferenceMismatch','仿真参考与 DAC 数据长度或帧位置不匹配，不统计 BER。');
    end
end
bit_errors = nan(row,1);
symbol_errors = nan(row,1);
SER=NaN; BER=NaN;
measured_symbol_errors=NaN; measured_bit_errors=NaN;
BER_method='no_tx_reference';
if ~isempty(tx_symbols_reference)
    tx_reference=double(tx_symbols_reference);
    assert(isequal(size(tx_reference),size(demoded)) && all(isfinite(tx_reference(:))) && ...
        all(tx_reference(:)>=0 & tx_reference(:)<=15 & tx_reference(:)==fix(tx_reference(:))), ...
        '发送参考必须按data_locs顺序提供0~15整数。');
    symbol_errors = sum(demoded~=tx_reference,2);
    bit_diff = bitxor(uint8(demoded),uint8(tx_reference));
    bit_errors = zeros(row,1);
    for b=1:bits_per_symbol
        bit_errors = bit_errors+sum(bitget(bit_diff,b),2);
    end
    measured_symbol_errors = sum(symbol_errors);
    measured_bit_errors = sum(bit_errors);
    SER = measured_symbol_errors/total_symbols;
    BER = measured_bit_errors/total_bits;
    BER_method = 'independent_tx_reference';
end
% An aligned mapper trace provides independent IDs even for a rejected RX frame.
if isempty(referenceSeq) && ~isempty(tx_symbols_reference)
    clean = decode_prbs31(tx_symbols_reference);
    assert(all([clean.ok]) && ~any([clean.correctedWords]), ...
        'TX reference must contain valid PRBS31 frames in capture order.');
    referenceSeq = [clean.seq].';
end
stats=prbs31_ber(demoded,referenceSeq);
rx_status='ok';
if stats.AcceptedFrames==0
    rx_status='rejected';
elseif stats.RejectedFrames>0
    rx_status='partial';
end
fprintf('\nNs=%d  %d frames  %d OFDM symbols  %d QAM  %d bits\n',Ns,num_frames,row,total_symbols,total_bits);
symbol_report = table(frame_index,symbol_index,precision_fft_start_adc,precision_shift_adc, ...
    precision_cp_correlation,EVM_after_percent,symbol_errors,bit_errors, ...
    'VariableNames',{'Frame','Data','FFTStart','Shift','CPcorr','EVM_pct','QAMErrors','BitErrors'});
if showPlots
disp(symbol_report);
for s=1:Ns
    ix = symbol_index==s;
    fprintf('DATA%d 平均 EVM %.5f%%\n',s,mean(EVM_after_percent(ix)));
end
    disp(stats.FrameReport);
    disp(stats.SequenceReport);
    fprintf('PRBS31 | CRC-16 + Hamming(41,34) + 16-way interleave\n');
    fprintf('Frames %d, accepted %d, rejected %d, corrected words %d, uncorrectable words %d\n', ...
        num_frames,stats.AcceptedFrames,stats.RejectedFrames,sum(stats.CorrectedWords),sum(stats.RejectedWords));
    fprintf('Period %d us, mapped %.3f kbit/s, payload %.3f kbit/s\n', ...
        FRAME_PERIOD,trans_rate_Mbps*1000,net_rate_kbps);
    fprintf('Compared %d frames, excluded %d frames without trusted ID\n', ...
        stats.SequenceComparedFrames,stats.SequenceExcludedFrames);
    if stats.SequenceTotalBits>0
        fprintf('PRBS31 payload before SECDED %.8g (%d/%d), after %.8g (%d/%d)\n', ...
            stats.SequenceBERBefore,stats.SequenceBitErrorsBefore,stats.SequenceTotalBits, ...
            stats.SequenceBER,stats.SequenceBitErrors,stats.SequenceTotalBits);
    else
        fprintf('No trusted PRBS31 reference. Payload BER is NaN.\n');
    end
    if isfinite(BER)
        fprintf('Independent mapped BER %.8g (%d/%d), SER %.8g\n',BER,measured_bit_errors,total_bits,SER);
    end
end
if any(stats.SequenceIDMismatch)
    warning('PRBS31:SeqMismatch','Accepted sequence number differs from external TX ID.');
end
if any(stats.SequenceReport.PostBitErrors>0 & stats.FrameOK)
    warning('PRBS31:PayloadMismatch','Accepted payload differs from PRBS31. Check source and seed.');
end
if showPlots && stats.SequenceComparedFrames>0
    pre_bit_errors=stats.SequenceReport.PreBitErrors;
    post_bit_errors=stats.SequenceReport.PostBitErrors;
    priority=post_bit_errors*513+pre_bit_errors;
    priority(~stats.SequenceReferenceValid)=-1;
    [~,show_frame]=max(priority);
    pre_labels=stats.SequenceBefore(show_frame,:);
    rx_labels=stats.SequenceDecisions;
    model=stats.SequenceReference;
    n_labels=128;
    figure(p); clf; set(gcf,'Color','w','Name','PRBS31 载荷比对','Position',[100 100 1020 540]);
    for panel=1:2
        if panel==1
            observed=pre_labels; stage='纠错前'; nerr=pre_bit_errors(show_frame);
        else
            observed=rx_labels(show_frame,:); stage='纠错后'; nerr=post_bit_errors(show_frame);
        end
        expected=model(show_frame,:);
        wrong=find(observed~=expected);
        subplot(2,1,panel);
        plot(1:n_labels,expected,'-','LineWidth',1.6,'Color',[0.10 0.33 0.59]); hold on;
        plot(1:n_labels,observed,'.','MarkerSize',10,'Color',[0.08 0.57 0.48]);
        if ~isempty(wrong)
            plot(wrong,observed(wrong),'o','MarkerSize',8,'LineWidth',1.6,'Color',[0.85 0.22 0.09]);
            legend('PRBS31 参考','接收标签','错误标签','Location','eastoutside');
        else
            legend('PRBS31 参考','接收标签','Location','eastoutside');
        end
        title(sprintf('第 %d 帧   %s   错误 %d / %d bit',show_frame,stage,nerr,8*payload_size));
        ylabel('四位标签值'); xlim([0 n_labels+1]); ylim([-1 16]); yticks(0:3:15);
        grid on; box off;
    end
    xlabel('载荷内的四位标签序号'); p=p+1;
end
%% 保存原始采样、平均后 FFT 输入及解调统计
raw_indices=precision_fft_start_adc(:)+(0:frame_len-1)*scale;
raw_frames=reshape(data_org(raw_indices(:)),size(raw_indices));
result=struct('File',file_path,'Frames',num_frames,'Status',rx_status,'Phase',best_phase, ...
    'Peaks',peak_locs,'FFTStartADC',precision_fft_start_adc,'FFTShiftADC',precision_shift_adc, ...
    'RawFrames',raw_frames,'AveragedFrames',data_ds,'ADCAverageLength',adc_average_length, ...
    'BitErrors',measured_bit_errors,'SymbolErrors',measured_symbol_errors, ...
    'Symbols',f_ds_H,'Decisions',demoded,'DataLocs',data_locs, ...
    'PilotLocs',pilot_locs,'EVMDecisionDirectedPercent',EVM_after_percent, ...
    'EVMPerCarrierPercent',evm_subcarrier_percent,'CPCorrelation',precision_cp_correlation, ...
    'HeldoutEVMBeforePercent',heldout_EVM_before_percent, ...
    'HeldoutEVMAfterPercent',heldout_EVM_after_percent, ...
    'BERMethod',BER_method,'SER',SER,'BER',BER);
fields=fieldnames(stats);
for field=1:numel(fields)
    result.(fields{field})=stats.(fields{field});
end
result.EnableFEC=true;
if ~is_sim
    result.ADCMin=min(data_org);
    result.ADCMax=max(data_org);
    result.ADCRangeFlags=nnz(data_import.data(:,4)~=0);
end
result.PayloadBitsPerFrame=payload_size*8;
result.NetRateKbps=net_rate_kbps;
result.RawRateKbps=trans_rate_Mbps*1e3;
result.Ns=Ns;
result.OFDMSymbols=row;
result.FramePeriod=FRAME_PERIOD;
result.FrameIndex=frame_index;
result.SymbolIndex=symbol_index;
result.SymbolReport=symbol_report;
result.TotalBits=total_bits;
result.Reference=tx_symbols_reference;
result.IsSimulation=is_sim;
baseline_result=struct('EVMDecisionDirectedPercent',EVM_before_percent, ...
    'RawFrames',coarse_data_ds,'FFTStartADC',coarse_fft_start_adc);
end
function z=precision_equalize(samples,pilot_locs,data_locs)
F=fft(samples-mean(samples));
h=F(pilot_locs)/(127+127i);
hd=pilot_channel(pilot_locs,h,data_locs);
if any(~isfinite(hd)) || any(abs(hd)<1e-10)
    z=NaN(1,numel(data_locs));
else
    z=F(data_locs)./hd;
end
end
function hd=pilot_channel(pilots,h,locations)
if any(~isfinite(h)) || any(abs(h)<1e-10)
    hd=NaN(size(locations));
    return;
end
log_amp=interp1(pilots,log(abs(h)),locations,'spline');
phase=interp1(pilots,unwrap(angle(h)),locations,'spline');
hd=exp(log_amp+1i*phase);
end

function e=precision_evm(z)
if any(~isfinite(z)), e=Inf; return; end
levels=[-61 -20 20 61]; z=z(:);
[~,ir]=min(abs(bsxfun(@minus,real(z),levels)),[],2);
[~,iq]=min(abs(bsxfun(@minus,imag(z),levels)),[],2);
ideal=levels(ir)+1i*levels(iq); ideal=ideal(:);
e=100*norm(z-ideal)/norm(ideal);
end

function scores=timing_scores(samples,pilots,train)
% A spline through each pilot basis vector gives the interpolation matrix.
% Interpolate log amplitude and unwrapped phase with the same weights.
F=fft(samples-mean(samples,2),[],2);
h=F(:,pilots)/(127+127i);
good=all(isfinite(h) & abs(h)>=1e-10,2);
scores=inf(size(h,1),1);
if ~any(good),return;end
h=h(good,:);
weights=spline(pilots,eye(numel(pilots)),train);
gain=exp((log(abs(h))+1i*unwrap(angle(h),[],2))*weights);
z=F(good,train)./gain;
levels=[-61 -20 20 61];
[~,a]=min(abs(real(z(:))-levels),[],2);
[~,b]=min(abs(imag(z(:))-levels),[],2);
ideal=reshape(levels(a)+1i*levels(b),size(z));
q=100*sqrt(sum(abs(z-ideal).^2,2)./sum(abs(ideal).^2,2));
q(any(~isfinite(gain) | abs(gain)<1e-10,2) | ~isfinite(q))=Inf;
scores(good)=q;
end

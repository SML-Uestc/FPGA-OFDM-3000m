function accepted = prepare_gap_captures(batchDir, first, last, accepted, finalDir, startIndex)
%PREPARE_GAP_CAPTURES 3000 m，Ns=2。一份 CSV 保存一条含完整双符号帧的 ILA 窗口。
% 1 MS/s 下为 pre250 | CP64 | DATA512 | CP64 | DATA512 | gap149。
% 50 MS/s 下两个 FFT 粗起点相差 28800 点，接收端会分别精调。
% 记录两段 CP 的相关性用于诊断。没有按 EVM、误码或 CP 质量挑选数据。
PREAMBLE_LEN = 250;
CP_LEN = 64;
SYMBOL_LEN = 512;
NS = 2;
SCALE = 50;
OUT_LEN = 131072;
P = struct('outLen',OUT_LEN,'scale',SCALE,'cp',CP_LEN*SCALE, ...
    'span',(CP_LEN+SYMBOL_LEN)*SCALE,'pre',PREAMBLE_LEN*SCALE, ...
    'active',(PREAMBLE_LEN+NS*(CP_LEN+SYMBOL_LEN))*SCALE,'gap',149*SCALE);
prefix = '1M512_3000m_12_23_PRBS31_';

validateattributes(first,{'numeric'},{'scalar','integer','positive'});
validateattributes(last,{'numeric'},{'scalar','integer','>=',first});
validateattributes(accepted,{'numeric'},{'scalar','integer','nonnegative'});
if nargin < 6 || isempty(startIndex), startIndex = -1; end   % -1: 从 finalDir 推断
validateattributes(startIndex,{'numeric'},{'scalar','integer','>=',-1});
if nargin < 5 || isempty(finalDir)
    % 3000 m：不给 finalDir 时默认就写在本脚本所在文件夹（不再落到 raw 的 batchDir）
    finalDir = fileparts(mfilename('fullpath'));
    if isempty(finalDir), finalDir = pwd; end
end
validateattributes(finalDir,{'char','string'},{'nonempty'});
finalDir = char(finalDir);
if ~isfolder(finalDir)
    [ok,msg] = mkdir(finalDir);
    assert(ok,'Cannot create output folder %s: %s',finalDir,msg);
end

% ---- 输出编号：接着 finalDir 里已有的最大编号往后排（不会被覆盖）----
if startIndex >= 0
    startBase = startIndex;
else
    startBase = 0;
    if ~isempty(finalDir)
        ex = dir(fullfile(finalDir,[prefix '*.csv']));
        for q = 1:numel(ex)
            tq = regexp(ex(q).name,['^' prefix '(\d+)\.csv$'],'tokens');
            if ~isempty(tq), startBase = max(startBase,str2double(tq{1}{1})); end
        end
    end
    if accepted > 0
        startBase = max(0,startBase-accepted);
    end
end
if startBase > 0 || accepted > 0
    fprintf('  output numbering continues from %d\n',startBase+accepted+1);
end

% ---- 本地前导码参考（必须与本文件夹的 pre250 文件一致）----
refFile = fullfile(fileparts(mfilename('fullpath')),'preamble_data_band_10to99_pre250.txt');
assert(isfile(refFile),'Missing preamble reference file: %s',refFile);
words = split(strtrim(fileread(refFile)));
ref = hex2dec(words);
assert(numel(ref)==PREAMBLE_LEN && all(ref<=255), ...
    'Expected a %d-line pre250 preamble in %s, got %d lines.',PREAMBLE_LEN,refFile,numel(ref));
ref(ref>=128) = ref(ref>=128)-256;
ref = ref-mean(ref);

logPath = fullfile(batchDir,'capture_log.csv');
newLog = ~isfile(logPath);
logId = fopen(logPath,'a');
assert(logId>=0,'Cannot open capture_log.csv');
guard = onCleanup(@() fclose(logId));
if newLog
    fprintf(logId,['attempt,output_index,status,raw_first_1based,preamble_1based_in_output,' ...
        'correlation,quiet_to_preamble_rms,nframes,ns,fft1_1based,fft2_1based,cp1_corr,cp2_corr,otr_count\n']);
end

for n = first:last
    raw = fullfile(batchDir,'raw',sprintf('raw_%04d.csv',n));
    [x,otr,trig] = readILA(raw);
    [start,pre,rho,ratio,fftPos,cpCorr,status] = locate(x,ref,P);
    outIndex = 0;
    keep = any(strcmp(status,{'ok','ok_loud_lead'}));
    if keep
        outIndex = startBase+accepted+1;
        dest = fullfile(finalDir,sprintf('%s%d.csv',prefix,outIndex));
        assert(~isfile(dest),'Refusing to overwrite existing capture: %s',dest);
        sel = start:start+OUT_LEN-1;
        writeILA(dest,trig(sel),otr(sel),x(sel));
        accepted = accepted+1;
    end
    fprintf(logId,'%d,%d,%s,%g,%g,%.5f,%.5f,%d,%d,%g,%g,%.5f,%.5f,%d\n', ...
        n,outIndex,status,start,pre,rho,ratio,keep,NS,fftPos(1),fftPos(2),cpCorr(1),cpCorr(2),nnz(otr));
end

fid = fopen(fullfile(batchDir,'accepted.txt'),'w');
assert(fid>=0,'Cannot record accepted count.');
fprintf(fid,'%d\n',accepted);
fclose(fid);
end

function [start,pre,rho,ratio,fftPos,cpCorr,status] = locate(x,ref,P)
start=NaN; pre=NaN; rho=NaN; ratio=NaN;
fftPos=[NaN NaN]; cpCorr=[NaN NaN];
status='incomplete_window';
if numel(x)<P.outLen, return; end

% 每个 ADC 起点均计算 50 点块平均。按相位分列，避免前导码跨块造成衰减。
% 对所有完整前导码先找峰，再检查 DATA2 是否放得下，避免在截断处锁到旁瓣。
s=P.scale;
cs=[0;cumsum(x-mean(x))];
av=(cs(s+1:end)-cs(1:end-s))/s;
av(end+1:ceil(numel(av)/s)*s)=0;
y=reshape(av,s,[]).';
n=numel(ref);
w=ones(n,1);
power=conv2(y.^2,w,'valid')-conv2(y,w,'valid').^2/n;
score=abs(conv2(y,flipud(ref(:)),'valid'))./(norm(ref)*sqrt(max(power,eps)));
score(power<1e-8)=0;
score=reshape(score.',[],1);
score=score(1:numel(x)-P.pre+1);
status='no_preamble';
rho=max(score);
if rho<0.55, return; end

% 一次只取一个完整物理帧。更深的 ILA 可截取 131072 点窗口，保留原 ADC 值。
status='incomplete_data2';
while true
    [peak,p]=max(score);
    if peak<0.55, return; end
    score(max(1,p-10*s):min(numel(score),p+10*s))=0;
    if p+P.active-1>numel(x), continue; end
    rho=peak;
    % 不把旧单符号流的第二个前导码当成 DATA2。
    if any(score(p+P.pre:p+P.active-P.pre)>=0.55)
        status='unexpected_preamble';
        return
    end
    start=max(1,min(p-(P.gap-10*s),numel(x)-P.outLen+1));
    pre=p-start+1;
    fftPos=pre+P.pre+P.cp+[0 P.span];
    assert(pre+P.active-1<=P.outLen,'Incomplete Ns=2 window.');
    for j=1:2
        a=start-1+fftPos(j);
        cp=x(a-P.cp:a-1);
        data=x(a:a+P.span-P.cp-1);
        if max(data)==min(data)
            status=sprintf('flat_data%d',j);
            return
        end
        tail=data(end-P.cp+1:end);
        cp=cp-mean(cp); tail=tail-mean(tail);
        cpCorr(j)=(cp.'*tail)/max(eps,norm(cp)*norm(tail));
    end
    status='ok';
    % 前一帧的尾部可以出现在窗口开头，静默程度只作记录。
    quiet=x(start:p-5*s-1);
    if numel(quiet)>=5*s
        qpower=conv((quiet-median(quiet)).^2,ones(5*s,1)/(5*s),'valid');
        ratio=sqrt(max(qpower))/max(std(x(p:p+P.pre-1)),eps);
        if ratio>0.20, status='ok_loud_lead'; end
    end
    return
end
end

function [x,otr,trig] = readILA(path)
fid = fopen(path,'rt');
assert(fid>=0,'Cannot open %s',path);
guard = onCleanup(@() fclose(fid));
names = strtrim(erase(split(string(fgetl(fid)),','),'"'));
radix = upper(strtrim(erase(split(string(fgetl(fid)),','),'"')));
names = regexprep(names,'^.*/','');
names = regexprep(names,'\[\d+(?::\d+)?\]$','');
fields = ["Sample in Buffer","Sample in Window","TRIGGER","ad_otr_2_IBUF","ad_data_2_IBUF"];
[found,col] = ismember(fields,names);
assert(all(found) && numel(names)==numel(radix),'Missing RX ILA columns in %s',path);
format = repmat({'%*s'},1,numel(names));
for j = 1:numel(col)
    k = col(j);
    base = erase(radix(k),'RADIX - ');
    if any(base==["HEX","BINARY","BIN"])
        format{k} = '%s';
    elseif any(base==["UNSIGNED","SIGNED","DECIMAL","DEC"])
        format{k} = '%f';
    else
        error('Unsupported CSV radix %s in %s',radix(k),path);
    end
end
values = textscan(fid,[format{:}],'Delimiter',',','ReturnOnError',false);
data = cell(1,5);
[~,idx] = sort(col);
for j = 1:numel(col)
    k = col(j);
    a = values{find(idx==j,1)};
    if iscell(a)
        if contains(radix(k),'HEX'), a = hex2dec(a); else, a = bin2dec(a); end
    end
    data{j} = a;
end
ticks = (0:numel(data{1})-1)';
assert(isequal(ticks,data{1},data{2}),'Expected one uninterrupted ILA window in %s',path);
trig = data{3}; otr = data{4}; x = data{5};
assert(all(ismember(trig,[0 1])) && all(ismember(otr,[0 1])) && ...
    all(x>=0 & x<=1023 & x==fix(x)) && numel(x)==numel(ticks),'Invalid ADC record in %s',path);
end

% =====================================================================
function writeILA(dest,trig,otr,x)
tmp = [tempname(fileparts(dest)) '.part'];
fid = fopen(tmp,'wt');
assert(fid>=0,'Cannot write %s',tmp);
guard = onCleanup(@() fclose(fid));
fprintf(fid,'Sample in Buffer,Sample in Window,TRIGGER,ad_otr_2_IBUF,ad_data_2_IBUF[9:0]\n');
fprintf(fid,'Radix - UNSIGNED,UNSIGNED,UNSIGNED,HEX,UNSIGNED\n');
ticks = (0:numel(x)-1)';
fprintf(fid,'%d,%d,%d,%d,%d\n',[ticks ticks trig otr x].');
[message,code] = ferror(fid);
assert(code==0,'Write failed: %s',message);
clear guard
% Windows 同卷重命名，目标已存在时失败，避免采集会话撞号覆盖。
System.IO.File.Move(tmp,dest);
end

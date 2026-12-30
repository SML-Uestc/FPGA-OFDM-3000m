function verify_prbs31()
% Run in the companion MATLAB directory. Requires Signal Processing Toolbox.
here=fileparts(mfilename('fullpath'));
r=prbs31_analyse([],false);
assert(isequal(r.SequenceNumbers,(0:7).') && all(r.FrameOK) && all(r.CRCOK));
assert(r.SequenceTotalBits==4096 && r.TotalBits==5248 && r.BER==0);
assert(r.SequenceBERBefore==0 && r.SequenceBER==0 && all(r.SequenceExternalReference));
assert(~any(r.CorrectedWords) && ~any(r.RejectedWords) && r.FramePeriod==1551);
fprintf('DAC_PASS frames=%d mapped=%d payload=%d meanEVM=%.6f maxEVM=%.6f\n', ...
    r.Frames,r.TotalBits,r.SequenceTotalBits,mean(r.EVMDecisionDirectedPercent),max(r.EVMDecisionDirectedPercent));

% The reference file is produced independently by FPGA_TX/sim/check_dac.py.
lines=regexp(strtrim(fileread(fullfile(here,'prbs_expected.mem'))),'\s+','split');
bits=double(char(lines))-48;
assert(isequal(size(bits),[12 656]));
pairs=reshape([8 4 2 1]*reshape(bits.',4,[]),82,[]).';
seq=mod((65532:65543).',65536);
s=prbs31_ber(pairs,seq);
assert(s.SequenceOK && isequal(s.SequenceNumbers,seq) && s.SequenceBERBefore==0);
s=prbs31_ber(pairs([7 8 1 2 11 12],:));
assert(isequal(s.SequenceNumbers,[65535;65532;1]) && s.SequenceOK);

% Row 2, col 3 is the first bit of the second word, in the payload.
clean=uint8(r.Decisions(1:2,:));
one=clean;
one(1,9)=bitxor(one(1,9),uint8(4));
s=prbs31_ber(one);
assert(s.CorrectedWords==1 && s.SequenceBERBefore==1/512 && s.SequenceBER==0 && s.SequenceOK);
% Error in seq bit must use the corrected ID to synthesize the reference.
header=clean;
header(1,9)=bitxor(header(1,9),uint8(8));
s=prbs31_ber(header);
assert(s.SequenceOK && s.SequenceNumbers==0 && s.CorrectedWords==1 && s.SequenceBERBefore==0);
two=one;
two(1,1)=bitxor(two(1,1),uint8(4));
s=prbs31_ber(two);
assert(s.RejectedFrames==1 && s.RejectedWords==1 && ~s.CRCOK && isempty(s.PayloadBytes));
assert(isnan(s.SequenceBER) && isnan(s.SequenceBERBefore) && s.SequenceTotalBits==0 && ~s.SequenceOK);
s=prbs31_ber(two,0);
assert(s.SequenceBitErrors==1 && s.SequenceTotalBits==512 && s.SequenceBER==1/512 && ~s.FrameOK);
s=prbs31_ber([two;one]);
assert(s.SequenceTotalBits==512 && s.SequenceExcludedFrames==1 && s.SequenceBERBefore==1/512);
s=prbs31_ber([two;one],[0;0]);
assert(s.SequenceTotalBits==1024 && s.SequenceBitErrorsBefore==2 && s.SequenceBitErrors==1);
burst=clean;
burst(1,1:4)=bitxor(burst(1,1:4),uint8(15));
s=prbs31_ber(burst);
assert(s.SequenceOK && s.CorrectedWords==16 && s.SequenceBERBefore==0);
s=prbs31_ber(clean,1);
assert(s.SequenceIDMismatch && s.SequenceBER>0 && ~s.SequenceOK);
fprintf('BER_PASS wrap skipped_index single header double mixed burst16 wrong_reference\n');

% Make two independent 50 MS/s ILA-like captures in nonconsecutive TX order.
tmp=tempname;
mkdir(tmp);
cleanup=onCleanup(@() remove_test_inputs(tmp));
dac=reshape(load(fullfile(here,'da_out_sim_real_ip.txt')),1551,[]);
for k=[7 2]
    adc=[repmat(512,1537,1);repelem(512+3*(dac(:,k)-128),50);repmat(512,51985,1)];
    assert(numel(adc)==131072 && all(adc>=0 & adc<=1023));
    name=fullfile(tmp,sprintf('1M512_3000m_12_23_PRBS31_%d.csv',9-k));
    f=fopen(name,'wt'); assert(f>=0);
    fprintf(f,'Sample in Buffer,Sample in Window,TRIGGER,ad_otr_2_IBUF,ad_data_2_IBUF[9:0]\n');
    fprintf(f,'Radix - UNSIGNED,UNSIGNED,UNSIGNED,HEX,UNSIGNED\n');
    t=0:numel(adc)-1;
    fprintf(f,'%d,%d,%d,0,%d\n',[t;t;double(t==0);adc.']);
    fclose(f);
end
[summary,detail]=prbs31_batch(tmp,1,8,fullfile(tmp,'results.csv'));
assert(summary.FileErrors==0 && summary.Accepted==2 && summary.PayloadBits==1024);
assert(summary.PreBER==0 && summary.PostBER==0 && isequal(detail.Seq,[6;1]));
assert(isequal(detail.Group,[2;7]) && all(detail.CRC_OK));
fprintf('CSV_PASS 50MS/s independent groups=2,7 seq=6,1\n');

% Recreate two measured error patterns before the receiver FFT. These
% are synthetic PRBS frames, not measured PRBS captures.
tx=r.Decisions(1:4,:);
rx=tx;
patterns={[454 650],[16 224]};
for j=1:2
    for b=patterns{j}
        label=floor((b-1)/4);
        row=2*j-1+floor(label/82);
        col=1+mod(label,82);
        rx(row,col)=double(bitxor(uint8(rx(row,col)),bitshift(uint8(8),-mod(b-1,4))));
    end
end
testWave=dac(:,1:2);
levels=[-61 -20 61 20];
for j=1:4
    X=zeros(512,1);
    X(r.PilotLocs)=127+127i;
    X(r.DataLocs)=levels(1+floor(rx(j,:)/4))+1i*levels(1+mod(rx(j,:),4));
    X(258:512)=conj(X(256:-1:2));
    y=real(ifft(X));
    y=round(100*y/max(abs(y)));
    testWave(250+576*mod(j-1,2)+(1:576),ceil(j/2))=128-[y(end-63:end);y];
end
wave=fullfile(tmp,'damaged.txt');
dlmwrite(wave,testWave(:),'precision','%d');
evalc('known=prbs31_analyse(wave,false,tx);');
evalc('unknown=prbs31_analyse(wave,false);');
assert(isequal(known.Decisions,rx) && known.BitErrors==4 && known.TotalBits==1312);
assert(isequal(known.CorrectedWords,[2;0]) && isequal(known.RejectedWords,[0;1]));
assert(isequal(known.CRCOK,[true;false]) && isequal(known.FrameOK,[true;false]));
assert(known.SequenceTotalBits==1024 && known.SequenceBitErrorsBefore==2 && known.SequenceBitErrors==1);
assert(unknown.SequenceExcludedFrames==1 && unknown.SequenceTotalBits==512);
assert(unknown.SequenceBitErrorsBefore==1 && unknown.SequenceBitErrors==0 && isnan(unknown.SequenceReport.PostBER(2)));
fprintf('WAVEFORM_PASS mapped=4/1312 known=2->1/1024 inband=1->0/512 excluded=1\n');
end

function remove_test_inputs(tmp)
for name={'damaged.txt','1M512_3000m_12_23_PRBS31_2.csv','1M512_3000m_12_23_PRBS31_7.csv','results.csv'}
    path=fullfile(tmp,name{1});
    if isfile(path), delete(path); end
end
rmdir(tmp);
end

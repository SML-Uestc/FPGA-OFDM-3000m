function [frames,pre_payload,post_payload] = decode_prbs31(decisions)
% Per-frame SECDED and CRC gate. Only accepted frames have a usable seq and payload.
assert(ismatrix(decisions) && size(decisions,2)==82 && ~isempty(decisions) ...
    && mod(size(decisions,1),2)==0,'Expected an even number of rows by 82.');
assert(isreal(decisions) && all(ismember(decisions(:),0:15)),'Invalid QAM labels.');
dataPos = setdiff(1:40,[1 2 4 8 16 32]);
empty = struct('ok',false,'crcOK',false,'correctedWords',0,'rejectedWords',0, ...
    'seq',NaN,'payload',uint8([]),'crcReceived',NaN,'crcCalculated',NaN);
frames = repmat(empty,size(decisions,1)/2,1);
% 保留所有完整帧的诊断位，独立于 CRC 和拒收门控。不可纠的码字保留其硬判决。
pre_payload=false(numel(frames),512);
post_payload=pre_payload;
for f = 1:numel(frames)
    labels = reshape(uint8(decisions(2*f-1:2*f,:)).',[],1);
    b = reshape(bitget(repmat(labels,1,4),repmat(4:-1:1,164,1)).',1,[]);
    % 逐列写入 16 行、41 列。校验位在 1、2、4、8、16、32，整体偶校验在 41。
    w = reshape(b,16,41);
    uncorrected=reshape(w(:,dataPos).',1,[]);
    pre_payload(f,:)=uncorrected(17:end-16);
    for r = 1:16
        s = uint8(0);
        for p = find(w(r,1:40))
            s = bitxor(s,uint8(p));
        end
        odd = mod(sum(w(r,:)),2);
        if s>40 || (~odd && s~=0)
            frames(f).rejectedWords = frames(f).rejectedWords+1;
        elseif odd
            if s==0, s=41; end
            w(r,s) = 1-w(r,s);
            frames(f).correctedWords = frames(f).correctedWords+1;
        end
    end
    b = reshape(w(:,dataPos).',1,[]);
    post_payload(f,:)=b(17:end-16);
    bytes = uint8(2.^(7:-1:0)*double(reshape(b,8,[])));
    % CCITT-FALSE，帧号和载荷按高位在前计算，0x1021，初值 0xFFFF。
    crc = uint16(65535);
    for v = bytes(1:end-2)
        crc = bitxor(crc,bitshift(uint16(v),8));
        for k=1:8
            high = bitget(crc,16);
            crc = bitshift(crc,1);
            if high, crc = bitxor(crc,uint16(4129)); end
        end
    end
    frames(f).crcReceived = double(bytes(end-1:end))*[256;1];
    frames(f).crcCalculated = double(crc);
    frames(f).crcOK = frames(f).crcReceived==double(crc);
    frames(f).ok = frames(f).crcOK && frames(f).rejectedWords==0;
    if frames(f).ok
        frames(f).seq = double(bytes(1:2))*[256;1];
        frames(f).payload = bytes(3:end-2);
    end
end
end

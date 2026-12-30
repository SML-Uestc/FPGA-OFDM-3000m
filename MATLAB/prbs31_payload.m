function bits = prbs31_payload(seq)
% One 512-bit row per frame. Match data_gen.v exactly.
% Seed = {15'h7FFF, seq[15:0]}, output bit 30 first, skip 1024 bits.
validateattributes(seq,{'numeric'},{'real','finite','integer','>=',0,'<=',65535});
seq = uint32(seq(:));
state = bitor(uint32(hex2dec('7FFF0000')), seq);
stream = false(numel(seq),1024+512);
for k=1:31
    stream(:,k) = bitget(state,32-k);
end
% x^31 + x^28 + 1, MSB-first left shift. Each output is the XOR
% of the output 31 bits ago and the output 28 bits ago.
for k=32:size(stream,2)
    stream(:,k) = xor(stream(:,k-31),stream(:,k-28));
end
bits = stream(:,1025:end);
end

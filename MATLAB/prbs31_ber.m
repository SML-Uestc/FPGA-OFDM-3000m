function stats = prbs31_ber(decisions, referenceSeq)
% Decode 2-by-82 label pairs. Optional independent TX IDs are in capture order.
% A NaN ID requests fallback to a CRC-accepted frame ID for that row only.
[frames,before,after] = decode_prbs31(decisions);
n = numel(frames);
accepted = [frames.ok].';
seq = [frames.seq].';
if nargin<2 || isempty(referenceSeq)
    referenceSeq = nan(n,1);
end
assert(isnumeric(referenceSeq) && isreal(referenceSeq) && isvector(referenceSeq) ...
    && numel(referenceSeq)==n,'Expected one TX sequence number per frame.');
referenceSeq = double(referenceSeq(:));
external = ~isnan(referenceSeq);
referenceSeq(~external) = seq(~external);
covered = isfinite(referenceSeq);
assert(all(covered(external)),'Invalid independent frame number.');
expected = nan(n,512);
preErrors = nan(n,1);
postErrors = nan(n,1);
labelErrors = nan(n,1);
if any(covered)
    expected(covered,:) = prbs31_payload(referenceSeq(covered));
    preErrors(covered) = sum(before(covered,:)~=expected(covered,:),2);
    postErrors(covered) = sum(after(covered,:)~=expected(covered,:),2);
end
asLabels = @(x) reshape([8 4 2 1]*reshape(double(x.'),4,[]),128,[]).';
refLabels = asLabels(expected);
labels = asLabels(after);
labelErrors(covered) = sum(labels(covered,:)~=refLabels(covered,:),2);
count = nnz(covered);
% Missing references must not lower BER or count as successful comparisons.
stats.SequenceTotalBits = 512*count;
stats.SequenceComparedFrames = count;
stats.SequenceExcludedFrames = n-count;
stats.SequenceReferenceValid = covered;
stats.SequenceReferenceNumbers = referenceSeq;
stats.SequenceExternalReference = external;
stats.SequenceReference = refLabels;
stats.SequenceDecisions = labels;
stats.SequenceBefore = asLabels(before);
stats.SequenceBitErrorsBefore = sum(preErrors(covered));
stats.SequenceBitErrors = sum(postErrors(covered));
stats.SequenceBERBefore = stats.SequenceBitErrorsBefore/stats.SequenceTotalBits;
stats.SequenceBER = stats.SequenceBitErrors/stats.SequenceTotalBits;
stats.SequenceErrors = sum(labelErrors(covered));
stats.SequenceSER = stats.SequenceErrors/(128*count);
stats.SequenceIDMismatch = external & accepted & seq~=referenceSeq;
stats.SequenceOK = count==n && all(accepted) && ~any(stats.SequenceIDMismatch) && stats.SequenceBitErrors==0;
stats.SequenceBERMethod = 'prbs31_frame_seed_skip1024';
stats.SequenceReport = table((1:n).',seq,referenceSeq,external,covered,accepted, ...
    stats.SequenceIDMismatch,preErrors,postErrors,labelErrors,preErrors/512,postErrors/512, ...
    'VariableNames',{'Frame','Seq','RefSeq','External','Compared','Accepted', ...
    'SeqMismatch','PreBitErrors','PostBitErrors','PostLabelErrors','PreBER','PostBER'});
stats.DecodedFrames = frames;
stats.FrameOK = accepted;
stats.SequenceNumbers = seq;
stats.CRCOK = [frames.crcOK].';
stats.CorrectedWords = [frames.correctedWords].';
stats.RejectedWords = [frames.rejectedWords].';
stats.AcceptedFrames = nnz(accepted);
stats.RejectedFrames = nnz(~accepted);
stats.FrameRejectRate = stats.RejectedFrames/n;
stats.PayloadFrameIndex = find(accepted);
stats.PayloadBytes = zeros(0,64,'uint8');
if any(accepted)
    stats.PayloadBytes = vertcat(frames(accepted).payload);
end
stats.FrameReport = table((1:n).',seq,stats.CorrectedWords,stats.RejectedWords, ...
    cellstr(dec2hex([frames.crcReceived].',4)),cellstr(dec2hex([frames.crcCalculated].',4)), ...
    stats.CRCOK,accepted,'VariableNames',{'Frame','Seq','CorrectedWords', ...
    'RejectedWords','CRC_RX','CRC_Calc','CRC_OK','Accepted'});
end

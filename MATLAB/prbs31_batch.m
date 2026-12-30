function [summary,details] = prbs31_batch(folder,first,last,outFile)
% Process PRBS31 ILA captures only. Default range includes every matching file.
% Example: [summary,details]=prbs31_batch(pwd,1,30,'prbs31_1_30.csv');
if nargin<1 || isempty(folder), folder=fileparts(mfilename('fullpath')); end
if nargin<2 || isempty(first), first=1; end
if nargin<3 || isempty(last), last=inf; end
if nargin<4, outFile=''; end
validateattributes(first,{'numeric'},{'scalar','integer','nonnegative','finite'});
assert(isscalar(last) && last>=first && (isinf(last) || last==fix(last)),'Invalid range');
prefix='1M512_3000m_12_23_PRBS31_';
files=dir(fullfile(folder,[prefix '*.csv']));
ids=nan(numel(files),1);
for i=1:numel(files)
    m=regexp(files(i).name,['^' prefix '(\d+)\.csv$'],'tokens','once');
    if ~isempty(m), ids(i)=str2double(m{1}); end
end
indices=find(ids>=first & ids<=last);
assert(~isempty(indices),'No matching PRBS31 ILA captures in the requested range.');
[groups,order]=sort(ids(indices));
assert(numel(unique(groups))==numel(groups),'Duplicate capture indices.');
files=files(indices(order));
if ~isempty(outFile)
    assert(~isfile(outFile),'Output file exists. Choose a new file name.');
end
rows=cell(numel(files),1);
for i=1:numel(files)
    path=fullfile(folder,files(i).name);
    try
        evalc('r=prbs31_analyse(path,false);');
        q=r.SequenceReport;
        n=r.Frames;
        rows{i}=table(repmat(groups(i),n,1),q.Frame,q.Seq,r.CRCOK,q.Accepted, ...
            r.CorrectedWords,r.RejectedWords,q.Compared,q.PreBitErrors,q.PostBitErrors, ...
            q.PreBER,q.PostBER,r.EVMDecisionDirectedPercent(1:2:end), ...
            r.EVMDecisionDirectedPercent(2:2:end), ...
            repmat(r.ADCMin,n,1),repmat(r.ADCMax,n,1),repmat(r.ADCRangeFlags,n,1), ...
            repmat({''},n,1));
    catch ex
        rows{i}=table(groups(i),NaN,NaN,false,false,NaN,NaN,false, ...
            NaN,NaN,NaN,NaN,NaN,NaN,NaN,NaN,NaN,{ex.message});
    end
    rows{i}.Properties.VariableNames={'Group','Frame','Seq','CRC_OK','Accepted', ...
        'CorrectedWords','RejectedWords','Compared','PreBitErrors','PostBitErrors', ...
        'PreBER','PostBER','EVM1_pct','EVM2_pct','ADCMin','ADCMax','OTRFile','ReadError'};
end
details=vertcat(rows{:});
valid=isfinite(details.Frame);
use=details.Compared;
summary.Files=numel(files);
summary.FileErrors=nnz(~valid);
summary.Frames=nnz(valid);
summary.Accepted=nnz(details.Accepted);
summary.Rejected=nnz(valid & ~details.Accepted);
summary.CRCFailures=nnz(valid & ~details.CRC_OK);
summary.CorrectedWords=sum(details.CorrectedWords(valid));
summary.RejectedWords=sum(details.RejectedWords(valid));
summary.ComparedFrames=nnz(use);
summary.ExcludedFrames=nnz(valid & ~use);
summary.PayloadBits=512*nnz(use);
summary.PreBitErrors=sum(details.PreBitErrors(use));
summary.PostBitErrors=sum(details.PostBitErrors(use));
summary.PreBER=summary.PreBitErrors/summary.PayloadBits;
summary.PostBER=summary.PostBitErrors/summary.PayloadBits;
summary.RejectRate=summary.Rejected/summary.Frames;
summary.MeanEVM_pct=mean([details.EVM1_pct(valid);details.EVM2_pct(valid)]);
if ~isempty(outFile), writetable(details,outFile); end
disp(summary);
if summary.FileErrors>0
    warning('PRBS31:FileErrors','See details.ReadError for %d input files.',summary.FileErrors);
end
if summary.PostBitErrors>0
    warning('PRBS31:Mismatch','Check transmitter PRBS31 mode and frame initialization.');
end
end

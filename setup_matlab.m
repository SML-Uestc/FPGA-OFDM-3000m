function folder = setup_matlab()
%SETUP_MATLAB Run from the repository root. Source files stay UTF-8.
% Older Chinese MATLAB installations read M-files using the local GBK
% code page. Keep a private copy there, alongside the same reference files.
root = fileparts(mfilename('fullpath'));
folder = fullfile(root,'MATLAB');
if verLessThan('matlab','9.8') && isequal(unicode2native(char(20013)),uint8([214 208]))
    dest = fullfile(folder,'build','gbk');
    if ~isfolder(dest), mkdir(dest); end
    scripts = dir(fullfile(folder,'*.m'));
    for k = 1:numel(scripts)
        name = scripts(k).name;
        fid = fopen(fullfile(folder,name),'rb');
        assert(fid>=0,'Cannot read %s',name);
        bytes = fread(fid,Inf,'*uint8').';
        fclose(fid);
        text = native2unicode(bytes,'UTF-8');
        encoded = unicode2native(text,'GBK');
        assert(isequal(native2unicode(encoded,'GBK'),text),'GBK conversion failed for %s',name);
        fid = fopen(fullfile(dest,name),'wb');
        assert(fid>=0,'Cannot write %s',name);
        count = fwrite(fid,encoded,'uint8');
        fclose(fid);
        assert(count==numel(encoded),'Incomplete output %s',name);
    end
    refs = {'da_out_sim_real_ip.txt','mapper_bits.txt','prbs_expected.mem', ...
        'preamble_data_band_10to99_pre250.txt'};
    for k = 1:numel(refs)
        copyfile(fullfile(folder,refs{k}),fullfile(dest,refs{k}),'f');
    end
    folder = dest;
end
addpath(folder,'-begin');
fprintf('OFDM MATLAB sources: %s\n',folder);
end

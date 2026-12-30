% 3000 m PRBS31. Run directly for the supplied XSim DAC loopback.
% ns2_input_file = '1M512_3000m_12_23_PRBS31_1.csv'; data_analyse_3000m
% Optional inputs are consumed once. Use ns2_tx_seq only for known TX IDs.
clearvars -except ns2_input_file ns2_tx_reference ns2_tx_seq ns2_enable_fec
if exist('ns2_enable_fec','var') && ~isequal(ns2_enable_fec,true)
    error('PRBS31 requires the fixed 64-byte FEC frame.');
end
if ~exist('ns2_input_file','var'), ns2_input_file=[]; end
if ~exist('ns2_tx_reference','var'), ns2_tx_reference=[]; end
if ~exist('ns2_tx_seq','var'), ns2_tx_seq=[]; end
close all;
[result,baseline_result]=prbs31_analyse(ns2_input_file,true,ns2_tx_reference,ns2_tx_seq);
clear ns2_input_file ns2_tx_reference ns2_tx_seq ns2_enable_fec

# Standalone bitstream build using the OOC IP products created by create.tcl.
set root [file dirname [file normalize [info script]]]
cd $root/build
set part xc7a100tfgg484-2
set src [file normalize ./ofdm-v6-2/tx.srcs]
set out [file normalize ./bitstream]
file mkdir $out
create_project -in_memory -part $part
set_param general.maxThreads 4
set_property target_language Verilog [current_project]
set rtl $root/rtl
read_mem $rtl/preamble_data_band_10to99_pre250.txt
read_verilog -library xil_defaultlib [glob $rtl/*.v]
foreach name {Frame_RAM IFFT fifo_generator_0 ila_0} {
  read_ip $src/sources_1/ip/$name/$name.xci
}
read_xdc $root/constraints/top.xdc
synth_design -top top -part $part
opt_design
place_design
report_timing_summary -file $out/placed_timing.rpt
route_design
write_checkpoint -force $out/routed.dcp
report_route_status -file $out/route.rpt
report_timing_summary -report_unconstrained -file $out/timing.rpt
report_utilization -file $out/utilization.rpt
report_drc -file $out/drc.rpt
report_clocks -file $out/clocks.rpt
if {[get_property SLACK [get_timing_paths -delay_type max -max_paths 1]] < 0 ||
    [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]] < 0} {
    error "Negative timing slack"
}
write_debug_probes -force $out/top.ltx
write_bitstream -force $out/top.bit
puts TX_RELEASE_PASS
exit
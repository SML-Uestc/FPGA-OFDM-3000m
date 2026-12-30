# Optional, after build.tcl has generated the routed checkpoint.
set root [file dirname [file normalize [info script]]]
cd $root/build
open_checkpoint ./bitstream/routed.dcp
report_bus_skew -file ./bitstream/bus_skew.rpt
report_clock_interaction -file ./bitstream/clock_interaction.rpt
report_timing -delay_type min_max -max_paths 8 -to [get_ports {da_data[*]}] -file ./bitstream/dac_io.rpt
report_timing -delay_type min_max -max_paths 4 -from [get_clocks clk_50M] -to [get_clocks dac_internal] -file ./bitstream/clk50_to_dac.rpt
puts "DAC_CLOCKS [get_clocks -of_objects [get_ports da_clk]]"
puts "DEBUG_CORES [get_debug_cores]"
close_design
exit
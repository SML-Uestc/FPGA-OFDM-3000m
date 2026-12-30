# Vivado 2022.2. Stage the XCI inputs at their original relative COE depth.
set root [file dirname [file normalize [info script]]]
set work $root/build
file mkdir $work
cd $work
set proj $work/ofdm-v6-2
set src $proj/tx.srcs
set rtl $root/rtl
set part xc7a100tfgg484-2
set names {Frame_RAM IFFT fifo_generator_0 ila_0}
file copy -force $root/ip/bram_512.coe $work/bram_512.coe
foreach name $names {
    set target $src/sources_1/ip/$name
    file mkdir $target
    file copy -force $root/ip/$name/$name.xci $target/$name.xci
}
create_project -force ofdm-v6 $proj -part $part
set_property target_language Verilog [current_project]
set_property simulator_language Mixed [current_project]
foreach name {Frame_RAM IFFT fifo_generator_0 ila_0} {
    add_files -norecurse $src/sources_1/ip/$name/$name.xci
}
add_files -norecurse [glob $rtl/*.v]
add_files -norecurse $rtl/preamble_data_band_10to99_pre250.txt
set_property file_type {Memory Initialization Files} [get_files *pre250.txt]
add_files -norecurse -fileset constrs_1 $root/constraints/top.xdc
add_files -norecurse -fileset sim_1 $root/sim/top_tb.v
set_property top top [get_filesets sources_1]
set_property top top_tb [get_filesets sim_1]
set_property xsim.simulate.runtime all [get_filesets sim_1]
update_compile_order -fileset sources_1
update_compile_order -fileset sim_1
generate_target all [get_ips]
foreach name {Frame_RAM IFFT fifo_generator_0 ila_0} {if {![llength [get_runs -quiet ${name}_synth_1]]} {create_ip_run [get_files */$name.xci]}}
set runs [get_runs -filter {IS_SYNTHESIS && NAME != synth_1}]
puts "IP_RUNS $runs"
if {[llength $runs]} {
  launch_runs $runs -jobs 2
  foreach r $runs {
    wait_on_run $r
    set status [get_property STATUS $r]
    puts "IP_RUN $r $status"
    if {![string match "*Complete*" $status]} {error "IP failure: $r"}
  }
}
close_project
puts TX_PROJECT_READY
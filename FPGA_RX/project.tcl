# Run from Vivado 2022.2, vivado -mode batch -source project.tcl
set root [file dirname [file normalize [info script]]]
file mkdir $root/build
cd $root/build
set proj_name Rec_ad_UDP_10M_180_COMP
if {[file exists $proj_name/$proj_name.xpr]} {
    open_project $proj_name/$proj_name.xpr
} else {
    create_project $proj_name $proj_name -part xc7a100tfgg484-2
    set_property target_language Verilog [current_project]
    set_property XPM_LIBRARIES {XPM_FIFO XPM_CDC XPM_MEMORY} [current_project]
    add_files -norecurse [glob $root/rtl/*.sv]
    add_files -fileset constrs_1 -norecurse rtl/ad_10.xdc
    set_property top ad_10 [current_fileset]
    update_compile_order -fileset sources_1
}
reset_run synth_1
launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1
if {![string match "*Complete*" [get_property STATUS [get_runs impl_1]]]} {
    error "Implementation failed: see Rec_ad_UDP_10M_180_COMP/Rec_ad_UDP_10M_180_COMP.runs logs"
}
open_run impl_1
report_timing_summary -file timing.rpt
report_utilization -file utilization.rpt
report_cdc -file cdc.rpt
report_drc -file drc.rpt
report_clocks -file clocks.rpt
report_route_status -file routing.rpt
set adcports [get_ports {ad_data_2[*] ad_otr_2}]
if {[llength $adcports] != 11} { error "Expected 11 ADC inputs" }
report_timing -from $adcports -max_paths 11 -nworst 1 -delay_type max -file adc_setup.rpt
report_timing -from $adcports -max_paths 11 -nworst 1 -delay_type min -file adc_hold.rpt
report_timing -from [get_cells {sample_reg[*] overrange_reg}] -max_paths 12 -delay_type min_max -file adc_transfer.rpt
foreach kind {max min} {
    foreach port $adcports {
        set tp [get_timing_paths -from $port -delay_type $kind -max_paths 1]
        if {[llength $tp]!=1} {error "Missing timing path on $port"}
        puts "AD2 $kind $port slack=[get_property SLACK $tp] endpoint=[get_property ENDPOINT_PIN $tp]"
    }
}
if {[get_property STATS.WNS [get_runs impl_1]] < 0 || [get_property STATS.WHS [get_runs impl_1]] < 0} {
    error "Negative timing slack. Do not use this bitstream."
}
file copy -force [get_property DIRECTORY [get_runs impl_1]]/ad_10.bit $root/build/Rec_ad_UDP_10M_180_COMP.bit
puts "BUILD_OK"
close_project

## AD/DA module-----da_data=================================
create_clock -period 20.000 -name clk_50M [get_ports clk_50M]
set_property -dict {IOSTANDARD LVCMOS15 PACKAGE_PIN H3} [get_ports clk_50M]
#set_property -dict {IOSTANDARD LVCMOS15 PACKAGE_PIN U7} [get_ports sys_rst_n]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN C19} [get_ports {da_data[7]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN C18} [get_ports {da_data[6]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN B16} [get_ports {da_data[5]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN B15} [get_ports {da_data[4]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN C15} [get_ports {da_data[3]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN C14} [get_ports {da_data[2]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN B13} [get_ports {da_data[1]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN C13} [get_ports {da_data[0]}]
set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN B20} [get_ports da_clk]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN Y13} [get_ports {ad_data[7]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AA14} [get_ports {ad_data[6]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AA15} [get_ports {ad_data[5]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AB15} [get_ports {ad_data[4]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AB16} [get_ports {ad_data[3]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AB17} [get_ports {ad_data[2]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN Y16} [get_ports {ad_data[1]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AA16} [get_ports {ad_data[0]}]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AA13} [get_ports ad_clk]
#set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN AB13} [get_ports ad_otr]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN D16} [get_ports {ad1_data[0]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN D15} [get_ports {ad1_data[2]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN A21} [get_ports {ad1_data[4]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN C22} [get_ports {ad1_data[6]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN U18} [get_ports {ad1_data[8]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN C20} [get_ports ad1_otr]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN D20} [get_ports ad1_clk]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN E16} [get_ports {ad1_data[1]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN D14} [get_ports {ad1_data[3]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN B21} [get_ports {ad1_data[5]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN B22} [get_ports {ad1_data[7]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN U17} [get_ports {ad1_data[9]}]
# Inactive on this 8-bit TX top: set_property -dict {IOSTANDARD LVCMOS33 PACKAGE_PIN V17} [get_ports {ad1_oe}]






# Inactive on this 8-bit TX top: set_property IOSTANDARD LVCMOS33 [get_ports {da_data[9]}]
# Inactive on this 8-bit TX top: set_property IOSTANDARD LVCMOS33 [get_ports {da_data[8]}]
# Inactive on this 8-bit TX top: set_property PACKAGE_PIN D14 [get_ports {da_data[8]}]
# Inactive on this 8-bit TX top: set_property PACKAGE_PIN D15 [get_ports {da_data[9]}]




# Internal divide-by-50 clock; external DAC samples on the inverted edge.
create_generated_clock -name dac_internal -source [get_pins clk_dac_reg_reg/C] -divide_by 50 [get_pins clk_dac_reg_reg/Q]
create_generated_clock -name dac_forward -source [get_pins clk_dac_reg_reg/Q] -divide_by 1 -invert [get_ports da_clk]
# Provisional board timing budget (ns), check against actual DAC and PCB.
set_output_delay -clock dac_forward -max 20.0 [get_ports {da_data[*]}]
set_output_delay -clock dac_forward -min -20.0 [get_ports {da_data[*]}]
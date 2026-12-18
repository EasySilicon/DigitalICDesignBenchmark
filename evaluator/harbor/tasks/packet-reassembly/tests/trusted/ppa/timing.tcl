read_liberty sky.lib
read_verilog out.v
link_design $::env(TOP)
create_clock -name core -period $::env(CLOCK) [get_ports clk]
set data [all_inputs -no_clock]
set_input_delay 1 -clock core $data
set_input_transition 0.1 $data
set_output_delay 1 -clock core [all_outputs]
set_load 0.01 [all_outputs]
set_false_path -from [get_ports rst_n] -to [all_registers]
set_clock_uncertainty -setup 0.2 [get_clocks core]
set_power_activity -input -activity 0.1 -duty 0.5
check_setup -verbose
report_checks -path_delay max -digits 6
report_worst_slack -max -digits 6
report_power -digits 7
exit

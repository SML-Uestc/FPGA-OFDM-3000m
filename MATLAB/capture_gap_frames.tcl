# 3000 m / Ns=2. One accepted CSV contains a complete dual-symbol frame.
# 1 MS/s: PRE250 | CP64 DATA512 | CP64 DATA512 | GAP149 = 1551 samples.
# 50 MS/s: 70100 active samples, period 77550, FFT start spacing 28800.
# Load in the Vivado RX Hardware Manager, then run capture_gap_frames 30.
set ::ofdm_capture_script_dir [file dirname [file normalize [info script]]]
set ::ofdm_csv_glob {1M512_3000m_12_23_PRBS31_*.csv}
set ::ofdm_preamble {preamble_data_band_10to99_pre250.txt}
# OFDM_MATLAB may point to an installation that is not on PATH.
set ::ofdm_matlab ""
if {[info exists ::env(OFDM_MATLAB)]} {set ::ofdm_matlab $::env(OFDM_MATLAB)}
set ::ofdm_final_dir $::ofdm_capture_script_dir
# 本脚本的数据都放这个文件夹：final CSV -> 文件夹本身；raw ILA -> 文件夹下的 ila_cap_raw 子文件夹
set ::ofdm_scratch_dir [file join $::ofdm_capture_script_dir "ila_cap_raw"]

proc numbering_base {dir} {
    set maxi 0
    foreach f [glob -nocomplain -directory $dir $::ofdm_csv_glob] {
        if {[regexp {^1M512_3000m_12_23_PRBS31_(\d+)\.csv$} [file tail $f] -> n]} {
            if {$n > $maxi} { set maxi $n }
        }
    }
    return $maxi
}

# -----------------------------------------------------------------------------
# capture_status - show the numbering state of the final CSV folder and return
# the index the next accepted capture will use (1 when the folder is empty).
# Does not talk to the board.
# -----------------------------------------------------------------------------
proc capture_status {} {
    set dir $::ofdm_final_dir
    if {$dir eq ""} { error "::ofdm_final_dir is empty" }
    set files [glob -nocomplain -directory $dir $::ofdm_csv_glob]
    puts "  3000 m Ns=2 | one frame per CSV | 2 OFDM symbols | 131072 ADC samples"
    puts "  raw ILA   : $::ofdm_scratch_dir"
    set maxi [numbering_base $dir]
    set next [expr {$maxi + 1}]
    puts "  final dir : $dir"
    puts "  existing  : [llength $files] aligned CSV(s), highest index = $maxi"
    puts "  next run  : accepted captures will be numbered $next, [expr {$next + 1}], ..."
    return $next
}

# -----------------------------------------------------------------------------
# capture_gap_frames ?count? ?parent? ?matlab? ?finaldir?
#   count    : number of ACCEPTED captures wanted (default 30)
#   parent   : scratch folder for raw ILA dumps and logs
#              (default <this folder>/ila_cap_raw)
#   matlab   : MATLAB executable; empty -> $::ofdm_matlab, then "matlab.exe"
#   finaldir : folder that receives only the aligned <name>.csv files
#              (empty -> $::ofdm_final_dir, then the scratch batch folder)
# Returns the scratch batch folder. Restores the ILA settings afterwards.
# -----------------------------------------------------------------------------
proc capture_gap_frames {{count 30} {parent ""} {matlab ""} {finaldir ""}} {
    if {![string is integer -strict $count] || $count < 1} {error "Expected a positive capture count"}
    set scriptdir $::ofdm_capture_script_dir
    if {$parent eq ""} {set parent $::ofdm_scratch_dir}
    if {$matlab eq ""} {
        if {[info exists ::ofdm_matlab] && $::ofdm_matlab ne ""} {set matlab $::ofdm_matlab} else {set matlab "matlab.exe"}
    }
    if {$finaldir eq "" && [info exists ::ofdm_final_dir]} {set finaldir $::ofdm_final_dir}
    if {![file isfile [file join $scriptdir prepare_gap_captures.m]] ||
        ![file isfile [file join $scriptdir $::ofdm_preamble]]} {
        error "Place the Tcl file beside prepare_gap_captures.m and $::ofdm_preamble."
    }
    if {[auto_execok $matlab] eq ""} {error "MATLAB executable not found: $matlab"}
    if {$finaldir ne ""} {
        if {[catch {file mkdir $finaldir} err]} {error "Cannot create final dir $finaldir : $err"}
        set finaldir [file normalize $finaldir]
    }

    set cores {}
    foreach core [get_hw_ilas -quiet] {
        set has_adc 0
        set has_otr 0
        foreach probe [get_hw_probes -of_objects $core] {
            set name [get_property NAME $probe]
            if {[regexp {(^|/)ad_data_2_IBUF($|\[)} $name]} {set has_adc 1}
            if {[regexp {(^|/)ad_otr_2_IBUF$} $name]} {set has_otr 1}
        }
        if {$has_adc && $has_otr} {lappend cores $core}
    }
    if {[llength $cores] != 1} {
        error "Expected one RX ILA with ad_data_2_IBUF and ad_otr_2_IBUF. Open the RX target with its matching probes file. Found: $cores"
    }
    set core [lindex $cores 0]
    # Save the original hardware state before changing depth or window count.
    set depth 131072
    # Numbering base is fixed ONCE here, so extra MATLAB passes inside this run
    # (rejected captures) never shift it.
    set base 0
    if {$finaldir ne ""} { set base [numbering_base $finaldir] }
    set dir [file normalize [file join $parent [format "%s_%s" [clock format [clock seconds] -format %Y%m%d_%H%M%S] [clock clicks]]]]
    if {[file exists $dir]} {error "Capture directory already exists: $dir"}
    file mkdir [file join $dir raw]
    puts "RX ILA $core, Ns=2, requesting $depth samples, $count accepted frames."
    puts "  raw/temp : $dir"
    if {$finaldir ne ""} {
        puts "  final CSV: $finaldir"
        puts "  numbering: accepted captures will be numbered [expr {$base+1}], [expr {$base+2}], ..."
    }
    set settings {CONTROL.TRIGGER_POSITION CONTROL.WINDOW_COUNT CONTROL.DATA_DEPTH}
    foreach key $settings {set saved($key) [get_property $key $core]}
    # Force "capture always" only when the property exists AND is writable.
    # On some Vivado versions CONTROL.CAPTURE_MODE is read-only - that is fine.
    set restore_capture_mode 0
    if {[lsearch -exact [list_property $core] CONTROL.CAPTURE_MODE] >= 0} {
        set cur_mode [get_property CONTROL.CAPTURE_MODE $core]
        if {$cur_mode ne "ALWAYS"} {
            if {[catch {set_property CONTROL.CAPTURE_MODE ALWAYS $core} err]} {
                puts "note: CONTROL.CAPTURE_MODE is read-only ($cur_mode), leaving it as is"
            } else {
                set saved(CONTROL.CAPTURE_MODE) $cur_mode
                set restore_capture_mode 1
            }
        }
    }
    set oldenv [dict create]
    foreach key {OFDM_ILA_SCRIPTS OFDM_ILA_OUTPUT OFDM_ILA_FIRST OFDM_ILA_LAST OFDM_ILA_ACCEPTED OFDM_ILA_FINAL OFDM_ILA_BASE} {
        if {![catch {set ::env($key)} previous]} {dict set oldenv $key $previous}
    }
    set result [catch {
        set_property CONTROL.TRIGGER_POSITION 0 $core
        set_property CONTROL.WINDOW_COUNT 1 $core
        if {[get_property CONTROL.DATA_DEPTH $core] != $depth} {
            catch {set_property CONTROL.DATA_DEPTH $depth $core}
        }
        set actual [get_property CONTROL.DATA_DEPTH $core]
        if {![string is integer -strict $actual] || $actual < $depth} {
            error "RX ILA needs at least 131072 samples for the Ns=2 capture window, got '$actual'"
        }
        puts "  RX depth  : $actual samples. Keeping one 131072-sample window per accepted frame."
        set ::env(OFDM_ILA_SCRIPTS) $scriptdir
        set ::env(OFDM_ILA_OUTPUT) $dir
        set ::env(OFDM_ILA_FINAL) $finaldir
        set ::env(OFDM_ILA_BASE) $base
        set accepted 0
        set attempt 0
        set limit [expr {max(30,20*$count)}]
        while {$accepted < $count && $attempt < $limit} {
            set ::env(OFDM_ILA_FIRST) [expr {$attempt+1}]
            set ::env(OFDM_ILA_ACCEPTED) $accepted
            # 每批最多交 50 个给 MATLAB 检查：MATLAB R2019a 单次长循环曾发生 0xc0000374 堆损坏崩溃
            set batch [expr {min($count-$accepted, $limit-$attempt, 50)}]
            for {set n 0} {$n < $batch} {incr n} {
                incr attempt
                run_hw_ila -trigger_now $core
                wait_on_hw_ila -timeout 0.5 $core
                set data [upload_hw_ila_data $core]
                set path [file join $dir raw [format "raw_%04d.csv" $attempt]]
                write_hw_ila_data -csv_file $path $data
            }
            set ::env(OFDM_ILA_LAST) $attempt
            set entry {cd(getenv('OFDM_ILA_SCRIPTS')); prepare_gap_captures(getenv('OFDM_ILA_OUTPUT'),str2double(getenv('OFDM_ILA_FIRST')),str2double(getenv('OFDM_ILA_LAST')),str2double(getenv('OFDM_ILA_ACCEPTED')),getenv('OFDM_ILA_FINAL'),str2double(getenv('OFDM_ILA_BASE')))}
            puts "Checking raw captures $::env(OFDM_ILA_FIRST)..$attempt with MATLAB..."
            set matlab_log [file join $dir [format "matlab_%04d.log" $attempt]]
            if {[catch {exec $matlab -wait -batch $entry > $matlab_log 2>@1} reason]} {
                error "MATLAB failed: $reason. See $matlab_log"
            }
            set f [open [file join $dir accepted.txt] r]
            set current [string trim [read $f]]
            close $f
            if {![string is integer -strict $current] || $current < $accepted || $current > $accepted+$batch} {
                error "Invalid MATLAB capture count '$current'"
            }
            set accepted $current
            puts "Accepted $accepted / $count from $attempt raw captures."
        }
        if {$accepted < $count} {error "Attempt limit reached ($accepted/$count). See capture_log.csv."}
    } msg opt]
    foreach key {OFDM_ILA_SCRIPTS OFDM_ILA_OUTPUT OFDM_ILA_FIRST OFDM_ILA_LAST OFDM_ILA_ACCEPTED OFDM_ILA_FINAL OFDM_ILA_BASE} {
        if {[dict exists $oldenv $key]} {set ::env($key) [dict get $oldenv $key]} else {unset -nocomplain ::env($key)}
    }
    # Restore depth/window before restoring the old trigger position.
    foreach key [lreverse $settings] {
        if {[catch {set_property $key $saved($key) $core} why]} {puts "Could not restore $key: $why"}
    }
    if {$restore_capture_mode} {
        if {[catch {set_property CONTROL.CAPTURE_MODE $saved(CONTROL.CAPTURE_MODE) $core} why]} {
            puts "note: could not restore CONTROL.CAPTURE_MODE: $why"
        }
    }
    if {$result} {return -options $opt "$msg (capture directory: $dir)"}
    puts "Ns=2 complete: $accepted frames, [expr {2*$accepted}] OFDM symbols. Log: [file join $dir capture_log.csv]"
    return $dir
}

puts "Loaded 3000 m Ns=2 capture script. MATLAB: $::ofdm_matlab"
foreach required [list prepare_gap_captures.m $::ofdm_preamble] {
    if {![file isfile [file join $::ofdm_capture_script_dir $required]]} {
        error "Missing Ns=2 file: $required"
    }
}
capture_status

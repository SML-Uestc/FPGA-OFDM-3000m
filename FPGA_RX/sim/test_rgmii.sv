`timescale 1ns/1ps
module test_rgmii;
 reg sys_clk=0,sys_rst_n=0;
 reg [9:0] adc=0;
 reg otr=0;
 wire ad_clk,oe,phy_reset_n,eth_txc,ctl;
 wire [3:0] txd;
 always #10 sys_clk=~sys_clk;
 ad_10 dut(.sys_clk(sys_clk),.sys_rst_n(sys_rst_n),.ad_data_2(adc),
          .ad_otr_2(otr),.ad_clk_2(ad_clk),.ad_oe_2(oe),
          .eth_rst_n(phy_reset_n),.eth_txc(eth_txc),.eth_tx_ctl(ctl),.eth_txd(txd));
 reg [9:0] stimulus[0:359999];
 integer i,fd,n=0,frames=0;
 reg [3:0] lo;
 reg active;
 realtime rise_at, core_at, drive_at;
 always @(posedge dut.clka_fwd) drive_at=$realtime;
 always @(posedge dut.clka) core_at=$realtime;
 initial begin
    $readmemh("adc.mem",stimulus);
    fd=$fopen("rgmii.hex","w");
    #500 sys_rst_n=1;
    wait (dut.locked===1'b1);
    repeat(100) @(negedge ad_clk);
    // Bypass only the 16.78ms PHY power-on wait in this test.
    force dut.startup=22'h200000;
    wait (dut.phy_sync[1]===1'b1);
    // Leave the current clock delta cycle. Start at the rising edge
    // that releases ADC stream reset, before the first active falling edge.
    #2;
    for(i=0;i<245000;i=i+1) begin
       @(posedge ad_clk);
       rise_at=$realtime;
       // Vary the valid time, including a late word for additional margin testing.
       // Use separate offsets on the lower and upper bits. OTR shares the edge.
       #0.1;
       if (i>0 && (dut.sample!==stimulus[i-1] || dut.overrange!==(i==32 || i==41001)))
           $fatal(1,"changed at rising edge %0d",i);
       adc[4:0]=stimulus[i][4:0];
       case (i%4)
           0: #0.1;
           1: #2.4;
           2: #4.9;
           3: #6.9;
       endcase
       adc[9:5]=stimulus[i][9:5];
       otr=(i==31 || i==41000);
       @(negedge ad_clk);
       if ($realtime-rise_at<9.99 || $realtime-rise_at>10.01 || oe!==1'b0)
           $fatal(1,"AD2 clock or enable");
       if (i%8==4) begin
           adc[9:5]=~stimulus[i][9:5];
           #2.0; adc[9:5]=stimulus[i][9:5];
       end
       @(negedge dut.clka);
       if (dut.phy_sync[2]!==1'b1) $fatal(1,"pre-release input");
       if (i==0) $display("Internal capture %0.3f ns, ODDR C to capture %0.3f ns, ODDR Q to capture %0.3f ns",$realtime-core_at,$realtime-drive_at,$realtime-rise_at);
       if ($realtime-core_at<9.99 || $realtime-core_at>10.01 ||
           $realtime-drive_at<13.115 || $realtime-drive_at>13.135 ||
           // Vivado 2022.2 UNISIM ODDR model specifies C -> Q of 100 ps.
           $realtime-rise_at<13.015 || $realtime-rise_at>13.035)
           $fatal(1,"unexpected ADC clock alignment");
       if (i>0 && (dut.sample!==stimulus[i-1] || dut.overrange!==(i==32 || i==41001)))
           $fatal(1,"changed before falling edge %0d",i);
       #1;
       if (dut.sample!==stimulus[i] || dut.overrange!==otr)
           $fatal(1,"wrong falling-edge capture at %0d",i);
       // During the PRBS padding exercise midscale transitions away from
       // the sampling edge. Corrupt only the unused phase, never the payload.
       if (i<128) begin
           #2; adc=stimulus[i]^10'h3ff; otr=~otr;
       end
       #1;
       if (dut.sample!==stimulus[i] || dut.overrange!==(i==31 || i==41000))
           $fatal(1,"capture not retained at %0d",i);
    end
    if(frames!=76) $fatal(1,"unexpected number of Ethernet frames");
    $display("TOP PASS 245000 falling-edge captures, %0d RGMII frames",frames);
    $fclose(fd);
    $finish;
 end
 initial #5500000 $fatal(1,"timeout");
 always @(posedge eth_txc) begin
    #1; active=ctl; lo=txd;
 end
 always @(negedge eth_txc) begin
    #1;
    if(active) begin
        if(!ctl) $fatal(1,"invalid DDR enable");
        $fwrite(fd,"%02x",{txd,lo});
        n=n+1;
    end else if(n!=0) begin
        if(n!=1366) $fatal(1,"bad RGMII length");
        frames=frames+1;
        $fwrite(fd,"\n"); n=0;
    end
 end
endmodule


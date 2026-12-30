 `timescale 1ns/1ps
module test_stream;
 reg ac=0,tc=0,rst=1,enable=1;
 always #10 ac=~ac;
 always #4 tc=~tc;
 reg [9:0] stimulus[0:359999];
 reg [9:0] data;
 reg otr;
 wire [7:0] octet;
 wire en;
 adc_stream dut(.adc_clk(ac),.tx_clk(tc),.adc_reset(rst),.tx_reset(rst),
                .adc(data),.otr(otr),.send_enable(enable),.gmii_data(octet),.gmii_en(en));
 integer i,out,frames=0,len=0,gap=100;
 initial begin
    $readmemh("adc.mem",stimulus);
    out=$fopen("ethernet.hex","w");
    repeat(20) @(negedge ac);
    rst=0;
    for(i=0;i<360000;i=i+1) begin
       data=stimulus[i];
       otr=(i==31 || i==41000 || i==300000);
       enable=(i<248000 || i>=312000);
       @(negedge ac);
    end
    $display("FRAMES %d DROPPED %d",frames,dut.dropped);
    if(frames<90 || dut.dropped==0) $fatal(1,"no frames or no stall");
    $fclose(out);
    $finish;
 end
 always @(negedge tc) begin
    if(en) begin
        if(len==0 && gap<12) $fatal(1,"short IFG");
        $fwrite(out,"%02x",octet);
        len=len+1; gap=0;
    end else begin
        if(len!=0) begin
            if(len!=1366) $fatal(1,"bad length");
            $fwrite(out,"\n"); frames=frames+1; len=0;
        end
        gap=gap+1;
    end
    if(!rst && dut.pop && dut.data_empty) $fatal(1,"underflow");
 end
endmodule

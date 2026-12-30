`timescale 1ns / 1ps
module encoder_case #(parameter FEC=1)(input clk, rstn, output reg done);
    localparam LEN = FEC ? 512 : 624;
    reg [LEN-1:0] payload [0:31];
    reg [655:0] expected [0:31];
    reg [31:0] state;
    reg stalled, held_bit;
    integer frame_id, i, j;
    initial begin
        if (FEC) begin
            $readmemb("fec_in.mem",payload);
            $readmemb("fec_out.mem",expected);
        end else begin
            $readmemb("crc_in.mem",payload);
            $readmemb("crc_out.mem",expected);
        end
    end
    wire src_ready, valid, out_bit;
    wire src_valid = state[2] || state[5];
    wire sink_ready = state[1] && state[13];
    wire in_bit = (i<LEN && frame_id<32) ? payload[frame_id][LEN-1-i] : 1'b0;
    tx_frame_encoder #(.ENABLE_FEC(FEC),.START_SEQ(16'hfffc)) dut(
        .clk(clk),.rstn(rstn),.payload_bit(in_bit),.payload_valid(src_valid),
        .payload_ready(src_ready),.bit_out(out_bit),.bit_valid(valid),.bit_ready(sink_ready)
    );
    always @(posedge clk) begin
        if (!rstn) begin
            done<=0; frame_id<=0; i<=0; j<=0; state<=32'h521acceb; stalled<=0; held_bit<=0;
        end else if (!done) begin
            state <= {state[30:0],state[31]^state[21]^state[1]^state[0]};
            if (src_valid && src_ready) begin
                if (i>=LEN) $fatal(1,"Excess payload");
                i<=i+1;
            end
            if (stalled && (!valid || held_bit!==out_bit)) $fatal(1,"Unstable output");
            stalled<=valid && !sink_ready;
            held_bit<=out_bit;
            if (valid && sink_ready) begin
                if (i!=LEN || out_bit!==expected[frame_id][655-j])
                    $fatal(1,"Mismatch FEC=%d frame=%d bit=%d",FEC,frame_id,j);
                if (j==655) begin
                    j<=0; i<=0; frame_id<=frame_id+1;
                    if (frame_id==31) done<=1;
                end else j<=j+1;
            end
        end
    end
endmodule
module encoder_tb;
    reg clk=0, rstn=0;
    always #10 clk=~clk;
    wire done0,done1;
    encoder_case #(.FEC(0)) c0(clk,rstn,done0);
    encoder_case #(.FEC(1)) c1(clk,rstn,done1);
    initial begin
        #200 rstn=1; #4000 rstn=0; #100 rstn=1; // reset during input
        #30000 rstn=0; #100 rstn=1;            // reset during output
        wait(done0 && done1);
        $display("ENCODER_PASS modes=2 frames=64 bits=41984 stalls=on reset=on wrap=on");
        $finish;
    end
    initial #8000000 $fatal(1,"Timeout");
endmodule
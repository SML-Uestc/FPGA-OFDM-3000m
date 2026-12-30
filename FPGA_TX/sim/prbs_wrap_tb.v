`timescale 1ns / 1ps
// Test the same source/encoder connection as top, starting just before wrap.
module prbs_wrap_tb;
    reg clk = 0, rstn = 0;
    always #10 clk = ~clk;
    wire [15:0] frame_seq;
    wire header_active, header_first, ready, src_valid, src_bit, valid, dout;
    reg [655:0] expected [0:11];
    reg [15:0] rng;
    wire take = rng[0] && rng[3];
    integer frames, bit_index, payload_count;
    reg hold, held;

    data_gen source(.clk(clk), .rstn(rstn), .frame_seq(frame_seq),
        .header_active(header_active), .header_first(header_first),
        .data_req(ready), .data_valid(src_valid), .data_ser(src_bit));
    tx_frame_encoder #(.START_SEQ(16'hfffc)) enc(.clk(clk), .rstn(rstn),
        .frame_seq(frame_seq), .header_active(header_active), .header_first(header_first),
        .payload_ready(ready), .payload_valid(src_valid), .payload_bit(src_bit),
        .bit_out(dout), .bit_valid(valid), .bit_ready(take));

    initial begin
        $readmemb("prbs_expected.mem",expected);
        #200 rstn=1;
        #3000 rstn=0; // reset during payload
        #100 rstn=1;
        #18000 rstn=0; // reset during output
        #100 rstn=1;
        #3000000 $fatal(1,"Timeout");
    end

    always @(posedge clk) begin
        if (!rstn) begin
            frames<=0; bit_index<=0; payload_count<=0; hold<=0;
            rng<=16'hace1;
        end else begin
            rng<={rng[14:0],rng[15]^rng[13]^rng[12]^rng[10]};
            if (src_valid && ready) payload_count<=payload_count+1;
            if (hold && (!valid || dout!==held)) $fatal(1,"Lost stalled bit");
            hold<=valid && !take;
            held<=dout;
            if (valid && take) begin
                if (frame_seq !== ((65532+frames)&65535) || payload_count!=512 ||
                    dout!==expected[frames][655-bit_index])
                    $fatal(1,"Mismatch frame=%d seq=%d bit=%d",frames,frame_seq,bit_index);
                if (bit_index==655) begin
                    if (frames==11) begin
                        $display("PRBS_WRAP_PASS frames=12 bits=7872 reset=on stalls=on");
                        $finish;
                    end
                    frames<=frames+1; bit_index<=0; payload_count<=0;
                end else bit_index<=bit_index+1;
            end
        end
    end
endmodule

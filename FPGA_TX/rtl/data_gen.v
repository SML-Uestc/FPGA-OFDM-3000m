`timescale 1ns / 1ps
// PRBS31 x^31+x^28+1. The encoder supplies its own sequence number.
// During the 16 header cycles, discard 16*64 stream bits before bit 0.
module data_gen(
    input  wire clk,
    input  wire rstn,
    input  wire [15:0] frame_seq,
    input  wire header_active,
    input  wire header_first,
    input  wire data_req,
    output wire data_valid,
    output wire data_ser
);
    reg [30:0] lfsr;

    function [30:0] advance64;
        input [30:0] state;
        integer i;
        reg [30:0] s;
        begin
            s = state;
            for (i=0; i<64; i=i+1)
                s = {s[29:0], s[30] ^ s[27]};
            advance64 = s;
        end
    endfunction

    wire [30:0] seed = {15'h7fff, frame_seq};
    assign data_valid = data_req;
    assign data_ser = lfsr[30];

    always @(posedge clk or negedge rstn) begin
        if (!rstn)
            lfsr <= 31'h7fffffff;
        else if (header_active)
            lfsr <= advance64(header_first ? seed : lfsr);
        else if (data_req)
            lfsr <= {lfsr[29:0], lfsr[30] ^ lfsr[27]};
    end
endmodule

`timescale 1ns / 1ps

// One frame = 656 mapper bits, MSB first. Input is the payload only.
// Defaults: 16 sequence bits, 512 payload bits and CCITT-FALSE over both.
// A new frame can start only after the mapper accepts the last output bit.
module tx_frame_encoder #(
    parameter integer ENABLE_FEC = 1,
    parameter [15:0] START_SEQ = 16'h0000
)(
    input  wire clk, rstn,
    input  wire payload_bit, payload_valid,
    output wire payload_ready,
    output wire bit_out, bit_valid,
    input  wire bit_ready,
    output wire [15:0] frame_seq,
    output wire header_active, header_first
);
    localparam integer K = ENABLE_FEC ? 34 : 41;
    localparam integer BODY = 16*K-16;  // sequence + payload
    reg [15:0] seq_no, crc;
    reg [9:0] count;
    reg [5:0] offset, col;
    reg [3:0] wr_row, rd_row;
    reg sending;
    reg [40:0] assembled;
    reg [40:0] words [0:15];

    // Bits [0:33] in arrival order occupy the non-power-of-two positions
    // 1..40. Positions 41..63 of the parent code are shortened to zero.
    // Array index 40 holds the original overall parity (position 64).
    function [40:0] secded;
        input [33:0] data;
        integer i,j;
        reg [5:0] parity;
        reg [40:0] word;
        begin
            word = 0;
            parity = 0;
            j = 0;
            for (i=1;i<=40;i=i+1) begin
                if ((i & (i-1)) != 0) begin
                    word[i-1] = data[j];
                    parity = parity ^ ({6{data[j]}} & i[5:0]);
                    j = j+1;
                end
            end
            for (i=0;i<6;i=i+1) word[(1<<i)-1] = parity[i];
            word[40] = ^word[39:0];
            secded = word;
        end
    endfunction

    wire header = count < 16;
    assign frame_seq = seq_no;
    assign header_active = rstn && !sending && header;
    assign header_first = header_active && (count == 0);
    wire trailer = count >= BODY;
    assign payload_ready = rstn && !sending && !header && !trailer;
    wire push = rstn && !sending && (header || trailer || payload_valid);
    wire next_bit = header ? seq_no[15-count[3:0]] :
                    trailer ? crc[15-count[3:0]] : payload_bit;
    wire feedback = next_bit ^ crc[15];
    // After K shifts, the earliest bit is bit 0.
    wire [40:0] updated = {next_bit,assembled[40:1]};
    wire [40:0] encoded = ENABLE_FEC ? secded(updated[40:7]) : updated;
    wire [40:0] selected = words[rd_row];
    assign bit_valid = rstn && sending;
    assign bit_out = bit_valid ? selected[col] : 1'b0;

    // No RAM reset needed. All rows are overwritten before sending.
    always @(posedge clk)
        if (push && offset==K-1) words[wr_row] <= encoded;

    always @(posedge clk or negedge rstn) begin
        if (!rstn) begin
            seq_no <= START_SEQ;
            crc <= 16'hffff;
            count <= 0;
            offset <= 0;
            wr_row <= 0;
            rd_row <= 0;
            col <= 0;
            sending <= 0;
            assembled <= 0;
        end else if (push) begin
            assembled <= updated;
            if (!trailer)
                crc <= {crc[14:0],1'b0} ^ (feedback ? 16'h1021 : 16'h0000);
            count <= count + 1'b1;
            if (offset == K-1) begin
                offset <= 0;
                wr_row <= wr_row + 1'b1;
                if (wr_row == 15) sending <= 1;
            end else offset <= offset + 1'b1;
        end else if (bit_valid && bit_ready) begin
            // Coded mode reads columns. CRC-only mode reads rows.
            if (rd_row == 15 && col == 40) begin
                sending <= 0;
                count <= 0;
                seq_no <= seq_no + 1'b1;
                crc <= 16'hffff;
                rd_row <= 0;
                col <= 0;
            end else if (ENABLE_FEC) begin
                rd_row <= rd_row + 1'b1;
                if (rd_row == 15) col <= col + 1'b1;
            end else if (col == 40) begin
                col <= 0;
                rd_row <= rd_row + 1'b1;
            end else col <= col + 1'b1;
        end
    end
endmodule
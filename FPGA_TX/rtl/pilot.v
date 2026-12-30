`timescale 1ns / 1ps

// Build a complete Hermitian spectrum before reading it. One 512-word
// RAM is sufficient at 50 MHz. Its synchronous output is also the AXIS
// holding register. The memory is never overwritten during a stalled read.
module pilot(
    input wire clk, rstn,
    input wire [15:0] pilot_din,
    input wire pilot_din_vld, pilot_din_rdy,
    output wire [15:0] pilot_dout,
    output reg pilot_dout_vld,
    output wire pilot_dout_rdy,
    output reg pilot_dout_last
);
    reg [8:0] bin_idx, read_addr;
    reg [15:0] mirror;
    reg neg_half, reading;

    wire is_pilot = (bin_idx==10 || bin_idx==19 || bin_idx==28 ||
                     bin_idx==45 || bin_idx==63 || bin_idx==80 || bin_idx==98);
    wire is_data = (bin_idx>=10 && bin_idx<=98 && !is_pilot);
    wire [15:0] value = is_pilot ? 16'h7f7f : is_data ? pilot_din : 16'b0;
    assign pilot_dout_rdy = rstn && !reading && !neg_half && is_data;
    wire writing = rstn && !reading && (neg_half || !is_data || pilot_din_vld);
    wire [8:0] write_addr = neg_half ? (9'd0 - bin_idx) : bin_idx;
    wire fetch = rstn && reading && !pilot_dout_last &&
                 (!pilot_dout_vld || pilot_din_rdy);
    Frame_RAM spectrum (
        .clka(clk), .ena(writing), .wea(writing), .addra(write_addr),
        .dina(neg_half ? mirror : value),
        .clkb(clk), .enb(fetch), .addrb(read_addr), .doutb(pilot_dout)
    );

    always @(posedge clk or negedge rstn) begin
        if (!rstn) begin
            bin_idx <= 0;
            neg_half <= 0;
            mirror <= 0;
            reading <= 0;
            read_addr <= 0;
            pilot_dout_vld <= 0;
            pilot_dout_last <= 0;
        end else if (writing) begin
            if (bin_idx == 256) begin
                bin_idx <= 0;
                reading <= 1;
            end else if (neg_half || bin_idx == 0) begin
                neg_half <= 0;
                bin_idx <= bin_idx + 1'b1;
            end else begin
                mirror <= {8'd0 - value[15:8],value[7:0]};
                neg_half <= 1;
            end
        end else if (fetch) begin
            pilot_dout_vld <= 1;
            pilot_dout_last <= (read_addr == 511);
            read_addr <= read_addr + 1'b1;
        end else if (pilot_dout_vld && pilot_din_rdy && pilot_dout_last) begin
            pilot_dout_vld <= 0;
            pilot_dout_last <= 0;
            reading <= 0;
        end
    end
endmodule
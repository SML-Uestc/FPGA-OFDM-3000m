`timescale 1ns / 1ps
module top #(
    parameter integer NUM_SYMBOLS = 2,
    // 1 = 64 bytes + SECDED + interleave; 0 = 78 bytes + CRC only.
    parameter integer ENABLE_FEC = 1
)(
    input wire clk_50M,
    output wire da_clk,
    output wire [7:0] da_data
);
    // Keep this divide-by-50 clock in sync with top.xdc.
    reg [4:0] cnt = 0;
    reg clk_dac_reg = 0;
    always @(posedge clk_50M) begin
        if (cnt == 24) begin
            cnt <= 0;
            clk_dac_reg <= ~clk_dac_reg;
        end else cnt <= cnt + 1'b1;
    end
    wire clk_dac = clk_dac_reg;
    wire rstn;
    glb_rstn u_glb_rstn(.clk(clk_50M), .o_rstn(rstn));

    wire payload_bit, payload_valid, payload_ready;
    wire data_gene, data_gene_vld, map_dout_rdy;
    wire [15:0] frame_seq;
    wire header_active, header_first;
    data_gen u_data_gen (
        .frame_seq(frame_seq), .header_active(header_active), .header_first(header_first),
        .clk(clk_50M), .rstn(rstn), .data_req(payload_ready),
        .data_valid(payload_valid), .data_ser(payload_bit)
    );
    tx_frame_encoder #(.ENABLE_FEC(ENABLE_FEC)) u_encoder (
        .clk(clk_50M), .rstn(rstn), .payload_bit(payload_bit),
        .payload_valid(payload_valid), .payload_ready(payload_ready),
        .frame_seq(frame_seq), .header_active(header_active), .header_first(header_first),
        .bit_out(data_gene), .bit_valid(data_gene_vld), .bit_ready(map_dout_rdy)
    );
    wire [15:0] map_dout, pilot_dout;
    wire map_dout_vld, pilot_dout_rdy, pilot_dout_vld, pilot_dout_last, ifft_dout_rdy;
    map u_map (
        .clk(clk_50M), .rstn(rstn), .map_din(data_gene),
        .map_din_vld(data_gene_vld), .map_din_rdy(pilot_dout_rdy),
        .map_dout(map_dout), .map_dout_vld(map_dout_vld), .map_dout_rdy(map_dout_rdy)
    );
    pilot u_pilot (
        .clk(clk_50M), .rstn(rstn), .pilot_din(map_dout),
        .pilot_din_vld(map_dout_vld), .pilot_din_rdy(ifft_dout_rdy),
        .pilot_dout(pilot_dout), .pilot_dout_vld(pilot_dout_vld),
        .pilot_dout_rdy(pilot_dout_rdy), .pilot_dout_last(pilot_dout_last)
    );
    wire [7:0] ifft_dout;
    wire ifft_dout_vld, ifft_dout_last, da_rdy;
    ifft u_ifft (
        .clk(clk_50M), .rstn(rstn), .ifft_din(pilot_dout),
        .ifft_din_vld(pilot_dout_vld), .ifft_din_rdy(da_rdy),
        .ifft_din_last(pilot_dout_last), .ifft_dout(ifft_dout),
        .ifft_dout_vld(ifft_dout_vld), .ifft_dout_rdy(ifft_dout_rdy),
        .ifft_dout_last(ifft_dout_last), .ifft_dout_Index()
    );
    // Only a two-symbol period contains all 656 bits.
    generate if (NUM_SYMBOLS != 2) begin : invalid_frame_size
        initial $fatal(1,"This TX frame format requires two symbols");
    end endgenerate
    da_send_with_fifo #(.NUM_SYMBOLS(NUM_SYMBOLS)) u_da_send_with_fifo (
        .clk(clk_50M), .clk_dac(clk_dac), .rstn(rstn),
        .data_in(ifft_dout), .data_vld(ifft_dout_vld),
        .da_data(da_data), .da_clk(da_clk), .da_rdy(da_rdy)
    );
    ila_0 ila_0_inst(.clk(clk_50M), .probe0(da_data));
endmodule
`timescale 1ns / 1ps

// One physical frame: PRE + NUM_SYMBOLS * (CP + IFFT) + one idle gap.
// The board uses FIFO Generator in independent-clock FWFT mode, depth 4096,
// prog_full at 2500.  A complete 1551-byte burst fits below the remaining
// 1596 entries.  NUM_SYMBOLS=1 is retained for the 975-sample regression.
module da_send_with_fifo #(
    parameter integer NUM_SYMBOLS = 2,
    parameter integer PREAMBLE_LEN = 250,
    parameter integer SYMBOL_LEN = 512,
    parameter integer CP_LEN = 64,
    // Old RTL suppressed wr_en on the last of 150 gap counts.
    // Here the parameter is the actual number of idle samples on the DAC.
    parameter integer GAP_SAMPLES = 149,
    parameter [7:0] IDLE_CODE = 8'd128
)(
    input  wire       clk,
    input  wire       clk_dac,
    input  wire       rstn,
    input  wire [7:0] data_in,
    input  wire       data_vld,
    output wire [7:0] da_data,
    output wire       da_clk,
    output wire       da_rdy
);

localparam integer BUFFER_LEN = NUM_SYMBOLS * SYMBOL_LEN;
localparam integer BUF_W = $clog2(BUFFER_LEN);
localparam integer IDX_W = $clog2(SYMBOL_LEN);
localparam integer SYM_W = (NUM_SYMBOLS > 1) ? $clog2(NUM_SYMBOLS) : 1;
localparam [2:0] FILL=0, WAIT_SPACE=1, PRE=2, PREFIX=3, PAYLOAD=4, GAP=5;

reg [2:0] state;
reg [BUF_W-1:0] fill_addr;
reg [SYM_W-1:0] sym;
reg [IDX_W-1:0] idx;
reg [7:0] preamble_rom [0:PREAMBLE_LEN-1];
reg [7:0] symbol_buf [0:BUFFER_LEN-1];
initial $readmemh("preamble_data_band_10to99_pre250.txt", preamble_rom);

// synthesis translate_off
initial begin
    if ((NUM_SYMBOLS != 1 && NUM_SYMBOLS != 2) || PREAMBLE_LEN != 250 ||
        SYMBOL_LEN != 512 || CP_LEN < 1 || CP_LEN > SYMBOL_LEN ||
        GAP_SAMPLES < 1 || GAP_SAMPLES > SYMBOL_LEN ||
        PREAMBLE_LEN + NUM_SYMBOLS*(SYMBOL_LEN+CP_LEN) + GAP_SAMPLES > 1596)
        $fatal(1,"Unsupported transmitter parameters or insufficient FIFO headroom");
end
// synthesis translate_on

wire fifo_full, fifo_empty, prog_full, wr_rst_busy, rd_rst_busy;
wire [7:0] fifo_dout;
wire wr_ready = rstn && !wr_rst_busy && !fifo_full;
wire rd_en = rstn && !rd_rst_busy && !fifo_empty;
assign da_rdy = rstn && !wr_rst_busy && (state == FILL);
wire take = da_rdy && data_vld;

// Separate the memory access from the reset logic so Vivado can infer RAM.
// Each 512-sample bank contains one already scaled IFFT symbol. The CP
// and payload read the same bank, with no additional scaling or clipping.
wire [BUF_W-1:0] read_addr = sym * SYMBOL_LEN + idx;
reg [7:0] symbol_q, preamble_q;
reg [2:0] source_q;
wire issuing = (state == PRE) || (state == PREFIX) ||
               (state == PAYLOAD) || (state == GAP);
always @(posedge clk) begin
    if (take)
        symbol_buf[fill_addr] <= data_in;
    if (wr_ready && (state == PREFIX || state == PAYLOAD))
        symbol_q <= symbol_buf[read_addr];
    if (wr_ready && state == PRE)
        preamble_q <= preamble_rom[idx];
end

// Registered read pipeline. When full, freeze both address and pending
// sample; the FIFO consumes that exact sample after space becomes available.
reg pending;
wire wea = pending && wr_ready;
wire [7:0] dina = (source_q == PRE) ? preamble_q :
                  (source_q == GAP) ? (8'd128 - IDLE_CODE) : symbol_q;
always @(posedge clk or negedge rstn) begin
    if (!rstn) begin
        pending <= 1'b0;
        source_q <= GAP;
    end else if (wr_rst_busy) begin
        pending <= 1'b0;
        source_q <= GAP;
    end else if (wr_ready) begin
        pending <= issuing;
        source_q <= state;
    end
end

always @(posedge clk or negedge rstn) begin
    if (!rstn) begin
        state <= FILL;
        fill_addr <= 0;
        sym <= 0;
        idx <= 0;
    end else if (wr_rst_busy) begin
        state <= FILL;
        fill_addr <= 0;
        sym <= 0;
        idx <= 0;
    end else begin
        case (state)
            FILL: if (take) begin
                if (fill_addr == BUFFER_LEN-1) begin
                    fill_addr <= 0;
                    state <= WAIT_SPACE;
                end else fill_addr <= fill_addr + 1'b1;
            end
            // Backpressure is applied to the next burst, not mid-symbol.
            WAIT_SPACE: if (!prog_full && wr_ready && !pending) begin
                idx <= 0;
                sym <= 0;
                state <= PRE;
            end
            PRE: if (wr_ready) begin
                if (idx == PREAMBLE_LEN-1) begin
                    idx <= SYMBOL_LEN-CP_LEN;
                    state <= PREFIX;
                end else idx <= idx + 1'b1;
            end
            PREFIX: if (wr_ready) begin
                if (idx == SYMBOL_LEN-1) begin
                    idx <= 0;
                    state <= PAYLOAD;
                end else idx <= idx + 1'b1;
            end
            PAYLOAD: if (wr_ready) begin
                if (idx == SYMBOL_LEN-1) begin
                    if (sym == NUM_SYMBOLS-1) begin
                        idx <= 0;
                        state <= GAP;
                    end else begin
                        sym <= sym + 1'b1;
                        idx <= SYMBOL_LEN-CP_LEN;
                        state <= PREFIX;
                    end
                end else idx <= idx + 1'b1;
            end
            GAP: if (wr_ready) begin
                if (idx == GAP_SAMPLES-1) begin
                    idx <= 0;
                    state <= FILL;
                end else idx <= idx + 1'b1;
            end
            default: begin
                state <= FILL;
                fill_addr <= 0;
                idx <= 0;
                sym <= 0;
            end
        endcase
    end
end

fifo_generator_0 fifo_generator_0_inst (
    .rst(~rstn), .wr_clk(clk), .rd_clk(clk_dac),
    .din(dina), .wr_en(wea), .rd_en(rd_en),
    .dout(fifo_dout), .full(fifo_full), .empty(fifo_empty),
    .prog_full(prog_full), .wr_rst_busy(wr_rst_busy), .rd_rst_busy(rd_rst_busy)
);

assign da_clk = ~clk_dac;
// FWFT presents the head word before the read edge. Register the word
// and its validity together; the DAC samples half a 1 MHz period later.
// No combinational 50 MHz reset or FIFO flag path goes to the DAC pins.
reg [7:0] dac_q = IDLE_CODE;
reg dac_active = 1'b0;
always @(posedge clk_dac) begin
    dac_active <= rd_en;
    // Saturate -128 to 255: 128 - (-128) would wrap to zero in 8 bits.
    dac_q <= rd_en ? ((fifo_dout == 8'h80) ? 8'd255 : (8'd128 - fifo_dout))
                   : IDLE_CODE;
end
assign da_data = dac_q;

endmodule

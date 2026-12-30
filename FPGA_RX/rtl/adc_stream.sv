// 50 MS/s input. Output j is sum(x[5*j ... 5*j+48]), no truncation.
module adc_stream (
    input wire adc_clk, adc_reset, input wire [9:0] adc, input wire otr,
    input wire tx_clk, tx_reset, send_enable,
    output wire [7:0] gmii_data, output wire gmii_en
);
    reg [9:0] taps[0:48];
    reg [15:0] acc, value;
    reg [5:0] fill;
    reg [2:0] phase;
    reg valid;
    reg [31:0] otr_total;
    integer k;
    wire [15:0] next_acc = acc + {6'd0,adc} - (fill==49 ? {6'd0,taps[48]} : 16'd0);
    always @(posedge adc_clk) begin
        for (k=48;k>0;k=k-1) taps[k] <= taps[k-1];
        taps[0] <= adc;
        if (adc_reset) begin
            acc<=0; fill<=0; phase<=0; valid<=0; value<=0; otr_total<=0;
        end else begin
            acc <= next_acc;
            if(fill<49) fill <= fill+1'b1;
            if(otr) otr_total<=otr_total+1'b1;
            valid <= 0;
            if(fill>=48) begin
                if(phase==0) begin
                    value <= next_acc;
                    valid <= 1;
                end
                phase <= phase==4 ? 0 : phase+1'b1;
            end
        end
    end

    // Admit only complete blocks of 640 samples. prog_full leaves 692 slots,
    // including margin for XPM flag latency. Skip an entire block on overflow.
    reg [9:0] pos;
    reg [63:0] base_index;
    reg [31:0] dropped;
    reg taking;
    wire almost_full, data_wbusy, meta_wbusy, meta_full;
    wire admit = !almost_full && !meta_full && !data_wbusy && !meta_wbusy;
    wire push = valid && (pos==0 ? admit : taking);
    wire commit = push && pos==639;
    always @(posedge adc_clk) begin
        if(adc_reset) begin
            pos<=0; base_index<=0; dropped<=0; taking<=0;
        end else if(valid) begin
            if(pos==0) taking<=admit;
            if(pos==639) begin
                pos<=0;
                base_index<=base_index+640;
                if(!taking) dropped<=dropped+640;
            end else pos<=pos+1'b1;
        end
    end

    wire [15:0] data_out;
    wire [127:0] meta_out;
    wire data_empty, meta_empty, data_rbusy, meta_rbusy;
    wire [13:0] words;
    wire pop, take_meta;
    wire ready = send_enable && !data_rbusy && !meta_rbusy &&
                 !meta_empty && !data_empty && words>=640;
    xpm_fifo_async #(
        .FIFO_MEMORY_TYPE("block"), .FIFO_WRITE_DEPTH(8192),
        .WRITE_DATA_WIDTH(16), .READ_DATA_WIDTH(16), .READ_MODE("fwft"),
        .FIFO_READ_LATENCY(0), .CDC_SYNC_STAGES(2), .RELATED_CLOCKS(1),
        .PROG_FULL_THRESH(7500), .RD_DATA_COUNT_WIDTH(14), .WR_DATA_COUNT_WIDTH(14),
        .USE_ADV_FEATURES("0402")
    ) samples (
        .rst(adc_reset), .wr_clk(adc_clk), .wr_en(push), .din(value),
        .wr_rst_busy(data_wbusy), .prog_full(almost_full),
        .rd_clk(tx_clk), .rd_en(pop), .dout(data_out), .empty(data_empty),
        .rd_data_count(words), .rd_rst_busy(data_rbusy),
        .sleep(1'b0), .injectdbiterr(1'b0), .injectsbiterr(1'b0)
    );
    // A descriptor is committed only after all its samples are in the FIFO.
    xpm_fifo_async #(
        .FIFO_MEMORY_TYPE("distributed"), .FIFO_WRITE_DEPTH(32),
        .WRITE_DATA_WIDTH(128), .READ_DATA_WIDTH(128), .READ_MODE("fwft"),
        .FIFO_READ_LATENCY(0), .CDC_SYNC_STAGES(2), .RELATED_CLOCKS(1),
        .USE_ADV_FEATURES("0000")
    ) descriptors (
        .rst(adc_reset), .wr_clk(adc_clk), .wr_en(commit),
        .din({base_index,dropped,otr_total}), .full(meta_full), .wr_rst_busy(meta_wbusy),
        .rd_clk(tx_clk), .rd_en(take_meta), .dout(meta_out),
        .empty(meta_empty), .rd_rst_busy(meta_rbusy),
        .sleep(1'b0), .injectdbiterr(1'b0), .injectsbiterr(1'b0)
    );
    udp_sender sender (
        .clk(tx_clk), .rst(tx_reset), .ready(ready),
        .descriptor(meta_out), .word_in(data_out), .pop(pop), .take_meta(take_meta),
        .gmii_data(gmii_data), .gmii_en(gmii_en)
    );
endmodule

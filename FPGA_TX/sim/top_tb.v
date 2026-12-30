`timescale 1ns / 1ps

// Run All in XSim. Compare the DAC samples on its rising edge with the
// exact IFFT output bytes accepted at the 50 MHz ready/valid interface.
module top_tb;
    parameter integer NUM_SYMBOLS = 2;
    parameter integer TEST_FRAMES = 8;
    localparam integer PERIOD = 250 + NUM_SYMBOLS*576 + 149;
    reg clk = 0;
    always #10 clk = ~clk;
    wire da_clk;
    wire [7:0] da_data;
    top #(.NUM_SYMBOLS(NUM_SYMBOLS)) u_top (
        .clk_50M(clk), .da_clk(da_clk), .da_data(da_data)
    );

    reg [7:0] pre [0:249];
    reg [7:0] samples [0:(TEST_FRAMES+6)*NUM_SYMBOLS*512-1];
    integer file_id;
    integer accepted = 0;
    integer sent = 0;
    integer pos, seg, src;
    reg [7:0] expected;
    reg seen_backpressure = 0;

    initial begin
        $readmemh("preamble_data_band_10to99_pre250.txt", pre);
        file_id = $fopen("da_out_sim_real_ip.txt", "w");
        if (!file_id) $fatal(1,"Cannot open DAC trace");
        #((TEST_FRAMES*PERIOD+1000)*1000);
        $fatal(1,"Timeout: accepted %0d IFFT samples, sent %0d DAC samples",accepted,sent);
    end

    always @(posedge clk) if (u_top.rstn) begin
        if (u_top.u_da_send_with_fifo.prog_full) seen_backpressure <= 1;
        if (u_top.u_da_send_with_fifo.wea && u_top.u_da_send_with_fifo.fifo_full)
            $fatal(1,"FIFO overflow");
        if (u_top.ifft_dout_vld && u_top.da_rdy) begin
            if (u_top.ifft_dout_last !== ((accepted % 512)==511))
                $fatal(1,"IFFT TLAST mismatch at sample %0d",accepted);
            if (^u_top.ifft_dout === 1'bx)
                $fatal(1,"Unknown IFFT sample %0d",accepted);
            samples[accepted] = u_top.ifft_dout;
            accepted = accepted+1;
        end
    end

    always @(posedge da_clk) if (u_top.rstn) begin
        if (u_top.u_da_send_with_fifo.dac_active === 1'b1) begin
            pos = sent % PERIOD;
            if (pos < 250)
                expected = (pre[pos] == 8'h80) ? 8'd255 : 8'd128-pre[pos];
            else if (pos < 250 + NUM_SYMBOLS*576) begin
                seg = (pos-250)/576;
                src = ((sent/PERIOD)*NUM_SYMBOLS + seg)*512
                    + (((pos-250)%576 + 448)%512);
                if (src >= accepted) $fatal(1,"Unbuffered symbol");
                expected = (samples[src] == 8'h80) ? 8'd255 : 8'd128-samples[src];
            end else
                expected = 8'd128;
            if (da_data !== expected || ^da_data === 1'bx)
                $fatal(1,"DAC mismatch at %0d: got %0d, expected %0d",sent,da_data,expected);
            $fdisplay(file_id,"%0d",da_data);
            sent = sent+1;
            if (sent % PERIOD == 0)
                $display("FRAME %0d checked, period=%0d",sent/PERIOD,PERIOD);
            if (sent == TEST_FRAMES*PERIOD) begin
                if (!seen_backpressure) $fatal(1,"prog_full not exercised");
                $fclose(file_id);
                $display("TX_PASS Ns=%0d frames=%0d samples=%0d",NUM_SYMBOLS,TEST_FRAMES,sent);
                $finish;
            end
        end else if (sent != 0)
            $fatal(1,"FIFO underflow at sample %0d",sent);
    end
    integer bits_fd;
    integer bit_count = 0;
    integer bin_count = 0;
    reg held = 0;
    reg [16:0] prev_bin;
    initial begin
        bits_fd = $fopen("mapper_bits.txt","w");
        if (!bits_fd) $fatal(1,"Cannot open mapper trace");
    end
    always @(posedge clk) if (u_top.rstn) begin
        if (held && (!u_top.pilot_dout_vld ||
                     {u_top.pilot_dout_last,u_top.pilot_dout} !== prev_bin))
            $fatal(1,"IFFT input changed while stalled");
        held <= u_top.pilot_dout_vld && !u_top.ifft_dout_rdy;
        prev_bin <= {u_top.pilot_dout_last,u_top.pilot_dout};
        if (u_top.pilot_dout_vld && u_top.ifft_dout_rdy) begin
            if (u_top.pilot_dout_last !== (bin_count%512==511))
                $fatal(1,"IFFT input TLAST mismatch at %0d",bin_count);
            if (^u_top.pilot_dout === 1'bx) $fatal(1,"Unknown IFFT input");
            bin_count = bin_count + 1;
        end
        if (u_top.data_gene_vld && u_top.map_dout_rdy && bit_count < TEST_FRAMES*656) begin
            $fwrite(bits_fd,"%b",u_top.data_gene);
            bit_count = bit_count + 1;
            if (bit_count%656==0) $fwrite(bits_fd,"\n");
            if (bit_count==TEST_FRAMES*656) $fclose(bits_fd);
        end
    end

endmodule

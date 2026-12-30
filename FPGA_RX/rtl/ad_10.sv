// DaVinci Pro XC7A100T. ADC pins preserved from Rec_ad; bottom-board ETH0 TX.
// Capture AD2 data and OTR on the falling edge of the 50 MHz clock (180 deg).
// Downstream processing remains on the rising edge, 10 ns later.
module ad_10(
    input wire sys_clk, sys_rst_n,
    input wire [9:0] ad_data_2, input wire ad_otr_2,
    output wire ad_clk_2, ad_oe_2,
    output wire eth_rst_n, eth_txc, eth_tx_ctl, output wire [3:0] eth_txd
);
    wire fb,fbb,out0,out1,out2,locked,clka,clka_fwd,clkt;
    MMCME2_BASE #(.CLKIN1_PERIOD(20.0),.CLKFBOUT_MULT_F(20.0),
        .DIVCLK_DIVIDE(1),.CLKOUT0_DIVIDE_F(20.0),
        // Compensate ODDR + OBUF propagation on AD_CLK2 only. 1 GHz VCO,
        // 25 steps of 125 ps = 3.125 ns advance. AD2 registers still use
        // the 180-degree edge of clka (13.125 ns from the ODDR drive edge).
        .CLKOUT1_DIVIDE(20),.CLKOUT1_PHASE(-56.250),
        .CLKOUT2_DIVIDE(8))
    main_clock (.CLKIN1(sys_clk),.RST(1'b0),.PWRDWN(1'b0),.LOCKED(locked),
                .CLKFBIN(fbb),.CLKFBOUT(fb),.CLKOUT0(out0),.CLKOUT1(out1),.CLKOUT2(out2));
    BUFG fb_buf (.I(fb),.O(fbb));
    BUFG adc_buf (.I(out0),.O(clka));
    BUFG adc_pin_buf (.I(out1),.O(clka_fwd));
    BUFG tx_buf (.I(out2),.O(clkt));
    assign ad_oe_2=1'b0;
    ODDR #(.DDR_CLK_EDGE("SAME_EDGE")) adc_clock_ddr
        (.Q(ad_clk_2),.C(clka_fwd),.CE(1'b1),.D1(1'b1),.D2(1'b0),.R(1'b0),.S(1'b0));

    wire reset_n=sys_rst_n && locked;
    (* ASYNC_REG="TRUE" *) reg [7:0] a_rst, t_rst;
    always @(posedge clka or negedge reset_n)
        if(!reset_n) a_rst<=8'hFF; else a_rst<={a_rst[6:0],1'b0};
    always @(posedge clkt or negedge reset_n)
        if(!reset_n) t_rst<=8'hFF; else t_rst<={t_rst[6:0],1'b0};

    // Hold PHY reset for 16.78 ms; keep counting samples after release.
    reg [21:0] startup=0;
    always @(posedge clkt)
        if(t_rst[7]) startup<=0;
        else if(!startup[21]) startup<=startup+1'b1;
    assign eth_rst_n=startup[21]; // 2^21 / 125M = 16.78 ms
    (* ASYNC_REG="TRUE" *) reg [2:0] phy_sync=0;
    always @(posedge clka)
        if(a_rst[7]) phy_sync<=0; else phy_sync<={phy_sync[1:0],startup[21]};

    (* IOB="TRUE" *) reg [9:0] sample;
    (* IOB="TRUE" *) reg overrange;
    always @(negedge clka) begin sample<=ad_data_2; overrange<=ad_otr_2; end
    wire [7:0] txd;
    wire en;
    adc_stream stream (
        .adc_clk(clka), .adc_reset(!phy_sync[2]), .adc(sample), .otr(overrange),
        .tx_clk(clkt), .tx_reset(!startup[21]), .send_enable(1'b1),
        .gmii_data(txd), .gmii_en(en)
    );
    // As in the board reference design, the PHY provides the TX clock skew.
    ODDR #(.DDR_CLK_EDGE("SAME_EDGE")) tx_clock_ddr
        (.Q(eth_txc),.C(clkt),.CE(1'b1),.D1(1'b1),.D2(1'b0),.R(1'b0),.S(1'b0));
    ODDR #(.DDR_CLK_EDGE("SAME_EDGE")) tx_ctl_ddr
        (.Q(eth_tx_ctl),.C(clkt),.CE(1'b1),.D1(en),.D2(en),.R(1'b0),.S(1'b0));
    genvar i;
    generate for(i=0;i<4;i=i+1) begin: tx_bus
        ODDR #(.DDR_CLK_EDGE("SAME_EDGE")) tx_data_ddr
            (.Q(eth_txd[i]),.C(clkt),.CE(1'b1),.D1(txd[i]),.D2(txd[i+4]),.R(1'b0),.S(1'b0));
    end endgenerate
endmodule

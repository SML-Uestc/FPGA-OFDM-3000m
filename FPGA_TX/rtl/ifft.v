`timescale 1ns / 1ps

module ifft(
	input				clk				,
	input				rstn  	     	,			
	input	[15:0]		ifft_din   		,
	input				ifft_din_vld	,	
	input				ifft_din_rdy	,
	input				ifft_din_last   ,
	output	[7:0]		ifft_dout    	,	
	output				ifft_dout_vld	,	
	output				ifft_dout_rdy	,
	output				ifft_dout_last  ,
	output	[7:0]		ifft_dout_Index		
);

wire 	[23 : 0] 	s_axis_config_tdata		;
wire 				s_axis_config_tvalid    ;
wire 				s_axis_config_tready    ;

wire 	[15 : 0] 	s_axis_data_tdata       ;
wire 				s_axis_data_tvalid      ;
wire 				s_axis_data_tready      ;
wire 				s_axis_data_tlast	    ;

wire 	[15 : 0]	m_axis_data_tdata	    ;
wire 	[7 : 0] 	m_axis_data_tuser	    ;
wire 				m_axis_data_tvalid	    ;
wire 				m_axis_data_tready	    ;
wire 				m_axis_data_tlast	    ;

assign	s_axis_config_tdata	= 24'd0;
assign	s_axis_config_tvalid= 1'b1;

assign	s_axis_data_tdata    = ifft_din;
assign	s_axis_data_tvalid   = ifft_din_vld;
assign  s_axis_data_tlast	 = ifft_din_last;


assign	ifft_dout_rdy  		= s_axis_data_tready	;
assign 	ifft_dout			= m_axis_data_tdata[7:0];
assign	ifft_dout_Index		= m_axis_data_tuser		;
assign	ifft_dout_vld		= m_axis_data_tvalid	;
assign	m_axis_data_tready	= ifft_din_rdy			;
assign	ifft_dout_last		= m_axis_data_tlast		;

IFFT u_ifft_ip (
  .aclk(clk),                                                // input wire aclk
  .aresetn(rstn),                                          // input wire aresetn
  .s_axis_config_tdata(s_axis_config_tdata),                  // input wire [15 : 0] s_axis_config_tdata
  .s_axis_config_tvalid(s_axis_config_tvalid),                // input wire s_axis_config_tvalid
  .s_axis_config_tready(s_axis_config_tready),                // output wire s_axis_config_tready
  .s_axis_data_tdata(s_axis_data_tdata),                      // input wire [15 : 0] s_axis_data_tdata
  .s_axis_data_tvalid(s_axis_data_tvalid),                    // input wire s_axis_data_tvalid
  .s_axis_data_tready(s_axis_data_tready),                    // output wire s_axis_data_tready
  .s_axis_data_tlast(s_axis_data_tlast),                      // input wire s_axis_data_tlast
  .m_axis_data_tdata(m_axis_data_tdata),                      // output wire [15 : 0] m_axis_data_tdata
  .m_axis_data_tuser(m_axis_data_tuser),                      // output wire [7 : 0] m_axis_data_tuser
  .m_axis_data_tvalid(m_axis_data_tvalid),                    // output wire m_axis_data_tvalid
  .m_axis_data_tready(m_axis_data_tready),                    // input wire m_axis_data_tready
  .m_axis_data_tlast(m_axis_data_tlast),                      // output wire m_axis_data_tlast
  .m_axis_status_tdata(),                  // output wire [7 : 0] m_axis_status_tdata
  .m_axis_status_tvalid(),                // output wire m_axis_status_tvalid
  .m_axis_status_tready(1'b1),                				  // input wire m_axis_status_tready
  .event_frame_started(),                  // output wire event_frame_started
  .event_tlast_unexpected(),            // output wire event_tlast_unexpected
  .event_tlast_missing(),                  // output wire event_tlast_missing
  .event_status_channel_halt(),      // output wire event_status_channel_halt
  .event_data_in_channel_halt(),    // output wire event_data_in_channel_halt
  .event_data_out_channel_halt()  // output wire event_data_out_channel_halt
);

endmodule

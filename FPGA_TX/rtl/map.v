`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 2024/07/19 09:31:51
// Design Name: 
// Module Name: map
// Project Name: 
// Target Devices: 
// Tool Versions: 
// Description: 
// 
// Dependencies: 
// 
// Revision:
// Revision 0.01 - File Created
// Additional Comments:
// 
//////////////////////////////////////////////////////////////////////////////////


module map(
	input clk,
	input rstn,
	
	input map_din,                              //连接data_gen的数据，一位数据
	input map_din_vld,                          //连接data_gen的data_valid
	input map_din_rdy,                          //连接polit的pilot_dout_rdy
	
	output [15:0]map_dout,
	output reg map_dout_vld,                    //连接polit的pilot_din_vld
	output map_dout_rdy
    );
	
parameter cnt_MAX = 3;
wire					wr_en			;
wire					rd_en			;
reg						full			;

reg 		[2:0]		cnt				;	
wire					cnt_last		;

reg			[3:0]		map_din_r		;
reg			[7:0]		map_dout_Re		;
reg			[7:0]		map_dout_Im		;

assign	wr_en	 = map_dout_rdy & map_din_vld ;//与上游握手成功，开始接收数据
assign	rd_en	 = map_din_rdy & map_dout_vld ;//与下游握手成功，开始输出
assign	map_dout_rdy = ~full;                  //只要不满，就向上游gen模块要数据

//什么时候向下游发送有效
always @(posedge clk or negedge rstn)	
	if(!rstn)
		map_dout_vld <= 1'b0;                  //给polit模块的发送标志无效
	else if(rd_en)                             //给polit模块的发送数据后立马停止发送
		map_dout_vld <= 1'b0;
	else if(full)
		map_dout_vld <= 1'b1;                  //满了就发送有效，等待下游接收
	
//接收完毕，寄存器状态为满，下游读取之后变空
always @(posedge clk or negedge rstn)
	if(!rstn)                                  //上电不满
		full <= 1'b0;
	else if(rd_en)                             //满了会等待下游接收，接收后清空，不满
		full <= 1'b0;
	else if(cnt_last & wr_en)                  //从上游接收完四位数据，满了
		full <= 1'b1;

//因为gen模块生成的是4位数，通过map_din一位一位传过来，所以要传四次
always@(posedge clk or negedge rstn)begin
	if(!rstn)
		cnt <= 'b0;                            
	else if(wr_en)                             //从gen模块接收数据时cnt要计数四次，接收四位数
		cnt <= (cnt == cnt_MAX) ? 0 : cnt + 1'b1;
	else
		cnt <= cnt;
end

assign cnt_last = (cnt == cnt_MAX) ? 1 : 0;    //计数器计到4的标志位，把上游所有四位数据接收完毕
	
always@(posedge clk or negedge rstn ) begin
    if(!rstn) begin 
        map_din_r <= 0;  
    end  
    else if( wr_en ) begin                     //把从上游gen模块接收到数据一位一位存进map_din_r中
		case(cnt)
		0: map_din_r[3] <= map_din;
		1: map_din_r[2] <= map_din;
		2: map_din_r[1] <= map_din;
		3: map_din_r[0] <= map_din;
		default:;
		endcase 
    end 
end	

assign	map_dout = {map_dout_Im, map_dout_Re};  //把要发送给polit下游的数据分为两部分

always@(posedge clk or negedge rstn ) begin
   if(!rstn) begin 
       map_dout_Re  <= 0;
       map_dout_Im  <= 0;
   end
   else if( full & ~rd_en) begin                //从gen模块发来的数据已经接收完了，但还没往
	   case(map_din_r[1:0])                     //下游polit发送数据的时候,对数据进行映射
		   2'b00: map_dout_Im <= 8'b1100_0011;//195 
		   2'b01: map_dout_Im <= 8'b1110_1100;//236
		   2'b10: map_dout_Im <= 8'b0011_1101;//61
		   2'b11: map_dout_Im <= 8'b0001_0100;//20
	   default:map_dout_Im <= 0;
	   endcase
	   case(map_din_r[3:2])
		   2'b00: map_dout_Re <= 8'b1100_0011; //195
		   2'b01: map_dout_Re <= 8'b1110_1100; //236
		   2'b10: map_dout_Re <= 8'b0011_1101; //61
		   2'b11: map_dout_Re <= 8'b0001_0100; //20
	   default: map_dout_Re <= 0;
	   endcase
	   // map_dout_Index <= map_dout_Index + 1;
   end
end	

endmodule

`timescale 1ns / 1ps

module glb_rstn(
    input clk,
    output o_rstn
);

// 500 * 20ns = 10,000ns = 10us 
// 足够覆盖 1MHz 慢时钟的 10 个周期，完美满足 FIFO >3个周期的要求
parameter RST_OVR = 500; 

reg [9:0] rst_cnt = 'b0; // 位宽必须大于 500 (10位最大可以数到 1023)

// 当计数器还没数到 500 时，输出 0 (复位有效)
// 当数满 500 后，输出 1 (复位释放)
assign o_rstn = (rst_cnt >= RST_OVR) ? 1'b1 : 1'b0;

always@(posedge clk)begin
    if(rst_cnt < RST_OVR)
        rst_cnt <= rst_cnt + 1'b1;
    else
        rst_cnt <= rst_cnt; // 计数满后停止，保持最高状态
end

endmodule
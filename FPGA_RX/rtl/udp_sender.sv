// One fixed-size IPv4 multicast datagram, TTL 1. No ARP or host MAC setup.
// Dedicated point-to-point Ethernet port only. 125 MHz GMII, 8 bits/clock.
module udp_sender (
    input wire clk,rst,ready, input wire [127:0] descriptor,
    input wire [15:0] word_in, output wire pop, take_meta,
    output reg [7:0] gmii_data, output reg gmii_en
);
    // IPv4 checksum A4FE for the exact 20-byte header below. IPv4 UDP checksum
    // disabled (0000). Ethernet FCS covers from destination MAC through payload.
    localparam [399:0] PREFIX = {
        64'h55555555555555D5,
        48'h01005E7F1E01,48'h025243414401,16'h0800,
        16'h4500,16'h053C,16'h0000,16'h4000,16'h0111,16'hA4FE,
        32'hC0A8010A,32'hEFFF1E01,
        16'd5001,16'd5001,16'h0528,16'h0000
    };
    function automatic [31:0] crc_octet(input [31:0] state,input [7:0] octet);
        integer i;
        reg [31:0] w;
        begin
            w = state ^ {24'd0,octet};
            for(i=0;i<8;i=i+1)
                w = (w>>1) ^ (w[0] ? 32'hEDB88320 : 32'd0);
            crc_octet=w;
        end
    endfunction
    reg [31:0] pkt_seq,crc;
    reg [655:0] header;
    reg [10:0] idx;
    reg [3:0] gap;
    reg active;
    wire [7:0] octet = idx<82 ? header[655:648] :
                        (idx[0] ? word_in[7:0] : word_in[15:8]);
    assign take_meta = !rst && !active && gap==0 && ready;
    assign pop = !rst && active && idx>=82 && idx<1362 && idx[0];
    always @(posedge clk) begin
        if(rst) begin
            active<=0; pkt_seq<=0; crc<=32'hFFFFFFFF; idx<=0; gap<=0;
            gmii_en<=0; gmii_data<=0;
        end else begin
            gmii_en<=active;
            gmii_data<=0;
            if(!active) begin
                if(gap!=0) gap<=gap-1'b1;
                if(take_meta) begin
                    // OF10, v1, flags=0, count, sequence, sample index,
                    // dropped samples, OTR events through last point, sample rate.
                    header<={PREFIX,32'h4F463130,8'd1,8'd0,16'd640,
                             pkt_seq,descriptor,32'd10000000};
                    active<=1; idx<=0; crc<=32'hFFFFFFFF;
                    pkt_seq<=pkt_seq+1'b1;
                end
            end else begin
                idx<=idx+1'b1;
                if(idx<82) header<={header[647:0],8'h00};
                if(idx<1362) begin
                    gmii_data<=octet;
                    if(idx>=8) crc<=crc_octet(crc,octet);
                end else begin
                    gmii_data<=~crc[7:0];
                    crc<={8'd0,crc[31:8]};
                    if(idx==1365) begin active<=0; gap<=12; end
                end
            end
        end
    end
endmodule

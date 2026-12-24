module gpio_ctrl (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       wr_en,
    input  wire [7:0] din,
    output wire [7:0] dout,
    inout  wire [7:0] pad
);
    assign dout = din;
    assign pad  = wr_en ? din : 8'hzz;
endmodule

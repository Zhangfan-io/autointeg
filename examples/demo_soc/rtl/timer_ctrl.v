module timer_ctrl (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        enable,
    input  wire [15:0] compare,
    output wire [15:0] count,
    output wire        irq
);
    assign count = compare;
    assign irq   = enable;
endmodule

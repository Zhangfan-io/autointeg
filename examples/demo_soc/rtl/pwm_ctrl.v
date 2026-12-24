module pwm_ctrl (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] duty,
    output wire       pwm_out
);
    assign pwm_out = ^duty;
endmodule

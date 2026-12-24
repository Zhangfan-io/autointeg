module uart_ctrl (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] rx_data,
    input  wire       rx_valid,
    output wire [7:0] tx_data,
    output wire       tx_valid,
    output wire       busy
);
    assign tx_data  = rx_data;
    assign tx_valid = rx_valid;
    assign busy     = 1'b0;
endmodule

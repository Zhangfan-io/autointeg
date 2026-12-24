module spi_ctrl (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       start,
    input  wire [7:0] tx_data,
    input  wire       miso,
    output wire [7:0] rx_data,
    output wire       done,
    output wire       sclk,
    output wire       mosi
);
    assign rx_data = tx_data;
    assign done    = start;
    assign sclk    = clk;
    assign mosi    = tx_data[0];
endmodule

`timescale 1ns/1ns

module uart
(

	input                       pclk,
    input      [3:0]	        uart_phantom,
    output    wire  [31:0]      uart_to_timer,
	input     [31:0]            uart_rx,
    output     reg  [31:0]      uart_tx,

    input  signal1,
    input  signal2,
    input  signal3,


    output     reg              no_use_test

);  

endmodule
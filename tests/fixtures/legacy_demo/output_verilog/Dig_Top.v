module Dig_Top (
    // Ports:
    input    wire     [31:0]   u_PinMux_uart_rx,
    output   wire     [31:0]   uart1_uart_tx
);

    // Wires:
    wire              u_rstn_gen_pclk;


    rstn_gen  u_rstn_gen(
        .pclk                 (u_rstn_gen_pclk)
    );

    ApbTop  u_Apb(
        .u_PinMux_uart_rx     (u_PinMux_uart_rx),
        .uart1_uart_tx        (uart1_uart_tx),
        .u_rstn_gen_pclk      (u_rstn_gen_pclk)
    );
endmodule

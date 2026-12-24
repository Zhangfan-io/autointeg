module u_TOP (
    // Ports:
);

    // Wires:
    wire     [31:0]   u_PinMux_uart_rx;
    wire     [31:0]   uart1_uart_tx;


    Dig_Top  u_Dig(
        .u_PinMux_uart_rx     (u_PinMux_uart_rx),
        .uart1_uart_tx        (uart1_uart_tx)
    );

    PinMux  u_PinMux(
        .uart_tx              ({~uart1_uart_tx[31:1],1'b0}),
        .uart_rx              (u_PinMux_uart_rx)
    );
endmodule

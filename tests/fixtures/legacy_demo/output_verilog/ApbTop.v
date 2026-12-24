module ApbTop (
    // Ports:
    input    wire     [31:0]   u_PinMux_uart_rx,
    output   wire     [31:0]   uart1_uart_tx,
    input    wire              u_rstn_gen_pclk
);

    // Wires:
    wire              timer1_signal1;
    wire              timer1_signal2;
    wire              timer1_signal3;
    wire              timer1_signal7;
    wire              timer1_signal8;
    wire              timer1_signal9;
    wire              uart1_no_use_test;
    wire     [31:0]   uart1_uart_to_timer;


    uart  uart1(
        .pclk                 (u_rstn_gen_pclk),
        .uart_rx              (u_PinMux_uart_rx ),
        .signal1              (timer1_signal1),
        .signal2              (timer1_signal2),
        .signal3              (timer1_signal3),
        .no_use_test          (uart1_no_use_test),
        .uart_to_timer        (uart1_uart_to_timer),
        .uart_tx              (uart1_uart_tx),
        .no_use_test          (uart1_no_use_test)
    );

    timer  timer1(
        .pclk                 (u_rstn_gen_pclk),
        .uart_to_timer        (uart1_uart_to_timer),
        .no_use_test          (),
        .signal1              (timer1_signal1),
        .signal2              (timer1_signal2),
        .signal3              (timer1_signal3),
        .signal7              (timer1_signal7),
        .signal8              (timer1_signal8),
        .signal9              (timer1_signal9)
    );

    uart  uart2(
        .signal1              (timer1_signal7),
        .signal2              (timer1_signal8),
        .signal3              (timer1_signal9),
        .uart_to_timer        (uart2_uart_to_timer),
        .uart_tx              (uart2_uart_tx),
        .no_use_test          (uart2_no_use_test)
    );
endmodule

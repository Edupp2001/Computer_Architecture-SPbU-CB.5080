// ============================================================================
// Синтезируемый контроллер часов.
//
// Один тактовый домен, один clk, все действия — по posedge clk.
// cmd — код операции, который в реальном железе приходил бы от
// синхронизированного дешифратора кнопок; в демо его шлёт пульт.
//
//   cmd = 000 COUNT  — обычный ход времени
//   cmd = 001 RESET  — 00:00:00
//   cmd = 010 HOUR   — час +1
//   cmd = 011 MIN    — минута +1
//
// В DUT нет задержек, системных задач и работы с FIFO: всё это в tb_clock.sv.
// ============================================================================
module clock_core (
    input  logic         clk,
    input  logic [3:0]   cmd,
    output clock_digits_t digits,
    output wire buzzer,
    output wire [23:0] alarm_time,
    output wire alarm_enabled
);
    localparam logic [3:0] C_COUNT = 4'd0;
    localparam logic [3:0] C_RESET = 4'd1;
    localparam logic [3:0] C_HOUR  = 4'd2;
    localparam logic [3:0] C_MIN   = 4'd3;

    clock_digits_t d;
    assign digits = d;

    bcd_with_carry a_s1,  b_s1,  q_s1;
    bcd_with_carry a_s10, b_s10, q_s10;
    bcd_with_carry a_m1,  b_m1,  q_m1;
    bcd_with_carry a_m10, b_m10, q_m10;
    bcd_with_carry a_h1,  b_h1,  q_h1;
    bcd_with_carry a_h10, b_h10, q_h10;

    localparam logic [3:0] C_ALARM_H = 4'd4;
    localparam logic [3:0] C_ALARM_M = 4'd5;
    localparam logic [3:0] C_ALARM_TOGGLE = 4'd6;
    logic [3:0] ah10, ah1, am10, am1, as10, as1;
    logic enabled;
    assign alarm_time = {ah10, ah1, am10, am1, as10, as1};
    assign alarm_enabled = enabled;
    assign buzzer = enabled && ({d.h10,d.h1,d.m10,d.m1,d.s10,d.s1} == alarm_time);

    // Independent BCD field decrement with wraparound.
    function automatic [7:0] dec_bcd(input [7:0] value, input [7:0] maximum);
        if (value == 0) dec_bcd = maximum;
        else if (value[3:0] == 0) dec_bcd = {value[7:4] - 4'd1, 4'd9};
        else dec_bcd = value - 8'd1;
    endfunction

    always @(posedge clk) begin
        if (cmd == C_RESET) begin
            {ah10, ah1, am10, am1, as10, as1} <= 24'd0;
            enabled <= 1'b0;
        end else if (cmd == C_ALARM_H) begin
            if (ah10 == 2 && ah1 == 3) begin
                ah10 <= 0; ah1 <= 0;
            end else if (ah1 == 9) begin
                ah10 <= ah10 + 1'b1; ah1 <= 0;
            end else ah1 <= ah1 + 1'b1;
        end else if (cmd == C_ALARM_M) begin
            if (am1 == 9) begin
                am1 <= 0;
                am10 <= (am10 == 5) ? 4'd0 : am10 + 1'b1;
            end else am1 <= am1 + 1'b1;
        end else if (cmd == 4'd11) {ah10, ah1} <= dec_bcd({ah10, ah1}, 8'h23);
        else if (cmd == 4'd12) {am10, am1} <= dec_bcd({am10, am1}, 8'h59);
        else if (cmd == 4'd13) begin
            if (as1 == 9) begin
                as1 <= 0;
                as10 <= (as10 == 5) ? 4'd0 : as10 + 1'b1;
            end else as1 <= as1 + 1'b1;
        end else if (cmd == 4'd14) {as10, as1} <= dec_bcd({as10, as1}, 8'h59);
        else if (cmd == C_ALARM_TOGGLE) enabled <= ~enabled;
    end

    // Разрешения инкремента. Для COUNT это цепочка переносов,
    // для HOUR/MIN — прямая установка нужного разряда.
    // Десятки секунд/минут считают по модулю 6 (не по модулю 10),
    // поэтому их "переполнение" 5 -> 0 дешифруется отдельно.
    wire inc_s1  = (cmd == C_COUNT || cmd == 4'd7);
    wire inc_s10 = inc_s1 & q_s1.carry;
    wire sec_wrap = (d.s10 == 4'd5) && inc_s10;

    wire inc_m1  = (cmd == C_COUNT) ? (q_s10.carry | sec_wrap) : (cmd == C_MIN);
    wire inc_m10 = inc_m1 & q_m1.carry;
    wire min_wrap = (d.m10 == 4'd5) && inc_m10;

    wire inc_h1  = (cmd == C_COUNT) ? (q_m10.carry | min_wrap) : (cmd == C_HOUR);
    wire inc_h10 = inc_h1 & q_h1.carry;

    // a.digit — текущая цифра, a.carry — перенос из младшего разряда.
    // Второй операнд всегда 0: b.carry явно привязан, чтобы не было X.
    assign a_s1  = {d.s1,  inc_s1};
    assign a_s10 = {d.s10, inc_s10};
    assign a_m1  = {d.m1,  inc_m1};
    assign a_m10 = {d.m10, inc_m10};
    assign a_h1  = {d.h1,  inc_h1};
    assign a_h10 = {d.h10, inc_h10};

    assign b_s1  = {4'd0, 1'b0};
    assign b_s10 = {4'd0, 1'b0};
    assign b_m1  = {4'd0, 1'b0};
    assign b_m10 = {4'd0, 1'b0};
    assign b_h1  = {4'd0, 1'b0};
    assign b_h10 = {4'd0, 1'b0};

    bcd_alu u_s1  (.a(a_s1),  .b(b_s1),  .y(q_s1));
    bcd_alu u_s10 (.a(a_s10), .b(b_s10), .y(q_s10));
    bcd_alu u_m1  (.a(a_m1),  .b(b_m1),  .y(q_m1));
    bcd_alu u_m10 (.a(a_m10), .b(b_m10), .y(q_m10));
    bcd_alu u_h1  (.a(a_h1),  .b(b_h1),  .y(q_h1));
    bcd_alu u_h10 (.a(a_h10), .b(b_h10), .y(q_h10));

    // 23:59:59 -> 00:00:00, а не 24:00:00.
    wire hour_wrap = (d.h10 == 4'd2) && (d.h1 == 4'd3) && inc_h1;

    always @(posedge clk) begin
        if (cmd == C_RESET) begin
            d <= {6{4'd0}};
        end else if (cmd == 4'd8) begin
            {d.h10, d.h1} <= dec_bcd({d.h10, d.h1}, 8'h23);
        end else if (cmd == 4'd9) begin
            {d.m10, d.m1} <= dec_bcd({d.m10, d.m1}, 8'h59);
        end else if (cmd == 4'd10) begin
            {d.s10, d.s1} <= dec_bcd({d.s10, d.s1}, 8'h59);
        end else begin
            d.s1  <= inc_s1  ? q_s1.digit  : d.s1;
            d.s10 <= sec_wrap ? 4'd0 : (inc_s10 ? q_s10.digit : d.s10);

            d.m1  <= inc_m1  ? q_m1.digit  : d.m1;
            d.m10 <= min_wrap ? 4'd0 : (inc_m10 ? q_m10.digit : d.m10);

            if (hour_wrap) begin
                d.h1  <= 4'd0;
                d.h10 <= 4'd0;
            end else begin
                d.h1  <= inc_h1  ? q_h1.digit  : d.h1;
                d.h10 <= inc_h10 ? q_h10.digit : d.h10;
            end
        end
    end
endmodule

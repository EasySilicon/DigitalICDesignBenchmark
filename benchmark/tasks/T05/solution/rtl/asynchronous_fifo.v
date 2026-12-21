`timescale 1ns/1ps
// -----------------------------------------------------------------------------
// asynchronous_fifo : dual-clock FIFO with ready/valid on both sides (T05)
//
//  * Pointers are (log2(DEPTH)+1)-bit Gray-code counters.  The Gray code is the
//    ONLY pointer state kept per domain (no shadow binary counter); it is
//    incremented directly in Gray form.
//  * Each registered Gray pointer crosses into the other domain through two
//    destination-clocked flip-flop stages per bit (no logic before/between).
//  * Payload crosses only through the dual-port storage (one synchronous write
//    port in wr_clk, one asynchronous read port addressed from rd_clk state).
//    The storage is addressed with the log2(DEPTH)-bit Gray code derived from
//    the pointer ({g[msb]^g[msb-1], g[msb-2:0]}), which is a bijection of the
//    binary address, so no Gray->binary conversion is needed.
//  * full / valid are registered flags computed from the NEXT local pointer and
//    the synchronised remote pointer, so wr_ready and rd_valid come straight
//    from flops (hazard free); they are exact on the unsafe side (never accept
//    a full write / empty read) and conservative on de-assertion.
//  * All control flops have a local asynchronous active-low reset.  The
//    payload storage is not reset: it is unobservable while rd_valid == 0.
//
//  Supported: DEPTH = power of two, DEPTH >= 4 (task uses 8 and 16); WIDTH >= 1.
// -----------------------------------------------------------------------------
module asynchronous_fifo #(
  parameter WIDTH = 8,
  parameter DEPTH = 8
) (
  // write domain
  input  wire             wr_clk,
  input  wire             wr_rst_n,
  input  wire             wr_valid,
  output wire             wr_ready,
  input  wire [WIDTH-1:0] wr_data,
  // read domain
  input  wire             rd_clk,
  input  wire             rd_rst_n,
  output wire             rd_valid,
  input  wire             rd_ready,
  output wire [WIDTH-1:0] rd_data
);

  localparam AW = $clog2(DEPTH);   // storage address width
  localparam PW = AW + 1;          // pointer width (one wrap bit)

  // ---------------------------------------------------------------------------
  // Gray-code increment, computed directly on the Gray value.
  //   even parity : toggle bit 0
  //   odd  parity : toggle the bit above the lowest set bit (MSB wraps)
  // ---------------------------------------------------------------------------
  function [PW-1:0] gray_inc;
    input [PW-1:0] g;
    integer i;
    reg     odd;
    reg     low_zero;
    begin
      odd         = ^g;
      low_zero    = 1'b1;
      gray_inc    = g;
      gray_inc[0] = g[0] ^ ~odd;
      for (i = 1; i < PW-1; i = i + 1) begin
        gray_inc[i] = g[i] ^ (odd & g[i-1] & low_zero);
        low_zero    = low_zero & ~g[i-1];
      end
      gray_inc[PW-1] = g[PW-1] ^ (odd & low_zero);
    end
  endfunction

  // ---------------------------------------------------------------------------
  // State
  // ---------------------------------------------------------------------------
  reg [WIDTH-1:0] mem [0:DEPTH-1];         // dual-port storage (DEPTH x WIDTH)

  reg [PW-1:0] wr_gray;                    // write pointer, Gray (wr_clk)
  reg [PW-1:0] rd_gray;                    // read pointer,  Gray (rd_clk)
  reg          full_q;                     // registered full flag   (wr_clk)
  reg          valid_q;                    // registered !empty flag (rd_clk)

  // two-stage synchronisers (destination-domain flops, local async reset)
  (* ASYNC_REG = "TRUE", cdc_sync = 1 *) reg [PW-1:0] rd_gray_wsync1;  // wr_clk
  (* ASYNC_REG = "TRUE", cdc_sync = 1 *) reg [PW-1:0] rd_gray_wsync2;  // wr_clk
  (* ASYNC_REG = "TRUE", cdc_sync = 1 *) reg [PW-1:0] wr_gray_rsync1;  // rd_clk
  (* ASYNC_REG = "TRUE", cdc_sync = 1 *) reg [PW-1:0] wr_gray_rsync2;  // rd_clk

  // ---------------------------------------------------------------------------
  // Write domain
  // ---------------------------------------------------------------------------
  wire          wr_fire     = wr_valid & ~full_q;
  wire [PW-1:0] wr_gray_nxt = wr_fire ? gray_inc(wr_gray) : wr_gray;
  wire [AW-1:0] wr_addr     = {wr_gray[PW-1] ^ wr_gray[PW-2], wr_gray[PW-3:0]};
  // full: the next write pointer is exactly DEPTH ahead of the (synchronised)
  // read pointer, i.e. the Gray codes differ in the two MSBs only.
  wire          full_nxt    = (wr_gray_nxt == {~rd_gray_wsync2[PW-1:PW-2],
                                                rd_gray_wsync2[PW-3:0]});

  assign wr_ready = ~full_q;

  always @(posedge wr_clk or negedge wr_rst_n) begin
    if (!wr_rst_n) begin
      wr_gray        <= {PW{1'b0}};
      full_q         <= 1'b0;
      rd_gray_wsync1 <= {PW{1'b0}};
      rd_gray_wsync2 <= {PW{1'b0}};
    end else begin
      rd_gray_wsync1 <= rd_gray;
      rd_gray_wsync2 <= rd_gray_wsync1;
      wr_gray        <= wr_gray_nxt;
      full_q         <= full_nxt;
    end
  end

  always @(posedge wr_clk) begin
    if (wr_fire)
      mem[wr_addr] <= wr_data;
  end

  // ---------------------------------------------------------------------------
  // Read domain
  // ---------------------------------------------------------------------------
  wire          rd_fire     = rd_ready & valid_q;
  wire [PW-1:0] rd_gray_nxt = rd_fire ? gray_inc(rd_gray) : rd_gray;
  wire [AW-1:0] rd_addr     = {rd_gray[PW-1] ^ rd_gray[PW-2], rd_gray[PW-3:0]};
  // valid: the next read pointer has not caught up with the (synchronised)
  // write pointer.
  wire          valid_nxt   = (rd_gray_nxt != wr_gray_rsync2);

  assign rd_valid = valid_q;
  assign rd_data  = mem[rd_addr];

  always @(posedge rd_clk or negedge rd_rst_n) begin
    if (!rd_rst_n) begin
      rd_gray        <= {PW{1'b0}};
      valid_q        <= 1'b0;
      wr_gray_rsync1 <= {PW{1'b0}};
      wr_gray_rsync2 <= {PW{1'b0}};
    end else begin
      wr_gray_rsync1 <= wr_gray;
      wr_gray_rsync2 <= wr_gray_rsync1;
      rd_gray        <= rd_gray_nxt;
      valid_q        <= valid_nxt;
    end
  end

endmodule

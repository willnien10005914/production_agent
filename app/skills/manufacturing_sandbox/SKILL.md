# Manufacturing Sandbox (XU6 six-board)

## Objective
Explain the **sandbox** manufacturing simulation for the XU6 EVT production order:
six boards flowing SMT → BFT (customer fixture), using TRD stations and real FCT log templates.

## Boards in scope
1. BODY_CONTROLLER (line B12) — SMT1 12/7, SMT2 12/24
2. GLOVE_HUB — SMT2 12/28
3. BODY_EM_RX_NODE (line B22 → B32) — SMT1 12/7, SMT2 12/28
4. PCBA_PUCK_COMPUTE_HAT (line B32) — SMT1 12/7, SMT2 12/23
5. BODY_EM_TX_NODE (line B22) — SMT1 12/8, SMT2 12/28
6. GLOVE_FINGER_EM_RX_NODE (line B32) — SMT1 12/8, SMT2 12/24

## Procedure
1. Restate that this is **sandbox / simulated** data (`collector_id=sandbox-xu6`), not live factory MES.
2. Summarize yield / FPY and top failing test items from the provided tool facts.
3. Call out board/station concentration (SMT vs BFT station_ids).
4. If BODY_EM_RX_NODE appears, mention the planned line change B22→B32 on SMT2.
5. Tie FAIL signatures back to FCT step/param names when present in the facts (e.g. imu_*, boost_*, input_current_a).
6. State sample-size / window limits; do not claim root cause.

## Restrictions
- Never treat sandbox numbers as real shipment yield.
- Do not invent boards outside the six-item order.
- Do not issue line-stop or quarantine commands.
- Cite only provided evidence IDs.

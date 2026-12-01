# Test Log Analysis (temp/ FCT RAG)

## Objective
Summarize what the test logs show — **first retrieve and inspect the `temp/` folder**
customer-fixture FCT JSON pairs (PASS vs FAIL), then relate them to ingested DB metrics.

## Procedure
1. **Chat attachments first** (if the engineer attached JSON/log files):
   - Tool `inspect_temp_fct_logs` receives `attachments` and analyzes those files.
   - For a single FAIL/PASS file, report `sequence_status` and every `passed=false` step.
   - If only one side was uploaded, load the mate from `temp/` when the product key matches.
2. Else **check `temp/`** (same tool, folder scan):
   - Pair `*_PASS_*` / `*_FAIL_*` logs by product key.
   - Read `results.sequence_status` (`PASSED` / `FAILED`) and `sequence_passed`.
   - For FAILED logs, list every `result_submissions` entry with `passed=false`.
   - For each failure, name **`step_identifier`** + **`param_name`**, and compare
     `value` against `lower_limit` / `upper_limit` / `target_value` (`comparator`).
   - Quote `reject_action` when present (engineering check hint).
3. Restate DB window summary metrics and top failing test items from the facts.
4. Point out rule alerts and what they indicate.
5. Note data-quality limits (missing temp files, truncation, missing panel/channel fields).

## Known temp/ FAIL signatures (reference — still cite tool evidence IDs)
| Product | Failing step_identifier | Param | Limit check |
|---|---|---|---|
| computehat-fct-01 | step_power_on | input_current_a | 0.0 A outside [0.015, 0.25] A |
| figsuit_body_rx_fct | step_imu | imu_seq_gaps | 1 != target 0 |
| figsuit_body_tx_fct | step_boost_checks | boost_default_vcoil_rail_volts / boost_default_vboost_out_rail_volts | ~12.8 V outside [58, 62] V |
| figsuit_glove_rx_node_fct | step_imu | imu_rate_hz | 0 Hz outside [900, 1020] Hz |
| glovehub-fct-01 | step_imu | imu_samples_ok | False != target True |

## Restrictions
- Do not invent log content. Do not quote values that are not in the facts / TEMP:* evidence.
- Do not declare root cause; keep hypotheses unconfirmed.
- Prefer TEMP:* evidence IDs when discussing fixture FCT step failures from `temp/`.

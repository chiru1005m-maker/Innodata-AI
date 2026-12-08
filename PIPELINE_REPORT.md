# ClickMutator Pipeline Report

_Generated 2026-12-06T16:46:46+00:00_

- **Baseline:** `https://github.com/pallets/click` @ `08b803cf32ceb2ae6a772c62d5da42757a897d44`
- **Seed:** 1337 - **LLM provider:** rule - **Verification backend:** harbor (Harbor 0.25.x)

## Summary

| Metric | Value |
|---|---|
| Mutation candidates enumerated (parse/unparse-validated) | 193 |
| Mutation attempts (plans applied to a clean worktree) | 10 |
| Tasks synthesized & packaged | 10 |
| Dual-gate passed (nop = 0.0, oracle = 1.0) | 10 |
| Dual-gate failed / quarantined | 0 / 0 |
| **Dual-gate pass rate** | **100%** |

## Difficulty breakdown

| Difficulty | Synthesized | Passed | Pass rate |
|---|---|---|---|
| easy | 4 | 4 | 100% |
| medium | 4 | 4 | 100% |
| hard | 2 | 2 | 100% |

## Candidate pool by operator

| Operator | Candidates | In verified tasks |
|---|---|---|
| `boundary_inversion` | 58 | 3 |
| `default_short_circuit` | 46 | 2 |
| `exception_guard` | 17 | 0 |
| `flag_flip` | 27 | 4 |
| `state_omission` | 45 | 2 |
| `coupled` (2-file) | - | 2 |

## Per-task results

| Task | Difficulty | Operators | nop | oracle | Status | Gen s | nop s | oracle s |
|---|---|---|---|---|---|---|---|---|
| `click-range-upper-inclusive-021560aa` | easy | flag_flip | 0.0 | 1.0 | verified | 13.121 | 66.252 | 77.903 |
| `click-range-lower-inclusive-b13ad402` | easy | flag_flip | 0.0 | 1.0 | verified | 10.918 | 66.594 | 75.389 |
| `click-choice-case-d91560bc` | easy | flag_flip | 0.0 | 1.0 | verified | 10.18 | 95.127 | 71.157 |
| `click-extra-args-93e3136c` | easy | flag_flip | 0.0 | 1.0 | verified | 16.17 | 110.061 | 76.514 |
| `click-last-option-value-6f4d8ad8` | medium | boundary_inversion | 0.0 | 1.0 | verified | 16.93 | 75.408 | 73.341 |
| `click-tuple-conversion-f349a085` | medium | state_omission | 0.0 | 1.0 | verified | 9.939 | 74.91 | 74.501 |
| `click-lone-dash-argument-407aacf9` | medium | boundary_inversion | 0.0 | 1.0 | verified | 16.246 | 98.081 | 81.421 |
| `click-pass-decorator-e92132fb` | medium | default_short_circuit | 0.0 | 1.0 | verified | 22.407 | 122.409 | 74.848 |
| `click-coupled-ensure-object-e92132fb` | hard | coupled, default_short_circuit | 0.0 | 1.0 | verified | 97.893 | 64.669 | 71.05 |
| `click-coupled-tuple-option-6f4d8ad8` | hard | boundary_inversion, coupled, state_omission | 0.0 | 1.0 | verified | 424.997 | 96.776 | 75.673 |

## Timing

- Mean per-task total: 226.088 s - max: 597.446 s - pipeline wall clock: 2733.123 s

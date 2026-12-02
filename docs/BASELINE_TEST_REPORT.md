# Baseline Test Report

**Date:** 2026-11-28
**Purpose:** Record the actual, reproducible test baseline for ECC and BEAST before any integration work.
**Rule applied:** results below are copied from observed command output. Nothing is inferred, rounded up, or marked passing without an exit code and test count.

---

## 1. Environment

| Item | Value |
|---|---|
| OS | Windows 11 Home Single Language 10.0.26300 |
| Shell | PowerShell 5.1 (primary), Git Bash available |
| Python | 3.14.7 |
| pytest | 9.1.1 |
| httpx | 0.28.1 |
| pydantic | 2.13.5 |
| textual | 8.2.8 |
| Ollama | 0.33.2 |
| Node.js | v25.2.1 |
| npm | 11.6.0 |
| Git | 2.52.0.windows.1 |

**Ollama models present:** `qwen3:8b`, `qwen3:1.7b`, `nomic-embed-text:latest`, `deepseek-v4.1-flash:cloud`, `deepseek-v4-pro:cloud`, `kimi-k2.7-code:cloud`.

No real-model inference was performed as part of this baseline. Model presence is recorded only to show that later evaluation is feasible.

---

## 2. BEAST baseline

**Repository:** `C:\Users\Varun\Desktop\BEAST`
**Commit:** `f4bc059 BEAST AI Coding Agent - Initial Release`
**Branch:** `main`

### 2.1 Test suite

**Command**

```powershell
cd C:\Users\Varun\Desktop\BEAST
python -m pytest -q -rs
```

**Observed result**

```
........................................................................ [ 12%]
........................................................................ [ 25%]
........................................................................ [ 37%]
........................................................................ [ 50%]
........................................................................ [ 62%]
..................................................s..................... [ 75%]
.....s.................................................................. [ 87%]
........................................................................ [100%]
=========================== short test summary info ===========================
SKIPPED [1] tests\test_tools_filesystem.py:117: symlinks are unavailable on this platform
SKIPPED [1] tests\test_tools_filesystem.py:496: symlinks are unavailable on this platform
```

**Exit code:** `0`

**Counts:** 576 tests collected; **574 passed**, **2 skipped**, **0 failed**.

The two skips are environmental: Windows symlink creation is unavailable in the current environment. They are not BEAST failures.

### 2.2 Coverage

**Command**

```powershell
$env:COVERAGE_FILE="$env:TEMP\beast_baseline.coverage"
python -m pytest --cov=beast --cov-report=term
```

`COVERAGE_FILE` was redirected to the OS temp directory so the run did not write a coverage file into the BEAST repository.

**Observed result (tail)**

```
beast\workspace\manager.py                     38      4    89%
beast\workspace\scanning.py                   310     45    85%
beast\workspace\secrets.py                     73      4    95%
---------------------------------------------------------------
TOTAL                                        7323    680    91%
574 passed, 2 skipped in 281.23s (0:04:41)
```

**Exit code:** `0`

**Coverage:** **91%** total (7,323 statements, 680 missed).

**Caveat:** coverage is a statement-coverage measurement, not a behavioral quality proof. BEAST's own documentation states that its Phase 4 real-model demos were scripted and that a real `qwen3:8b` demo A failed; coverage does not contradict that.

### 2.3 BEAST baseline conclusion

BEAST's local test suite is **green** at this commit on this machine: 574 passed, 2 environment skips, 91% statement coverage. This is a reliable regression baseline for the adapter work.

It does **not** establish:

- reliability with a real local model,
- end-to-end task success on a nontrivial repository,
- multi-agent or multi-worktree behavior,
- durability across process restarts.

---

## 3. ECC baseline

**Repository:** `C:\Users\Varun\Desktop\everything-claude-code`
**Commit:** `fce4513`
**Branch:** `main`
**`node_modules`:** absent

### 3.1 Static validators

| Command | Exit | Observed output |
|---|---|---|
| `node scripts/ci/validate-agents.js` | 0 | `Validated 25 agent files` |
| `node scripts/ci/validate-commands.js` | 0 | `Validated 57 command files (4 warnings)`; warnings: `learn.md - references skill directory skills/learned/ (not found locally)` |
| `node scripts/ci/validate-rules.js` | 0 | `Validated 50 rule files` |
| `node scripts/ci/validate-skills.js` | 0 | `Validated 108 skill directories` |
| `node scripts/ci/validate-hooks.js` | 1 | `Error: Cannot find module 'ajv'` |

The hooks validator failure is **dependency-blocked**, not a schema failure: `ajv` is not installed because there is no `node_modules` in the repository. Per Phase 0 constraints, dependencies were not installed.

### 3.2 Targeted executable tests

| Command | Exit | Observed output |
|---|---|---|
| `node tests/hooks/hook-flags.test.js` | 0 | `Results: Passed: 55, Failed: 0` |
| `node tests/hooks/check-hook-enabled.test.js` | 0 | `Results: Passed: 9, Failed: 0` |
| `node tests/hooks/hooks.test.js` | — | Did not complete within approximately 3 minutes; the batch was stopped. **No pass/fail claimed.** |

`tests/hooks/hooks.test.js` spawns Node and shell scripts and is the likely stall point on this Windows setup. The stall is an environment/integration issue to investigate before relying on ECC's hook tests, not evidence that the hooks are broken.

### 3.3 Full ECC suite

**Command**

```powershell
cd C:\Users\Varun\Desktop\everything-claude-code
node tests/run-all.js
```

**Observed result:** no stdout was produced within the 5-minute background execution window; the run was stopped at the harness limit.

**Status: NOT COMPLETED. No pass/fail result exists.**

Reasons visible from source inspection:

- `tests/run-all.js` glob-discovers every `tests/**/*.test.js` file.
- Several suites require `sql.js` (`tests/lib/state-store.test.js` and dependants) and cannot run without `node_modules`.
- Some hook and integration tests spawn shell/Node children and stall in this Windows environment.
- Installing dev dependencies was explicitly out of scope for Phase 0.

This must not be reported as "ECC tests pass" or "ECC tests fail". The correct baseline statement is: **static validators pass; two targeted hook tests pass; the full suite was not completed in this environment.**

### 3.4 ECC baseline conclusion

ECC's **data assets are structurally valid** at this commit: 25 agents, 57 commands, 50 rules, and 108 skills all pass their repository validators. The hook validator is blocked by a missing Node dependency, and the full test suite requires dependency installation plus Windows-specific test triage.

For the factory, ECC's test status is secondary: the factory reuses ECC Markdown as data and does not execute ECC's Node runtime. The validators are enough to trust the asset shapes for Phase 1 planning; a full ECC test run can be revisited if ECC code is ever executed directly.

---

## 4. Repository state after testing

| Repository | Change caused by Phase 0 testing |
|---|---|
| BEAST | None to tracked files. Coverage data was written to `%TEMP%`. pytest may have updated ignored cache directories. The pre-existing untracked files remain: `Recording 2026-11-20 084817.mp4`, `example2/`, `scripts/_check_example2.py`. |
| ECC | None. No dependencies installed. The pre-existing untracked `ECC_RESEARCH_REPORT.zip` and `ECC_RESEARCH_REPORT/` remain. |
| Factory workspace | Only the four Phase 0 Markdown documents were created. |

No test file was modified.

---

## 5. Reproduction commands

```powershell
# BEAST tests
cd C:\Users\Varun\Desktop\BEAST
python -m pytest -q -rs

# BEAST coverage without writing into the repo
$env:COVERAGE_FILE="$env:TEMP\beast_baseline.coverage"
python -m pytest --cov=beast --cov-report=term

# ECC static validators
cd C:\Users\Varun\Desktop\everything-claude-code
node scripts/ci/validate-agents.js
node scripts/ci/validate-commands.js
node scripts/ci/validate-rules.js
node scripts/ci/validate-skills.js
node scripts/ci/validate-hooks.js   # blocked until `ajv` is installed

# ECC targeted tests observed above
node tests/hooks/hook-flags.test.js
node tests/hooks/check-hook-enabled.test.js

# ECC full suite (not completed in Phase 0)
node tests/run-all.js
```

---

## 6. What this baseline does and does not prove

**Proven**

- BEAST's tracked code passes its own 576-test suite on this machine (574 passed, 2 environment skips).
- BEAST's statement coverage is 91% at this commit.
- ECC's agent, command, rule, and skill assets pass their repository validators.
- ECC's hook schema validator cannot run without `ajv`.
- ECC's full suite is not currently runnable without dependency installation and Windows test triage.

**Not proven**

- Real-model task success for BEAST or any ECC role.
- End-to-end factory behavior (not implemented).
- Multi-agent concurrency, worktree merging, or crash recovery.
- ECC hook correctness on Windows.
- Security of unattended command execution.

These are Phase 1+ evaluation targets, not Phase 0 claims.

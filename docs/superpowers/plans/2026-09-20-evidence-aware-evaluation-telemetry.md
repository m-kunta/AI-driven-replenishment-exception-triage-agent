# Evidence-aware evaluation telemetry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ensure replenishment evaluation counts evidence by citation group and records genuine agent-produced alternatives.

**Architecture:** Extend the agent's structured LLM result with alternatives and persist it unchanged in the existing Glassbox decision event. In the agent-owned adapter, merge store rows by caller-defined evidence ID before returning Glassbox's generic `EvidenceRecord` objects.

**Tech Stack:** Python 3.11, Pydantic, pytest, YAML, Glassbox SDK.

## Global Constraints

- Glassbox remains agent-neutral and receives no replenishment-specific interpretation.
- The production agent remains usable when Glassbox is not installed.
- Deterministic evaluation uses the real agent with a scripted provider; no network call is added.
- An evidence record represents one citation key and all of its fields.

---

### Task 1: Make alternatives a structured agent output

**Files:** `src/models.py`, `prompts/output_contract.md`, `src/agent/triage_agent.py`, and `tests/test_glassbox_instrumentation.py`.

**Produces:** `TriageResult.alternatives_considered: list[dict[str, str]]`; the Glassbox decision receives that sequence unchanged.

- [ ] Write a failing instrumentation test using a scripted provider result with `alternatives_considered=[{"action": "escalate now", "reason": "two days of supply is still adequate"}]`, then assert the persisted decision contains exactly that alternative.
- [ ] Run `pytest tests/test_glassbox_instrumentation.py -q`; expect failure because the result contract has no alternative field.
- [ ] Add the required nonempty Pydantic field. Require `action` and a case-specific factual `reason` in `output_contract.md`. Replace `_rejected_alternative(...)` at the telemetry call with `triage_result.alternatives_considered`.
- [ ] Run `pytest tests/test_glassbox_instrumentation.py tests/agent/test_batch_processor.py -q`; expect pass.
- [ ] Commit with `feat: record agent-considered alternatives`.

### Task 2: Preserve grouped evidence in the evaluation adapter

**Files:** `integrations/replenishment_triage.py`, `tests/test_replenishment_evaluation.py`, and the four do-nothing YAML cases.

**Consumes:** persisted evidence rows containing `evidence_id`, `field_name`, and `field_value`.

**Produces:** exactly one `EvidenceRecord` per distinct `evidence_id`.

- [ ] Write failing tests that expect the three IDs `inventory_position`, `demand_supply`, and `business_impact`, and verify the `inventory_position` group contains both `exception_type` and `units_on_hand`. Assert the do-nothing alternative equals its fixture’s case-specific alternative.
- [ ] Run `pytest tests/test_replenishment_evaluation.py -q`; expect failure because the adapter creates a record per stored field.
- [ ] Build an insertion-ordered mapping keyed by `evidence_id`, merge every stored row’s field, and construct one `EvidenceRecord` per mapping entry. Feed `provider_response.alternatives_considered` through the scripted provider. Give each do-nothing fixture a distinct rejected escalation alternative grounded in its inventory, supply, impact, or data-quality facts.
- [ ] Run `pytest tests/test_replenishment_evaluation.py -q && glassbox eval goldens/replenishment_triage/manifest.yaml`; expect both to pass.
- [ ] Commit with `fix: preserve grouped evaluation evidence`.

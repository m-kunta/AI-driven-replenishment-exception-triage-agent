# Evidence-aware evaluation telemetry

## Purpose

Correct two findings from the P1 evaluation audit without adding Glassbox-specific
domain logic: evidence must be evaluated as citation-key groups, and a recorded
alternative must be a real triage judgment rather than a priority-tier template.

## Design

`TriageResult` gains a required `alternatives_considered` sequence. The output
contract instructs the provider to return at least one rejected operational
alternative, naming the action and its case-specific reason. The triage agent
records that sequence unchanged in its Glassbox decision event. The deterministic
scripted provider receives the same field from each golden-case fixture.

The agent-owned evaluation adapter groups persisted evidence rows by their
caller-defined `evidence_id`, merging fields into one `EvidenceRecord` per
citation key. This matches the Glassbox evaluation contract and the storage
model, where a citation key can own several field rows.

## Boundaries

Glassbox remains agent-neutral: it neither interprets replenishment values nor
manufactures alternatives. The replenishment agent owns its prompt, result model,
fixtures, and adapter mapping. Existing recommendation, evidence IDs, and
rationale-citation keys remain unchanged.

## Verification

- An adapter test proves the three records are `inventory_position`,
  `demand_supply`, and `business_impact`, with merged fields.
- Each do-nothing fixture supplies a distinct, case-specific rejected
  alternative, and the resulting telemetry preserves it.
- The forty-case deterministic suite remains green.

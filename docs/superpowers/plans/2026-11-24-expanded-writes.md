# Expanded approved writes implementation plan

> **For agentic workers:** Use superpowers:executing-plans. The user approved the design and implementation in this chat; proceed natively through all tasks and request one independent whole-branch review.

**Goal:** Implement every operation family in the approved expanded-write design, without durable history/recovery or any live Ads edits.

**Architecture:** A `change_plans` package owns strict operation models, cached live resource reads, deterministic protobuf planning, aliases, and result verification. Domain modules build only allowed resource operations. The `plans` MCP namespace reuses the current management OAuth/scope, permits and client-account locks. Existing tools retain their contracts and share the same lock/permit primitives.

**Tech Stack:** Python, FastMCP 3.2, Google Ads protobufs/API v25, Redis, existing Cloud Run overlay.

**Spec:** `docs/superpowers/specs/2026-11-24-bulk-ad-management-design.md` (approved by the user November 24).

## Global constraints

- Same plugin, URL, service, OAuth, audience and active-client MCC scope.
- One customer and at most 100 generated mutations per plan, synchronous atomic validation/mutation, no automatic mutation retries.
- Explicit approval, signed ten-minute preview, exact before-state, positive single-use Redis permit, per-customer lock, per-resource readback.
- New campaigns/ad groups/ads/asset groups are PAUSED. Activation cannot be combined with creation.
- No durable history/recovery, arbitrary payloads/masks, binary upload, account/feed provisioning, or live sample mutations.
- All supported operations work through remote MCP without a host-specific UI; worker/fallback remain read only.

## Review focus

- Shared ads, assets, budgets, portfolios and lists must disclose and snapshot every affected association.
- Temporary IDs and aliases must not escape their account/plan or permit activation at creation.
- Google-accepted but ignored bids must be rejected as ineffective before approval.
- Missing/expired/replayed/cross-user/cross-kind approvals must fail closed; lost create responses must never cause retries.
- PMax brand/media/retail inventory dependencies must be complete and inventory must never widen implicitly.

### Task 1: Bulk approval engine and core operations

Files: create `ads_mcp/change_plans/{__init__,models,core,engine}.py`, `ads_mcp/tools/plans.py`, `tests/tools/plans_test.py`; modify YAML and mounting tests when the engine is ready.

Interfaces: `preview_changes(customer_id: str, changes: list[Change]) -> dict`; `apply_approved_changes(preview_token: str, approved: StrictBool=False) -> dict`. Domain handlers implement `build(builder: Builder, change: Change) -> None`. Builder supplies `read`, `resolve`, `emit`, `affected`, `reserve`, and a deterministic public view.

- [x] Write failing behavior tests for atomic preview/apply, aliases, stale scope/state, approval/coercion/replay/expiry, no-op consumption, 100-operation cap and lost responses; observe missing feature failure.
- [x] Implement strict models, cached reader, deterministic builder, campaign status/budget and keyword operations, engine and MCP boundary.
- [x] Run `python -m unittest tests.tools.plans_test -q`; expect all core cases green.
- [x] Commit core implementation/tests and record progress.

### Task 2: Ad groups, bids, ads and assets

Files: create `ads_mcp/change_plans/{bidding,creative}.py`; expand models/tests.

Interfaces: domain `build(builder,change)` functions consume Task 1's exact builder API. Every emitted operation has an expected readback and an itemized diff.

- [x] Add failing tests for each ad-group/bid/portfolio/RSA/asset/PMax association operation plus ownership/type/ignored-bid/shared-impact rejection.
- [x] Implement eligible manual CPC, target CPA/ROAS and explicit standard strategy changes; client-owned portfolio targets; paused Search groups/RSA, RSA edits/status; text/sitelink/callout assets and links; PMax asset-group lifecycle and complete link sets.
- [x] Run `python -m unittest tests.tools.plans_test -q`; expect core and domain cases green.
- [x] Commit domain changes and record progress.

### Task 3: Targeting, settings and shared negatives

Files: create `ads_mcp/change_plans/{targeting,shared_lists}.py`; expand models/tests.

- [x] Add failing tests for typed locations/languages, complete schedule replacement, device eligibility, network/date settings and shared-list operations, including unsupported PMax links and final-restriction removal.
- [x] Implement these handlers using the shared reader/emit/readback API and full affected-membership snapshots.
- [x] Run `python -m unittest tests.tools.plans_test -q`; expect all cases green.
- [x] Commit and record progress.

### Task 4: Search and Performance Max/Vehicle Ads creation

Files: create `ads_mcp/change_plans/campaigns.py`; expand models/tests.

- [x] Add failing tests for paused Search creation with budget/targeting/dependencies, PMax media/brand prerequisites, retail/vehicle listing trees, explicit inventory, and prohibition on create+activate.
- [x] Implement new nonshared daily budgets, supported bidding, explicit targeting/declaration/dates, temporary dependencies, complete PMax setup and existing-media/Merchant prerequisites.
- [x] Run `python -m unittest tests.tools.plans_test -q`; expect all creation cases green with real protobufs.
- [x] Commit and record progress.

### Task 5: Legacy compatibility, integration and release preparation

Files: update legacy negative guards, YAML, image overlay, deployment helper, README, mounting/schema/protocol snapshots and tests.

- [x] Add a failing regression for direct negatives using the common lock/permit, new namespace worker isolation and MCP strict schemas.
- [x] Preserve existing tool contracts and integrate common guards; mount/gate plans only on the interactive server; overlay all new modules in both runtime locations.
- [x] Run full unit suite, protocol smoke tests, Black and diff checks. Obtain independent review; fix important findings with RED/GREEN regressions.
- [ ] Update PR #15, stage the reviewed existing service at zero traffic, verify runtime/auth/Redis/configuration and validate-only behavior. Stop only for concrete merge/release approval; make no live Ads edits.

## Execution decisions

- The design and in-chat implementation were explicitly approved. This plan translates that approved scope; no second scope or execution-method question is needed.
- Use the existing clean feature checkout for PR #15. It is task-owned under `work/`, already isolated from the user's other projects; do not create another checkout or change main.

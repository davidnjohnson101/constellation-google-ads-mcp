# Remove Recommendation Center Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for the source change and a fresh whole-branch review before release.

**Goal:** Retire the private Recommendation Center and its automation while preserving the existing Google Ads MCP URL, OAuth connection, reporting, and explicitly approved writes.

**Architecture:** Remove the portal tool namespace and the dedicated offline worker, including their credentials path and deployment files. Release the cleaned package on the existing interactive Cloud Run service, stop and retire the isolated automation resources, and unpublish the private Site without erasing its database.

**Tech Stack:** Python, FastMCP, Google Cloud Run/Cloud Scheduler, Sites.

**Spec:** The user's instruction in this chat: remove the Recommendation Center altogether because it will not help the team.

## Global Constraints

- Retain the current Google Ads MCP service, plugin identity, canonical URL, Google OAuth, and approval requirements.
- Never mutate any Google Ads account as part of this removal.
- Remove portal-only tools, worker entry point/dependency, offline service authentication and credential overrides, worker deployment files, and active setup documentation.
- Keep historical Git records and the unpublished Site's stored data recoverable; do not delete the Site database or unrelated cloud resources.
- Verify the overlay image removes retired modules inherited from its base image.

## Review Focus

- Stale configuration must not re-enable portal tools.
- Inherited container files must not restore removed modules or worker commands.
- Legacy offline credentials must not override a signed-in user's Google token.
- Existing preview/apply tools must retain their approval defaults and annotations.
- Cloud cleanup must target only the discovered Center scheduler, worker, and isolated automation service.

### Task 1: Remove the portal and worker from the server

**Files:** Remove `ads_mcp/tools/recommendations.py`, `ads_mcp/recommendation_worker.py`, `ads_mcp/worker_tools_config.yaml`, `Dockerfile.worker`, `cloudbuild.worker.yaml`, `scripts/deploy_bmw_automation.sh`, and their dedicated tests. Update `ads_mcp/config.py`, `ads_mcp/coordinator.py`, `ads_mcp/utils.py`, `ads_mcp/server.py`, `ads_mcp/tools_config.yaml`, `pyproject.toml`, relevant catalog/auth/credential tests, the smoke catalog, `Dockerfile.negatives`, deployment configuration cleanup, and README.

**Interfaces:** Keep all 13 interactive reporting and preview/apply tools; remove every `recommendations_*` tool. Reject the retired `service_jwt` authentication mode. Prefer the request's Google OAuth token even if retired worker credential variables exist.

- [ ] Add and run failing catalog, legacy-config, retired-auth, and request-credential regression tests.
- [ ] Remove the retired implementation and update the production overlay and deployment environment cleanup.
- [ ] Regenerate the tool catalog and run the full unit and protocol smoke suites.
- [ ] Commit and obtain one independent whole-branch review; resolve material findings with tests.

### Task 2: Release and retire the supporting resources

**Interfaces:** Pause `bmw-ads-recommendation-daily`; retire `bmw-ads-recommendation-worker` and `google-ads-mcp-automation` in project `durable-stack-502219-q0`, region `us-central1`. Remove Center-specific environment and secret references from `google-ads-mcp`. Unpublish Site `appgprj_6a74823ab03c8191bf3c1e99437bfa75`.

- [ ] Verify and pause the discovered scheduler before source release.
- [ ] Stage the reviewed image at zero traffic; verify readiness, catalog, OAuth metadata, approval defaults, and preserved runtime settings.
- [ ] Merge the cleanup PR and promote that reviewed image on the same MCP service.
- [ ] Retire the dedicated scheduler/worker/service and unpublish the Site through supported controls.
- [ ] Refresh the existing plugin catalog where available and verify the final deployed state; report any remaining manual step precisely.

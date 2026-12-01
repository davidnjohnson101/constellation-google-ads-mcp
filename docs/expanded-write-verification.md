# Expanded write implementation verification

The approved design is implemented on the existing MCP service. Release promotion still requires approval; implementation and tests do not authorize any live Ads edits.

## Verification

- Full repository suite: 207 tests passed.
- MCP protocol smoke tests: 2 passed, including the updated tool/schema snapshot.
- Bulk behavior coverage: 58 tests using real Google Ads v25 protobufs with fake Ads and approval boundaries.
- Black: all 23 changed/new Python files clean; diff whitespace check clean.
- Live read-only checks: all selected field sets for 21 resource kinds queried successfully in BMW of Morristown. These checked GAQL compatibility, not mutation acceptance.
- Worker and fallback remain read only. Apply tools require a strict boolean approval defaulting to false. Negative additions now share the management permit and account lock.

## Independent review and corrections

One independent whole-branch review of 586faa8..5e35c6e identified two critical and seven important findings. The author reproduced the findings in failing tests, corrected them in one pass, and reran the full suite. No critical or important finding remains open in that report; the fixes were verified by regressions, not a second review.

| Finding | Correction and regression |
| --- | --- |
| Inventory source and hidden partitions | Replace SHOPPING nodes only, preserve WEBPAGE nodes, and snapshot category/channel/product-type/filter-bundle dimensions. `test_review_inventory_preserves_webpage_source_and_shows_old_dimensions` |
| Shared-list attachment membership | Display affected list terms and sign all membership for attach/detach. Membership changes invalidate the preview. `test_review_shared_attachment_rejects_list_changes_since_preview` |
| Ignored overrides / clear semantics | Require an effective campaign or portfolio target; clear with an absent optional field and explicit mask; verify effective value/source. `test_review_override_requires_campaign_target_and_clear_is_mask_only` |
| Ignored device adjustment | Target Impression Share accepts only exclusion. `test_review_impression_share_device_only_allows_exclusion` |
| Retail creative/brand transitions | Carry explicit CUSTOM/FEED_ONLY mode into final checks and validate campaign brand changes. `test_review_custom_empty_pack_is_rejected_with_a_valid_retail_tree`, `test_review_campaign_brand_unlink_requires_complete_final_brand_pack` |
| Contradictory logical intents | Reserve association identities even for no-ops and one identity for campaign bidding strategies. `test_review_multiple_strategy_branches_are_one_logical_conflict`, `test_review_asset_association_conflict_reserves_noop_intents` |
| Hidden unrestricted targeting | Show projected all-location/all-language eligibility, remaining exclusions and removed target name. `test_review_final_target_removal_previews_explicit_unrestricted_reach` |
| RSA Google-controlled state | Compare text/pinning while excluding policy/performance annotations. `test_review_rsa_policy_and_performance_are_not_approved_configuration` |
| Read-only SharedSet status | Omit status from create wire data and verify the server-assigned enabled state. `test_review_new_shared_list_does_not_send_output_only_status` |

Google contracts checked: [target overrides](https://developers.google.com/google-ads/api/docs/campaigns/bidding/override-strategies), [device adjustment eligibility](https://support.google.com/google-ads/answer/2732132), [listing filters](https://developers.google.com/google-ads/api/fields/v25/asset_group_listing_group_filter), [retail transitions](https://developers.google.com/google-ads/api/performance-max/structure-requests), [SharedSet](https://developers.google.com/google-ads/api/reference/rpc/v25/SharedSet).

## Rulings made

- Durable history/rollback remain excluded as requested. Permits, locks, logs and immediate readback remain necessary; callers retain results and investigate uncertainty manually.
- Claude end-to-end OAuth remains a separate connection test. Standard remote MCP/OAuth is preserved, but metadata and protocol compatibility do not establish a successful Claude connection; client-specific issues may require follow-up.

- Feed scope can explicitly select one label or all feeds. Google's API treats an omitted label as all Merchant Center feeds; requiring all_feeds=true preserves an explicit choice. The selected universe can include several feeds and is shown alongside the inventory filters for approval.

## Deferred minors

- ROAS previews show the ratio, but omit the additional percentage display.
- Existing direct keywords are skipped without an itemized unchanged entry.

## Release limits

No live Google Ads mutation was performed. New entities that can serve ads start paused. Every future live change needs approval of its exact preview. The atomic API has no conditional read/write transaction with external editors, so races can still cause an uncertain readback. Lost creates are never automatically retried. Zero-traffic staging and release evidence are recorded separately when completed; a live validate-only acceptance check remains distinct from the read-only GAQL checks.

## Live acceptance correction

The first staged run validated the combined campaign pause/daily-budget and shared-list creation previews. Google rejected location/language creates because their explicit temporary criterion IDs disagreed with Google's fixed constant IDs. Targeting creates now omit resource_name and retain the parent and targeting data. A contract regression reproduced the failure; the corrected targeted Search campaign/ad-group creation preview validated against Google.

The existing Vehicle Ads campaign uses an empty feed label, which Google documents as all available Merchant Center feeds. Creation now requires an explicit feed_label or all_feeds=true, rejects missing/conflicting scope, and displays the choice. This represents the existing configuration without inferring broader scope. See [Google's optional feed_label contract](https://developers.google.com/google-ads/api/performance-max/retail). The full 207-test suite and both protocol smoke tests pass. Final Vehicle Ads validation is being repeated on the updated zero-traffic candidate. No apply call is permitted.

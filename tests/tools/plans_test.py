"""Approved bulk behavior using real protobufs and a fake Google Ads boundary."""

import asyncio
import copy
import importlib
import os
import re
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool
from google.ads.googleads.client import GoogleAdsClient
from google.auth.credentials import AnonymousCredentials

from tests.tools.negatives_test import ENV

C = "1234567890"
CAM = f"customers/{C}/campaigns/10"
GROUP = f"customers/{C}/adGroups/20"
BUDGET = f"customers/{C}/campaignBudgets/30"


def attr(obj, path):
    for part in path.split("."):
        obj = getattr(obj, "type_" if part == "type" else part)
    return obj


class PlanAds:
    def __init__(self):
        self.real = GoogleAdsClient(
            credentials=AnonymousCredentials(),
            developer_token="test",
            use_proto_plus=True,
            version="v25",
        )
        self.data = {}
        self.calls = []
        self.fail_validation = False
        self.fail_apply = False
        self.commit_then_timeout = False
        self.hide_readback = False
        self.next_id = 1000
        self.put(
            "customer",
            id=int(C),
            descriptive_name="Example Dealer",
            currency_code="USD",
            time_zone="America/New_York",
            status="ENABLED",
            manager=False,
        )
        self.put(
            "campaign_budget",
            resource_name=BUDGET,
            id=30,
            name="Daily",
            amount_micros=100000000,
            period="DAILY",
            status="ENABLED",
            explicitly_shared=False,
        )
        self.put(
            "campaign",
            resource_name=CAM,
            id=10,
            name="Search",
            status="ENABLED",
            advertising_channel_type="SEARCH",
            campaign_budget=BUDGET,
            bidding_strategy_type="MANUAL_CPC",
            contains_eu_political_advertising="DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",
        )
        self.put(
            "ad_group",
            resource_name=GROUP,
            id=20,
            campaign=CAM,
            name="New Cars",
            status="ENABLED",
            type_="SEARCH_STANDARD",
            cpc_bid_micros=1000000,
        )

    def get_type(self, name):
        return self.real.get_type(name)

    def get_service(self, name):
        return self

    def put(self, kind, **fields):
        row = self.get_type("GoogleAdsRow")
        item = getattr(row, kind)
        for key, value in fields.items():
            setattr(item, key, value)
        key = (
            item.resource_name
            if hasattr(item, "resource_name") and item.resource_name
            else str(getattr(item, "id", len(self.data)))
        )
        self.data.setdefault(kind, {})[key] = item
        return item

    def row(self, kind, item):
        row = self.get_type("GoogleAdsRow")
        setattr(row, kind, item)
        camp = getattr(item, "campaign", "")
        group = getattr(item, "ad_group", "")
        if group and group in self.data.get("ad_group", {}):
            row.ad_group = self.data["ad_group"][group]
            camp = row.ad_group.campaign
        if camp and camp in self.data.get("campaign", {}):
            row.campaign = self.data["campaign"][camp]
        if kind == "ad_group_ad":
            row.ad = item.ad
        return row

    def search_stream(self, customer_id, query, **kwargs):
        if "FROM customer_client " in query:
            row = self.get_type("GoogleAdsRow")
            row.customer_client.id = int(C)
            row.customer_client.level = 1
            row.customer_client.status = "ENABLED"
            row.customer_client.manager = False
            return [SimpleNamespace(results=[row])]
        assert customer_id == C
        kind = re.search(r"FROM ([a-z_]+)", query)[1]
        if self.hide_readback and any(not r.validate_only for r in self.calls):
            return [SimpleNamespace(results=[])]
        rows = [
            self.row(kind, item) for item in self.data.get(kind, {}).values()
        ]
        for path, operator, quoted, bare in re.findall(
            r"([a-z_]+\.[a-z_.]+)\s*(!=|=)\s*(?:'([^']*)'|([A-Z_0-9]+))", query
        ):
            wanted = quoted or bare

            def matches(row):
                try:
                    value = attr(row, path)
                    value = value.name if hasattr(value, "name") else str(value)
                    equal = value == wanted
                    return equal if operator == "=" else not equal
                except AttributeError:
                    return False

            rows = [r for r in rows if matches(r)]
        return [SimpleNamespace(results=rows)]

    def mutate(self, request, retry, timeout):
        assert retry is None and request.partial_failure is False
        self.calls.append(copy.deepcopy(request))
        if request.validate_only:
            if self.fail_validation:
                raise ValueError("Invalid request")
            for mutation in request.mutate_operations:
                if (
                    mutation._pb.WhichOneof("operation")
                    != "campaign_criterion_operation"
                ):
                    continue
                criterion = mutation.campaign_criterion_operation.create
                constant = (
                    criterion.location.geo_target_constant
                    or criterion.language.language_constant
                )
                if (
                    constant
                    and criterion.resource_name
                    and criterion.resource_name.rsplit("~", 1)[-1]
                    != constant.rsplit("/", 1)[-1]
                ):
                    raise ValueError(
                        "INCONSISTENT_FIELD_VALUES: fixed targeting criterion ID differs from its constant"
                    )
            return SimpleNamespace(mutate_operation_responses=[])
        if self.fail_apply:
            raise TimeoutError()
        outputs = []
        mapping = {}
        ids = {}
        paths = {
            "campaign": "campaigns",
            "campaign_budget": "campaignBudgets",
            "ad_group": "adGroups",
            "ad": "ads",
            "asset": "assets",
            "asset_group": "assetGroups",
            "shared_set": "sharedSets",
            "bidding_strategy": "biddingStrategies",
            "campaign_criterion": "campaignCriteria",
            "ad_group_criterion": "adGroupCriteria",
            "campaign_asset": "campaignAssets",
            "ad_group_asset": "adGroupAssets",
            "asset_group_asset": "assetGroupAssets",
            "ad_group_ad": "adGroupAds",
            "shared_criterion": "sharedCriteria",
            "campaign_shared_set": "campaignSharedSets",
            "asset_group_listing_group_filter": "assetGroupListingGroupFilters",
        }

        def real_names(value):
            if isinstance(value, dict):
                return {k: real_names(v) for k, v in value.items()}
            if isinstance(value, list):
                return [real_names(v) for v in value]
            if isinstance(value, str):

                def replace(match):
                    key = match[0]
                    if key not in ids:
                        self.next_id += 1
                        ids[key] = str(self.next_id)
                    return ids[key]

                return (
                    re.sub(r"-[0-9]+", replace, value)
                    if value.startswith("customers/")
                    else value
                )
            return value

        for mutation in request.mutate_operations:
            field = mutation._pb.WhichOneof("operation")
            kind = field.removesuffix("_operation")
            op = getattr(mutation, field)
            verb = op._pb.WhichOneof("operation")
            if verb == "update":
                name = op.update.resource_name
                item = self.data[kind][name]
                for path in op.update_mask.paths:
                    bits = path.split(".")
                    parent = (
                        attr(item, ".".join(bits[:-1]))
                        if len(bits) > 1
                        else item
                    )
                    value = attr(op.update, path)
                    wire_parent = (
                        attr(op.update, ".".join(bits[:-1]))
                        if len(bits) > 1
                        else op.update
                    )
                    try:
                        present = wire_parent._pb.HasField(bits[-1])
                    except ValueError:
                        present = True
                    if present:
                        setattr(parent, bits[-1], value)
                    else:
                        parent._pb.ClearField(bits[-1])
                if kind == "ad_group":
                    campaign = self.data["campaign"][item.campaign]
                    for target, source in (
                        ("target_cpa_micros", "effective_target_cpa_source"),
                        ("target_roas", "effective_target_roas_source"),
                    ):
                        if target in op.update_mask.paths:
                            direct = item._pb.HasField(target)
                            inherited = (
                                getattr(
                                    campaign.maximize_conversions,
                                    "target_cpa_micros",
                                )
                                if target == "target_cpa_micros"
                                else campaign.maximize_conversion_value.target_roas
                            )
                            setattr(
                                item,
                                "effective_" + target,
                                getattr(item, target) if direct else inherited,
                            )
                            setattr(
                                item,
                                source,
                                (
                                    "AD_GROUP"
                                    if direct
                                    else "CAMPAIGN_BIDDING_STRATEGY"
                                ),
                            )
                if kind == "campaign":
                    strategy = op.update._pb.WhichOneof(
                        "campaign_bidding_strategy"
                    )
                    if strategy and strategy != "bidding_strategy":
                        item.bidding_strategy_type = strategy.upper()
            elif verb == "remove":
                name = op.remove
                self.data.get(kind, {}).pop(name, None)
            else:
                data = real_names(
                    type(op.create).to_dict(
                        op.create,
                        preserving_proto_field_name=True,
                        use_integers_for_enums=False,
                    )
                )
                name = data.get("resource_name")
                if not name:
                    self.next_id += 1
                    if kind == "ad_group_ad":
                        ad_id = str(self.next_id)
                        ad_data = data["ad"]
                        ad_data.update(
                            resource_name=f"customers/{C}/ads/{ad_id}",
                            id=int(ad_id),
                            type_="RESPONSIVE_SEARCH_AD",
                        )
                        ad = self.put("ad", **ad_data)
                        data["ad"] = ad
                        name = f"customers/{C}/adGroupAds/{data['ad_group'].rsplit('/',1)[1]}~{ad_id}"
                    elif kind.endswith("_asset"):
                        owner = (
                            data.get("campaign")
                            or data.get("ad_group")
                            or data.get("asset_group")
                            or f"customers/{C}"
                        )
                        name = f"customers/{C}/{paths[kind]}/{owner.rsplit('/',1)[1]}~{data['asset'].rsplit('/',1)[1]}~{data['field_type']}"
                    elif kind == "campaign_shared_set":
                        name = f"customers/{C}/campaignSharedSets/{data['campaign'].rsplit('/',1)[1]}~{data['shared_set'].rsplit('/',1)[1]}"
                    elif kind in {"campaign_criterion", "ad_group_criterion"}:
                        owner = data.get("campaign") or data["ad_group"]
                        constant = data.get("location", {}).get(
                            "geo_target_constant"
                        ) or data.get("language", {}).get("language_constant")
                        criterion_id = (
                            constant.rsplit("/", 1)[1]
                            if constant
                            else str(self.next_id)
                        )
                        name = f"customers/{C}/{paths[kind]}/{owner.rsplit('/',1)[1]}~{criterion_id}"
                    else:
                        name = f"customers/{C}/{paths[kind]}/{self.next_id}"
                data["resource_name"] = name
                proto = self.get_type("GoogleAdsRow")
                item = getattr(proto, kind)
                fields = item._meta.fields
                if "id" in fields:
                    data["id"] = int(name.rsplit("/", 1)[1].rsplit("~", 1)[-1])
                if "criterion_id" in fields:
                    data["criterion_id"] = int(name.rsplit("~", 1)[1])
                if "keyword" in data and "type_" in fields:
                    data["type_"] = "KEYWORD"
                if kind in {"campaign_criterion", "ad_group_criterion"}:
                    for content in (
                        "location",
                        "language",
                        "ad_schedule",
                        "device",
                    ):
                        if content in data:
                            data["type_"] = content.upper()
                if kind == "asset":
                    data["source"] = "ADVERTISER"
                    for content, asset_type in (
                        ("text_asset", "TEXT"),
                        ("sitelink_asset", "SITELINK"),
                        ("callout_asset", "CALLOUT"),
                    ):
                        if content in data:
                            data["type_"] = asset_type
                if kind == "campaign":
                    strategy = op.create._pb.WhichOneof(
                        "campaign_bidding_strategy"
                    )
                    if strategy and strategy != "bidding_strategy":
                        data["bidding_strategy_type"] = strategy.upper()
                if kind == "shared_set":
                    data["status"] = "ENABLED"
                if "status" in fields and not data.get("status"):
                    data["status"] = "ENABLED"
                self.put(kind, **data)
            outputs.append(
                SimpleNamespace(
                    **{kind + "_result": SimpleNamespace(resource_name=name)}
                )
            )
        if self.commit_then_timeout:
            raise TimeoutError()
        return SimpleNamespace(mutate_operation_responses=outputs)


class PlansTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            ENV
            | {
                "GOOGLE_ADS_MCP_ENABLE_MANAGEMENT_WRITES": "true",
                "GOOGLE_ADS_MCP_ENABLE_BULK_WRITES": "true",
                "GOOGLE_ADS_MCP_STORAGE_REDIS_URL": "redis://test",
            },
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)
        self.p = importlib.import_module("ads_mcp.tools.plans")
        self.ads = PlanAds()
        self.permits = set()

        @contextmanager
        def guard(customer):
            yield SimpleNamespace(owned=lambda: True)

        def claim(key, expiry):
            if key not in self.permits:
                raise ToolError("Missing or consumed permit")
            self.permits.remove(key)

        targets = [
            (
                "ads_mcp.tools.negatives.get_access_token",
                {"return_value": SimpleNamespace(token="actor")},
            ),
            (
                "ads_mcp.tools.plans.utils.get_googleads_client",
                {"side_effect": lambda: self.ads},
            ),
            (
                "ads_mcp.tools.management._permit",
                {"side_effect": lambda key, expiry: self.permits.add(key)},
            ),
            ("ads_mcp.tools.management._claim", {"side_effect": claim}),
            ("ads_mcp.tools.management._guard", {"side_effect": guard}),
        ]
        for target, settings in targets:
            p = patch(target, **settings)
            p.start()
            self.addCleanup(p.stop)

    def preview(self, *changes):
        return self.p.preview_changes(C, list(changes))

    def apply(self, preview):
        return self.p.apply_approved_changes(
            preview["preview_token"], approved=True
        )

    def test_thirty_minute_preview_window_and_exact_expiry(self):
        for apply_at in (2800, 2799):
            with (
                self.subTest(apply_at=apply_at),
                patch(
                    "ads_mcp.change_plans.engine.time.time", return_value=1000
                ) as clock,
            ):
                preview = self.preview(
                    {
                        "operation": "campaign_status",
                        "campaign_id": "10",
                        "status": "PAUSED",
                    }
                )
                self.assertEqual(preview["expires_at"], 2800)
                clock.return_value = apply_at
                if apply_at == 2800:
                    with self.assertRaisesRegex(ToolError, "expired"):
                        self.apply(preview)
                    self.assertFalse(
                        any(not c.validate_only for c in self.ads.calls)
                    )
                else:
                    self.assertEqual(self.apply(preview)["status"], "applied")

    def test_atomic_preview_and_two_updates_verify_individually(self):
        result = self.preview(
            {
                "operation": "campaign_status",
                "campaign_id": "10",
                "status": "PAUSED",
            },
            {
                "operation": "daily_budget",
                "campaign_id": "10",
                "amount": "125.50",
                "currency_code": "USD",
            },
        )
        self.assertEqual(result["operation_count"], 2)
        self.assertTrue(all(r.validate_only for r in self.ads.calls))
        self.assertEqual(self.ads.data["campaign"][CAM].status.name, "ENABLED")
        applied = self.apply(result)
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(len(applied["results"]), 2)
        self.assertTrue(all(r["verified"] for r in applied["results"]))
        self.assertEqual(
            self.ads.data["campaign_budget"][BUDGET].amount_micros, 125500000
        )

    def test_noop_preview_consumes_approval_without_google_write(self):
        result = self.preview(
            {
                "operation": "campaign_status",
                "campaign_id": "10",
                "status": "ENABLED",
            }
        )
        self.assertEqual(result["operation_count"], 0)
        self.assertEqual(self.apply(result)["status"], "no_change")
        with self.assertRaises(ToolError):
            self.apply(result)
        self.assertFalse(self.ads.calls)

    def test_stale_state_and_shared_membership_reject_before_live_write(self):
        result = self.preview(
            {
                "operation": "daily_budget",
                "campaign_id": "10",
                "amount": "125",
                "currency_code": "USD",
            }
        )
        self.ads.put(
            "campaign",
            resource_name=f"customers/{C}/campaigns/11",
            id=11,
            name="Other",
            status="PAUSED",
            campaign_budget=BUDGET,
            advertising_channel_type="SEARCH",
        )
        with self.assertRaises(ToolError):
            self.apply(result)
        self.assertFalse(any(not r.validate_only for r in self.ads.calls))

    def test_conflicting_fields_unknown_operations_and_raw_masks_fail_closed(
        self,
    ):
        change = {
            "operation": "campaign_status",
            "campaign_id": "10",
            "status": "PAUSED",
        }
        for changes in (
            [change, change | {"status": "ENABLED"}],
            [change | {"update_mask": ["campaign_budget"]}],
            [{"operation": "arbitrary_mutate", "method": "remove_everything"}],
        ):
            with self.subTest(changes=changes), self.assertRaises(ToolError):
                self.preview(*changes)

    def test_missing_approval_and_wire_coercion_never_write(self):
        result = self.preview(
            {
                "operation": "campaign_status",
                "campaign_id": "10",
                "status": "PAUSED",
            }
        )
        with self.assertRaises(ToolError):
            self.p.apply_approved_changes(result["preview_token"])
        tool = FunctionTool.from_function(self.p.apply_approved_changes)
        for value in (1, "yes", "true"):
            with self.assertRaises(Exception):
                asyncio.run(
                    tool.run(
                        {
                            "preview_token": result["preview_token"],
                            "approved": value,
                        }
                    )
                )
        self.assertFalse(any(not r.validate_only for r in self.ads.calls))

    def test_expired_other_caller_tampered_and_wrong_kind_tokens_rejected(self):
        result = self.preview(
            {
                "operation": "campaign_status",
                "campaign_id": "10",
                "status": "PAUSED",
            }
        )
        with (
            patch(
                "ads_mcp.change_plans.engine.time.time",
                return_value=result["expires_at"],
            ),
            self.assertRaises(ToolError),
        ):
            self.apply(result)
        with (
            patch(
                "ads_mcp.tools.negatives.get_access_token",
                return_value=SimpleNamespace(token="other"),
            ),
            self.assertRaises(ToolError),
        ):
            self.apply(result)
        with self.assertRaises(ToolError):
            self.apply(
                result | {"preview_token": result["preview_token"] + "1"}
            )

    def test_uncertain_response_is_read_back_without_retry(self):
        result = self.preview(
            {
                "operation": "campaign_status",
                "campaign_id": "10",
                "status": "PAUSED",
            }
        )
        self.ads.commit_then_timeout = True
        applied = self.apply(result)
        self.assertEqual(applied["status"], "observed_applied")
        self.assertTrue(applied["verified"])
        self.assertIsNone(applied["google_ads_changes_made"])
        self.assertEqual(sum(not r.validate_only for r in self.ads.calls), 1)

    def test_revalidation_failure_does_not_consume_or_apply(self):
        result = self.preview(
            {
                "operation": "campaign_status",
                "campaign_id": "10",
                "status": "PAUSED",
            }
        )
        self.ads.fail_validation = True
        with self.assertRaises(ToolError):
            self.apply(result)
        self.assertIn(result["preview_id"], self.permits)
        self.assertFalse(any(not r.validate_only for r in self.ads.calls))

    def test_currency_float_and_operation_count_restrictions(self):
        for amount, currency in (
            (1.25, "USD"),
            ("-1", "USD"),
            ("1.0000001", "USD"),
            ("125", "EUR"),
        ):
            with self.assertRaises(ToolError):
                self.preview(
                    {
                        "operation": "daily_budget",
                        "campaign_id": "10",
                        "amount": amount,
                        "currency_code": currency,
                    }
                )
        with self.assertRaises(ToolError):
            self.preview(
                *(
                    [
                        {
                            "operation": "campaign_status",
                            "campaign_id": "10",
                            "status": "PAUSED",
                        }
                    ]
                    * 101
                )
            )

    def test_keywords_are_typed_and_verified_as_a_bulk_plan(self):
        p = self.preview(
            {
                "operation": "keyword_add",
                "campaign_id": "10",
                "ad_group_id": "20",
                "negative": False,
                "status": "PAUSED",
                "keywords": [{"text": "bmw dealer", "match_type": "EXACT"}],
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        keyword = next(iter(self.ads.data["ad_group_criterion"].values()))
        self.assertFalse(keyword.negative)
        self.assertEqual(keyword.status.name, "PAUSED")
        criterion_id = str(keyword.criterion_id)
        p = self.preview(
            {
                "operation": "keyword_status",
                "campaign_id": "10",
                "ad_group_id": "20",
                "criterion_id": criterion_id,
                "status": "ENABLED",
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        p = self.preview(
            {
                "operation": "keyword_remove",
                "campaign_id": "10",
                "ad_group_id": "20",
                "criterion_id": criterion_id,
                "negative": False,
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_alias_dependencies_create_paused_group_before_keyword(self):
        p = self.preview(
            {
                "operation": "keyword_add",
                "campaign_id": "10",
                "ad_group_id": "@newGroup",
                "negative": False,
                "keywords": [{"text": "bmw cars", "match_type": "EXACT"}],
            },
            {
                "operation": "ad_group_create",
                "campaign_id": "10",
                "alias": "newGroup",
                "name": "New Group",
            },
        )
        request = self.ads.calls[0]
        self.assertEqual(
            request.mutate_operations[0].ad_group_operation.create.status.name,
            "PAUSED",
        )
        self.assertTrue(
            request.mutate_operations[
                1
            ].ad_group_criterion_operation.create.ad_group.endswith("/-1")
        )
        result = self.apply(p)
        self.assertEqual(result["status"], "applied")
        self.assertIn("newGroup", result["aliases"])

    def test_ad_group_status_rename_and_manual_bid(self):
        p = self.preview(
            {
                "operation": "ad_group_update",
                "campaign_id": "10",
                "ad_group_id": "20",
                "name": "New name",
                "status": "PAUSED",
                "cpc_bid": "2.50",
                "currency_code": "USD",
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        group = self.ads.data["ad_group"][GROUP]
        self.assertEqual(
            (group.name, group.status.name, group.cpc_bid_micros),
            ("New name", "PAUSED", 2500000),
        )

    def test_smart_bidding_rejects_ignored_manual_bid(self):
        self.ads.data["campaign"][
            CAM
        ].bidding_strategy_type = "MAXIMIZE_CONVERSIONS"
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "ad_group_update",
                    "campaign_id": "10",
                    "ad_group_id": "20",
                    "cpc_bid": "2",
                    "currency_code": "USD",
                }
            )

    def test_campaign_bidding_switch_and_target_mapping(self):
        p = self.preview(
            {
                "operation": "campaign_bidding",
                "campaign_id": "10",
                "strategy": "MAXIMIZE_CONVERSIONS",
                "target_cpa": "50",
                "currency_code": "USD",
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        self.assertEqual(
            self.ads.calls[-1]
            .mutate_operations[0]
            .campaign_operation.update.maximize_conversions.target_cpa_micros,
            50000000,
        )

    def test_create_then_activate_or_cross_type_alias_is_rejected(self):
        create = {
            "operation": "ad_group_create",
            "campaign_id": "10",
            "alias": "newGroup",
            "name": "Group",
        }
        for other in (
            {
                "operation": "ad_group_update",
                "campaign_id": "10",
                "ad_group_id": "@newGroup",
                "status": "ENABLED",
            },
            {
                "operation": "campaign_status",
                "campaign_id": "@newGroup",
                "status": "ENABLED",
            },
        ):
            with self.assertRaises(ToolError):
                self.preview(create, other)

    def test_untargeted_strategy_switch_uses_mutable_leaf_mask(self):
        self.preview(
            {
                "operation": "campaign_bidding",
                "campaign_id": "10",
                "strategy": "MAXIMIZE_CONVERSIONS",
            }
        )
        self.assertEqual(
            list(
                self.ads.calls[0]
                .mutate_operations[0]
                .campaign_operation.update_mask.paths
            ),
            ["maximize_conversions.target_cpa_micros"],
        )

    def test_rsa_create_and_update_preserve_creative_and_all_associations(self):
        creative = {
            "headlines": [
                {"text": "BMW Dealer"},
                {"text": "New BMW Cars"},
                {"text": "Explore Our Inventory"},
            ],
            "descriptions": [
                {"text": "Find your next BMW."},
                {"text": "Visit our showroom today."},
            ],
            "final_urls": ["https://dealer.example/cars"],
        }
        p = self.preview(
            {
                "operation": "rsa_create",
                "campaign_id": "10",
                "ad_group_id": "20",
                "alias": "newAd",
                **creative,
            }
        )
        result = self.apply(p)
        self.assertEqual(result["status"], "applied")
        resource = result["aliases"]["newAd"]
        ad_id = resource.rsplit("~", 1)[1]
        p = self.preview(
            {
                "operation": "rsa_update",
                "campaign_id": "10",
                "ad_group_id": "20",
                "ad_id": ad_id,
                "final_urls": ["https://dealer.example/new"],
            }
        )
        self.assertEqual(len(p["items"][0]["affected"]), 1)
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_asset_create_link_and_shared_update_show_full_impact(self):
        p = self.preview(
            {
                "operation": "asset_create",
                "alias": "callout",
                "asset_type": "CALLOUT",
                "text": "Family Owned",
            },
            {
                "operation": "asset_link",
                "campaign_id": "10",
                "level": "campaign",
                "asset_id": "@callout",
                "field_type": "CALLOUT",
            },
        )
        result = self.apply(p)
        self.assertEqual(result["status"], "applied")
        asset_id = result["aliases"]["callout"].rsplit("/", 1)[1]
        p = self.preview(
            {
                "operation": "asset_update",
                "asset_id": asset_id,
                "text": "Locally Owned",
            }
        )
        self.assertEqual(len(p["items"][0]["affected"]), 1)
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_ad_status_requires_existing_parent_and_preserves_ad_text(self):
        ad = self.ads.get_type("Ad")
        ad.resource_name = f"customers/{C}/ads/50"
        ad.id = 50
        ad.responsive_search_ad.headlines = [{"text": "BMW Dealer"}]
        self.ads.put(
            "ad_group_ad",
            resource_name=f"customers/{C}/adGroupAds/20~50",
            ad_group=GROUP,
            ad=ad,
            status="ENABLED",
        )
        p = self.preview(
            {
                "operation": "ad_status",
                "campaign_id": "10",
                "ad_group_id": "20",
                "ad_id": "50",
                "status": "PAUSED",
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        changed = self.ads.data["ad_group_ad"][
            f"customers/{C}/adGroupAds/20~50"
        ]
        self.assertEqual(
            changed.ad.responsive_search_ad.headlines[0].text, "BMW Dealer"
        )

    def test_existing_vehicle_inventory_replacement_removes_old_tree_explicitly(
        self,
    ):
        change = self.creation(
            operation="pmax_campaign_create",
            vehicles=True,
            merchant_id="999",
            feed_label="US",
            brand_assets=self.brand(),
            asset_groups=[
                {
                    "alias": "vehicles",
                    "name": "Vehicles",
                    "mode": "FEED_ONLY",
                    "inventory": {"mode": "FILTERED", "condition": "NEW"},
                }
            ],
        )
        self.ads.put(
            "product_link",
            resource_name=f"customers/{C}/productLinks/70",
            product_link_id=70,
            type_="MERCHANT_CENTER",
            merchant_center={"merchant_center_id": 999},
        )
        created = self.apply(self.preview(change))
        p = self.preview(
            {
                "operation": "asset_group_inventory",
                "campaign_id": created["aliases"]["campaign"].rsplit("/", 1)[1],
                "asset_group_id": created["aliases"]["vehicles"].rsplit("/", 1)[
                    1
                ],
                "inventory": {
                    "mode": "FILTERED",
                    "brand": "BMW",
                    "item_ids": ["stock-123"],
                },
            }
        )
        request = self.ads.calls[-1]
        verbs = [
            m.asset_group_listing_group_filter_operation._pb.WhichOneof(
                "operation"
            )
            for m in request.mutate_operations
        ]
        self.assertEqual(verbs[:3], ["remove"] * 3)
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_invalid_rsa_pack_and_wrong_asset_type_are_rejected(self):
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "rsa_create",
                    "campaign_id": "10",
                    "ad_group_id": "20",
                    "alias": "ad",
                    "headlines": [{"text": "Too few"}],
                    "descriptions": [],
                    "final_urls": ["https://dealer.example"],
                }
            )
        self.ads.put(
            "asset",
            resource_name=f"customers/{C}/assets/99",
            id=99,
            type_="IMAGE",
            source="ADVERTISER",
        )
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "asset_link",
                    "campaign_id": "10",
                    "level": "campaign",
                    "asset_id": "99",
                    "field_type": "CALLOUT",
                }
            )

    def test_literal_at_sign_text_is_not_a_resource_alias(self):
        p = self.preview(
            {
                "operation": "asset_create",
                "alias": "brand",
                "asset_type": "TEXT",
                "text": "@OurBrand",
            }
        )
        self.assertEqual(p["operation_count"], 1)

    def test_location_and_language_targets_are_typed_and_verified(self):
        self.ads.put(
            "geo_target_constant",
            resource_name="geoTargetConstants/2840",
            id=2840,
            name="United States",
            status="ENABLED",
        )
        self.ads.put(
            "language_constant",
            resource_name="languageConstants/1000",
            id=1000,
            name="English",
            code="en",
            targetable=True,
        )
        p = self.preview(
            {
                "operation": "location_add",
                "campaign_id": "10",
                "geo_target_id": "2840",
                "negative": False,
            },
            {
                "operation": "language_add",
                "campaign_id": "10",
                "language_id": "1000",
            },
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        self.assertEqual(len(self.ads.data["campaign_criterion"]), 2)

    def test_last_language_removal_requires_explicit_unrestricted_intent(self):
        self.ads.put(
            "language_constant",
            resource_name="languageConstants/1000",
            id=1000,
            name="English",
            code="en",
            targetable=True,
        )
        resource = f"customers/{C}/campaignCriteria/10~1"
        self.ads.put(
            "campaign_criterion",
            resource_name=resource,
            criterion_id=1,
            campaign=CAM,
            type_="LANGUAGE",
            status="ENABLED",
            language={"language_constant": "languageConstants/1000"},
        )
        change = {
            "operation": "target_remove",
            "campaign_id": "10",
            "criterion_id": "1",
            "criterion_type": "LANGUAGE",
            "negative": False,
        }
        with self.assertRaises(ToolError):
            self.preview(change)
        p = self.preview(change | {"allow_unrestricted": True})
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_schedule_replacement_splits_overnight_in_account_timezone(self):
        p = self.preview(
            {
                "operation": "schedule_replace",
                "campaign_id": "10",
                "slots": [{"day": "MONDAY", "start": "22:00", "end": "02:00"}],
            }
        )
        self.assertEqual(p["operation_count"], 2)
        self.assertEqual(p["account"]["time_zone"], "America/New_York")
        self.assertEqual(self.apply(p)["status"], "applied")
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "schedule_replace",
                    "campaign_id": "10",
                    "slots": [],
                }
            )

    def test_network_settings_and_eligible_device_modifier(self):
        p = self.preview(
            {
                "operation": "campaign_settings",
                "campaign_id": "10",
                "search_partners": False,
                "display_network": False,
                "name": "Updated",
            },
            {
                "operation": "device_bid",
                "campaign_id": "10",
                "device": "MOBILE",
                "modifier": "0.8",
            },
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        self.ads.data["campaign"][
            CAM
        ].bidding_strategy_type = "MAXIMIZE_CONVERSIONS"
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "device_bid",
                    "campaign_id": "10",
                    "device": "MOBILE",
                    "modifier": "1.5",
                }
            )

    def test_shared_negative_list_create_add_attach_edit_and_detach(self):
        p = self.preview(
            {
                "operation": "negative_list_create",
                "alias": "jobs",
                "name": "Employment",
                "keywords": [{"text": "jobs", "match_type": "PHRASE"}],
            },
            {
                "operation": "negative_list_attach",
                "campaign_id": "10",
                "shared_set_id": "@jobs",
            },
        )
        result = self.apply(p)
        self.assertEqual(result["status"], "applied")
        list_id = result["aliases"]["jobs"].rsplit("/", 1)[1]
        p = self.preview(
            {
                "operation": "negative_list_keywords",
                "shared_set_id": list_id,
                "add_keywords": [{"text": "careers", "match_type": "EXACT"}],
            }
        )
        self.assertTrue(
            any(row.get("campaign") == CAM for row in p["items"][0]["affected"])
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        p = self.preview(
            {
                "operation": "negative_list_detach",
                "campaign_id": "10",
                "shared_set_id": list_id,
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_pmax_shared_list_attachment_and_other_list_types_fail_closed(self):
        resource = f"customers/{C}/sharedSets/80"
        self.ads.put(
            "shared_set",
            resource_name=resource,
            id=80,
            name="Shared",
            type_="NEGATIVE_KEYWORDS",
            status="ENABLED",
        )
        self.ads.data["campaign"][
            CAM
        ].advertising_channel_type = "PERFORMANCE_MAX"
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "negative_list_attach",
                    "campaign_id": "10",
                    "shared_set_id": "80",
                }
            )
        self.ads.data["shared_set"][resource].type_ = "NEGATIVE_PLACEMENTS"
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "negative_list_update",
                    "shared_set_id": "80",
                    "name": "New",
                }
            )

    def test_float32_device_readback_and_noop_use_wire_precision(self):
        change = {
            "operation": "device_bid",
            "campaign_id": "10",
            "device": "MOBILE",
            "modifier": "0.8",
        }
        p = self.preview(change)
        self.apply(p)
        p = self.preview(change)
        self.assertEqual(p["operation_count"], 0)

    def creation(self, **updates):
        self.ads.put(
            "geo_target_constant",
            resource_name="geoTargetConstants/2840",
            id=2840,
            name="United States",
            status="ENABLED",
        )
        self.ads.put(
            "language_constant",
            resource_name="languageConstants/1000",
            id=1000,
            name="English",
            code="en",
            targetable=True,
        )
        return {
            "operation": "search_campaign_create",
            "alias": "campaign",
            "name": "New campaign",
            "daily_amount": "50",
            "currency_code": "USD",
            "bidding": {"strategy": "MAXIMIZE_CONVERSIONS"},
            "location_ids": ["2840"],
            "language_ids": ["1000"],
            "eu_political_ads": "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",
            **updates,
        }

    def brand(self):
        for ident, kind, content in (
            (80, "TEXT", "Example Dealer"),
            (81, "IMAGE", None),
            (82, "IMAGE", None),
            (83, "IMAGE", None),
            (84, "TEXT", "New Cars"),
            (85, "TEXT", "Visit Our Dealer"),
            (86, "TEXT", "Explore Inventory"),
            (87, "TEXT", "Your next vehicle is waiting"),
            (88, "TEXT", "Find the right vehicle for you."),
            (89, "TEXT", "Visit our local showroom."),
        ):
            fields = dict(
                resource_name=f"customers/{C}/assets/{ident}",
                id=ident,
                type_=kind,
                source="ADVERTISER",
            )
            if content:
                fields["text_asset"] = {"text": content}
            self.ads.put("asset", **fields)
        return [
            {"asset_id": "80", "field_type": "BUSINESS_NAME"},
            {"asset_id": "81", "field_type": "LOGO"},
        ]

    def test_search_creation_orders_dependencies_and_never_activates(self):
        p = self.preview(
            {
                "operation": "ad_group_create",
                "campaign_id": "@campaign",
                "alias": "group",
                "name": "New Group",
            },
            self.creation(),
        )
        req = self.ads.calls[0]
        self.assertEqual(
            req.mutate_operations[
                0
            ].campaign_budget_operation.create.explicitly_shared,
            False,
        )
        self.assertEqual(
            req.mutate_operations[1].campaign_operation.create.status.name,
            "PAUSED",
        )
        result = self.apply(p)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(set(result["aliases"]), {"campaign", "group"})
        for change in self.ads.data["campaign"].values():
            if change.name == "New campaign":
                self.assertEqual(change.status.name, "PAUSED")
        with self.assertRaises(ToolError):
            self.preview(
                self.creation(),
                {
                    "operation": "campaign_status",
                    "campaign_id": "@campaign",
                    "status": "ENABLED",
                },
            )

    def test_creation_requires_explicit_scope_currency_and_declaration(self):
        for change in (
            self.creation(location_ids=[]),
            self.creation(currency_code="EUR"),
            {
                k: v
                for k, v in self.creation().items()
                if k != "eu_political_ads"
            },
        ):
            with self.assertRaises(ToolError):
                self.preview(change)

    def test_vehicle_creation_requires_link_and_builds_filtered_inventory(self):
        change = self.creation(
            operation="pmax_campaign_create",
            vehicles=True,
            merchant_id="999",
            feed_label="US",
            brand_assets=self.brand(),
            asset_groups=[
                {
                    "alias": "vehicles",
                    "name": "New Vehicles",
                    "mode": "FEED_ONLY",
                    "inventory": {
                        "mode": "FILTERED",
                        "condition": "NEW",
                        "custom_labels": [{"index": 0, "value": "2026"}],
                    },
                }
            ],
        )
        with self.assertRaises(ToolError):
            self.preview(change)
        self.ads.put(
            "product_link",
            resource_name=f"customers/{C}/productLinks/70",
            product_link_id=70,
            type_="MERCHANT_CENTER",
            merchant_center={"merchant_center_id": 999},
        )
        p = self.preview(change)
        campaign = next(
            m.campaign_operation.create
            for m in self.ads.calls[-1].mutate_operations
            if m._pb.WhichOneof("operation") == "campaign_operation"
        )
        self.assertEqual(campaign.listing_type.name, "VEHICLES")
        filters = [
            m.asset_group_listing_group_filter_operation.create
            for m in self.ads.calls[-1].mutate_operations
            if m._pb.WhichOneof("operation")
            == "asset_group_listing_group_filter_operation"
        ]
        self.assertTrue(any(f.type_.name == "UNIT_EXCLUDED" for f in filters))
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_nonretail_pmax_requires_complete_custom_assets(self):
        assets = [
            {"asset_id": str(i), "field_type": field}
            for i, field in (
                (84, "HEADLINE"),
                (85, "HEADLINE"),
                (86, "HEADLINE"),
                (87, "LONG_HEADLINE"),
                (88, "DESCRIPTION"),
                (89, "DESCRIPTION"),
                (82, "MARKETING_IMAGE"),
                (83, "SQUARE_MARKETING_IMAGE"),
            )
        ]
        change = self.creation(
            operation="pmax_campaign_create",
            brand_assets=self.brand(),
            asset_groups=[
                {
                    "alias": "custom",
                    "name": "Custom Group",
                    "mode": "CUSTOM",
                    "final_urls": ["https://dealer.example"],
                    "assets": assets,
                }
            ],
        )
        p = self.preview(change)
        self.assertEqual(self.apply(p)["status"], "applied")
        change["asset_groups"][0]["assets"] = assets[:3]
        with self.assertRaises(ToolError):
            self.preview(change)

    def test_incomplete_pmax_group_can_still_be_paused(self):
        self.ads.data["campaign"][
            CAM
        ].advertising_channel_type = "PERFORMANCE_MAX"
        self.ads.data["campaign"][CAM].brand_guidelines_enabled = True
        self.ads.put(
            "asset_group",
            resource_name=f"customers/{C}/assetGroups/40",
            id=40,
            campaign=CAM,
            name="Incomplete",
            status="ENABLED",
        )
        p = self.preview(
            {
                "operation": "asset_group_update",
                "campaign_id": "10",
                "asset_group_id": "40",
                "status": "PAUSED",
            }
        )
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_remove_then_update_same_keyword_is_rejected(self):
        self.ads.put(
            "ad_group_criterion",
            resource_name=f"customers/{C}/adGroupCriteria/20~50",
            criterion_id=50,
            ad_group=GROUP,
            type_="KEYWORD",
            negative=False,
            status="ENABLED",
            keyword={"text": "bmw", "match_type": "EXACT"},
        )
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "keyword_remove",
                    "campaign_id": "10",
                    "ad_group_id": "20",
                    "criterion_id": "50",
                    "negative": False,
                },
                {
                    "operation": "keyword_status",
                    "campaign_id": "10",
                    "ad_group_id": "20",
                    "criterion_id": "50",
                    "status": "PAUSED",
                },
            )

    def test_strategy_switch_and_dependent_bid_edit_require_separate_previews(
        self,
    ):
        for changes in (
            [
                {
                    "operation": "campaign_bidding",
                    "campaign_id": "10",
                    "strategy": "MAXIMIZE_CONVERSIONS",
                },
                {
                    "operation": "ad_group_update",
                    "campaign_id": "10",
                    "ad_group_id": "20",
                    "cpc_bid": "2",
                    "currency_code": "USD",
                },
            ],
            [
                {
                    "operation": "ad_group_update",
                    "campaign_id": "10",
                    "ad_group_id": "20",
                    "cpc_bid": "2",
                    "currency_code": "USD",
                },
                {
                    "operation": "campaign_bidding",
                    "campaign_id": "10",
                    "strategy": "MAXIMIZE_CONVERSIONS",
                },
            ],
        ):
            with self.assertRaises(ToolError):
                self.preview(*changes)

    def test_lost_create_response_is_uncertain_and_never_retried(self):
        p = self.preview(
            {
                "operation": "asset_create",
                "alias": "callout",
                "asset_type": "CALLOUT",
                "text": "Visit Today",
            }
        )
        self.ads.commit_then_timeout = True
        result = self.apply(p)
        self.assertEqual(result["status"], "uncertain")
        self.assertFalse(result["verified"])
        self.assertEqual(result["aliases"], {})
        self.assertEqual(sum(not r.validate_only for r in self.ads.calls), 1)
        with self.assertRaises(ToolError):
            self.apply(p)

    def test_portfolio_target_edit_snapshots_every_attached_campaign(self):
        resource = f"customers/{C}/biddingStrategies/70"
        self.ads.put(
            "bidding_strategy",
            resource_name=resource,
            id=70,
            name="Shared CPA",
            status="ENABLED",
            type_="TARGET_CPA",
            target_cpa={"target_cpa_micros": 10000000},
        )
        self.ads.data["campaign"][CAM].bidding_strategy = resource
        self.ads.put(
            "campaign",
            resource_name=f"customers/{C}/campaigns/11",
            id=11,
            name="Second Search",
            status="PAUSED",
            advertising_channel_type="SEARCH",
            bidding_strategy=resource,
        )
        p = self.preview(
            {
                "operation": "portfolio_targets",
                "bidding_strategy_id": "70",
                "target_cpa": "15",
                "currency_code": "USD",
            }
        )
        self.assertEqual(
            {r["name"] for r in p["items"][0]["affected"]},
            {"Search", "Second Search"},
        )
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_shared_list_explicit_cleanup_removes_keywords_and_links_first(
        self,
    ):
        result = self.apply(
            self.preview(
                {
                    "operation": "negative_list_create",
                    "alias": "list",
                    "name": "Jobs",
                    "keywords": [{"text": "jobs", "match_type": "EXACT"}],
                },
                {
                    "operation": "negative_list_attach",
                    "shared_set_id": "@list",
                    "campaign_id": "10",
                },
            )
        )
        ident = result["aliases"]["list"].rsplit("/", 1)[1]
        word = next(iter(self.ads.data["shared_criterion"].values()))
        with self.assertRaises(ToolError):
            self.preview(
                {"operation": "negative_list_remove", "shared_set_id": ident}
            )
        p = self.preview(
            {"operation": "negative_list_remove", "shared_set_id": ident},
            {
                "operation": "negative_list_keywords",
                "shared_set_id": ident,
                "remove_criterion_ids": [str(word.criterion_id)],
            },
            {
                "operation": "negative_list_detach",
                "shared_set_id": ident,
                "campaign_id": "10",
            },
        )
        self.assertEqual(
            self.ads.calls[-1]
            .mutate_operations[-1]
            ._pb.WhichOneof("operation"),
            "shared_set_operation",
        )
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_asset_unlink_does_not_edit_the_shared_asset(self):
        result = self.apply(
            self.preview(
                {
                    "operation": "asset_create",
                    "alias": "callout",
                    "asset_type": "CALLOUT",
                    "text": "Visit Today",
                },
                {
                    "operation": "asset_link",
                    "campaign_id": "10",
                    "level": "campaign",
                    "asset_id": "@callout",
                    "field_type": "CALLOUT",
                },
            )
        )
        asset_id = result["aliases"]["callout"].rsplit("/", 1)[1]
        p = self.preview(
            {
                "operation": "asset_unlink",
                "campaign_id": "10",
                "level": "campaign",
                "asset_id": asset_id,
                "field_type": "CALLOUT",
            }
        )
        self.assertEqual(p["operation_count"], 1)
        self.assertEqual(self.apply(p)["status"], "applied")
        self.assertIn(result["aliases"]["callout"], self.ads.data["asset"])

    def test_shared_ad_impact_includes_named_parent_campaigns_and_groups(self):
        from ads_mcp.change_plans import creative
        from ads_mcp.change_plans.core import Builder

        ad = self.ads.get_type("Ad")
        ad.resource_name = f"customers/{C}/ads/50"
        ad.id = 50
        self.ads.put(
            "ad_group_ad",
            resource_name=f"customers/{C}/adGroupAds/20~50",
            ad_group=GROUP,
            ad=ad,
            status="ENABLED",
        )
        b = Builder(self.ads, C, "9999999999")
        b.begin({"operation": "rsa_update"})
        b.affected("ad_group_ad", "ad_group_ad.ad.id = 50")
        row = b.view()["items"][0]["affected"][0]
        self.assertEqual(row.get("campaign_name"), "Search")
        self.assertEqual(row.get("ad_group_name"), "New Cars")

    def test_large_list_snapshot_remains_small_and_detects_unrelated_edits(
        self,
    ):
        resource = f"customers/{C}/sharedSets/80"
        self.ads.put(
            "shared_set",
            resource_name=resource,
            id=80,
            name="Large list",
            type_="NEGATIVE_KEYWORDS",
            status="ENABLED",
        )
        for i in range(3000):
            self.ads.put(
                "shared_criterion",
                resource_name=f"customers/{C}/sharedCriteria/80~{i+1}",
                shared_set=resource,
                criterion_id=i + 1,
                type_="KEYWORD",
                keyword={"text": str(i) + "x" * 70, "match_type": "EXACT"},
            )
        p = self.preview(
            {
                "operation": "negative_list_keywords",
                "shared_set_id": "80",
                "add_keywords": [{"text": "careers", "match_type": "EXACT"}],
            }
        )
        self.assertLess(len(p["preview_token"]), 20000)
        next(iter(self.ads.data["shared_criterion"].values())).keyword.text = (
            "changed"
        )
        with self.assertRaises(ToolError):
            self.apply(p)

    def test_review_inventory_preserves_webpage_source_and_shows_old_dimensions(
        self,
    ):
        self.ads.data["campaign"][
            CAM
        ].advertising_channel_type = "PERFORMANCE_MAX"
        self.ads.data["campaign"][CAM].shopping_setting.merchant_id = 999
        group = f"customers/{C}/assetGroups/40"
        self.ads.put(
            "asset_group",
            resource_name=group,
            id=40,
            campaign=CAM,
            name="Vehicles",
            status="PAUSED",
        )
        web = f"customers/{C}/assetGroupListingGroupFilters/40~51"
        self.ads.put(
            "asset_group_listing_group_filter",
            resource_name=web,
            id=51,
            asset_group=group,
            type_="UNIT_INCLUDED",
            listing_source="WEBPAGE",
        )
        old = f"customers/{C}/assetGroupListingGroupFilters/40~52"
        self.ads.put(
            "asset_group_listing_group_filter",
            resource_name=old,
            id=52,
            asset_group=group,
            type_="UNIT_INCLUDED",
            listing_source="SHOPPING",
            case_value={"product_type": {"level": "LEVEL1", "value": "Cars"}},
        )
        p = self.preview(
            {
                "operation": "asset_group_inventory",
                "campaign_id": "10",
                "asset_group_id": "40",
                "inventory": {"mode": "ALL"},
            }
        )
        removed = [
            c for c in p["items"][0]["changes"] if c["operation"] == "remove"
        ]
        self.assertEqual([c["resource_name"] for c in removed], [old])
        self.assertEqual(
            removed[0]["before"]["case_value.product_type.value"], "Cars"
        )
        self.assertEqual(self.apply(p)["status"], "applied")
        self.assertIn(web, self.ads.data["asset_group_listing_group_filter"])

    def shared_fixture(self, attached=False):
        resource = f"customers/{C}/sharedSets/80"
        self.ads.put(
            "shared_set",
            resource_name=resource,
            id=80,
            name="Jobs",
            type_="NEGATIVE_KEYWORDS",
            status="ENABLED",
        )
        self.ads.put(
            "shared_criterion",
            resource_name=f"customers/{C}/sharedCriteria/80~50",
            shared_set=resource,
            criterion_id=50,
            type_="KEYWORD",
            keyword={"text": "jobs", "match_type": "EXACT"},
        )
        if attached:
            self.ads.put(
                "campaign_shared_set",
                resource_name=f"customers/{C}/campaignSharedSets/10~80",
                shared_set=resource,
                campaign=CAM,
                status="ENABLED",
            )

    def test_review_shared_attachment_and_detachment_bind_visible_list_terms(
        self,
    ):
        for attached in (False, True):
            self.shared_fixture(attached)
            p = self.preview(
                {
                    "operation": (
                        "negative_list_detach"
                        if attached
                        else "negative_list_attach"
                    ),
                    "campaign_id": "10",
                    "shared_set_id": "80",
                }
            )
            self.assertEqual(
                p["items"][0].get("shared_keywords"),
                [{"criterion_id": "50", "text": "jobs", "match_type": "EXACT"}],
            )
            self.ads.data["shared_criterion"][
                f"customers/{C}/sharedCriteria/80~50"
            ].keyword.text = "bmw"
            with self.assertRaises(ToolError):
                self.apply(p)

    def test_review_override_requires_campaign_target_and_clear_is_mask_only(
        self,
    ):
        camp = self.ads.data["campaign"][CAM]
        camp.bidding_strategy_type = "MAXIMIZE_CONVERSIONS"
        change = {
            "operation": "ad_group_update",
            "campaign_id": "10",
            "ad_group_id": "20",
            "target_cpa": "15",
            "currency_code": "USD",
        }
        with self.assertRaises(ToolError):
            self.preview(change)
        camp.maximize_conversions.target_cpa_micros = 20000000
        group = self.ads.data["ad_group"][GROUP]
        group.target_cpa_micros = 15000000
        group.effective_target_cpa_micros = 15000000
        group.effective_target_cpa_source = "AD_GROUP"
        p = self.preview(
            {
                "operation": "ad_group_update",
                "campaign_id": "10",
                "ad_group_id": "20",
                "clear_target_cpa": True,
            }
        )
        op = self.ads.calls[-1].mutate_operations[0].ad_group_operation
        self.assertIn("target_cpa_micros", op.update_mask.paths)
        self.assertFalse(op.update._pb.HasField("target_cpa_micros"))
        self.assertEqual(self.apply(p)["status"], "applied")
        self.assertEqual(
            group.effective_target_cpa_source.name, "CAMPAIGN_BIDDING_STRATEGY"
        )

    def test_review_impression_share_device_only_allows_exclusion(self):
        self.ads.data["campaign"][
            CAM
        ].bidding_strategy_type = "TARGET_IMPRESSION_SHARE"
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "device_bid",
                    "campaign_id": "10",
                    "device": "MOBILE",
                    "modifier": "1.2",
                }
            )
        self.assertEqual(
            self.apply(
                self.preview(
                    {
                        "operation": "device_bid",
                        "campaign_id": "10",
                        "device": "MOBILE",
                        "modifier": "0",
                    }
                )
            )["status"],
            "applied",
        )

    def test_review_retail_custom_mode_cannot_become_feed_only_implicitly(self):
        self.ads.data["campaign"][
            CAM
        ].advertising_channel_type = "PERFORMANCE_MAX"
        self.ads.data["campaign"][CAM].shopping_setting.merchant_id = 999
        self.ads.put(
            "asset_group",
            resource_name=f"customers/{C}/assetGroups/40",
            id=40,
            campaign=CAM,
            name="Retail",
            status="PAUSED",
        )
        with self.assertRaisesRegex(ToolError, "custom|CUSTOM"):
            self.preview(
                {
                    "operation": "asset_group_assets",
                    "campaign_id": "10",
                    "asset_group_id": "40",
                    "mode": "CUSTOM",
                    "assets": [],
                }
            )

    def test_review_campaign_brand_unlink_requires_complete_final_brand_pack(
        self,
    ):
        self.ads.data["campaign"][
            CAM
        ].advertising_channel_type = "PERFORMANCE_MAX"
        self.ads.data["campaign"][CAM].brand_guidelines_enabled = True
        self.brand()
        self.ads.put(
            "campaign_asset",
            resource_name=f"customers/{C}/campaignAssets/10~81~LOGO",
            campaign=CAM,
            asset=f"customers/{C}/assets/81",
            field_type="LOGO",
            status="ENABLED",
        )
        with self.assertRaisesRegex(ToolError, "Brand|brand"):
            self.preview(
                {
                    "operation": "asset_unlink",
                    "campaign_id": "10",
                    "level": "campaign",
                    "asset_id": "81",
                    "field_type": "LOGO",
                }
            )

    def test_review_conflicting_logical_associations_and_strategy_oneofs_rejected(
        self,
    ):
        for attached in (False, True):
            self.shared_fixture(attached)
            with self.assertRaises(ToolError):
                self.preview(
                    {
                        "operation": "negative_list_attach",
                        "campaign_id": "10",
                        "shared_set_id": "80",
                    },
                    {
                        "operation": "negative_list_detach",
                        "campaign_id": "10",
                        "shared_set_id": "80",
                    },
                )
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "campaign_bidding",
                    "campaign_id": "10",
                    "strategy": "MAXIMIZE_CONVERSIONS",
                },
                {
                    "operation": "campaign_bidding",
                    "campaign_id": "10",
                    "strategy": "MAXIMIZE_CONVERSION_VALUE",
                },
            )
        self.ads.put(
            "asset",
            resource_name=f"customers/{C}/assets/80",
            id=80,
            type_="CALLOUT",
            source="ADVERTISER",
            callout_asset={"callout_text": "Visit Today"},
        )
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "asset_link",
                    "campaign_id": "10",
                    "level": "campaign",
                    "asset_id": "80",
                    "field_type": "CALLOUT",
                },
                {
                    "operation": "asset_unlink",
                    "campaign_id": "10",
                    "level": "campaign",
                    "asset_id": "80",
                    "field_type": "CALLOUT",
                },
            )

    def test_review_final_target_removal_previews_explicit_unrestricted_reach(
        self,
    ):
        self.creation()
        self.ads.put(
            "campaign_criterion",
            resource_name=f"customers/{C}/campaignCriteria/10~50",
            campaign=CAM,
            criterion_id=50,
            type_="LANGUAGE",
            negative=False,
            status="ENABLED",
            language={"language_constant": "languageConstants/1000"},
        )
        p = self.preview(
            {
                "operation": "target_remove",
                "campaign_id": "10",
                "criterion_id": "50",
                "criterion_type": "LANGUAGE",
                "negative": False,
                "allow_unrestricted": True,
            }
        )
        scope = p["items"][0].get("effective_scope", {})
        self.assertTrue(scope.get("all_languages"))
        self.assertEqual(p["items"][0].get("removed_target_name"), "English")

    def test_review_rsa_policy_and_performance_are_not_approved_configuration(
        self,
    ):
        created = self.apply(
            self.preview(
                {
                    "operation": "rsa_create",
                    "campaign_id": "10",
                    "ad_group_id": "20",
                    "alias": "rsa",
                    "headlines": [
                        {"text": x}
                        for x in ("BMW Dealer", "New Cars", "Visit Today")
                    ],
                    "descriptions": [
                        {"text": "Visit the dealer."},
                        {"text": "Find your next car."},
                    ],
                    "final_urls": ["https://dealer.example"],
                }
            )
        )
        ad_id = created["aliases"]["rsa"].rsplit("~", 1)[1]
        ad = self.ads.data["ad"][f"customers/{C}/ads/{ad_id}"]
        headline = ad.responsive_search_ad.headlines[0]
        headline.asset_performance_label = "BEST"
        headline.policy_summary_info.approval_status = "APPROVED"
        p = self.preview(
            {
                "operation": "rsa_update",
                "campaign_id": "10",
                "ad_group_id": "20",
                "ad_id": ad_id,
                "final_urls": ["https://dealer.example/new"],
            }
        )
        headline.asset_performance_label = "LOW"
        headline.policy_summary_info.approval_status = "DISAPPROVED"
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_review_new_shared_list_does_not_send_output_only_status(self):
        self.preview(
            {
                "operation": "negative_list_create",
                "alias": "list",
                "name": "Jobs",
            }
        )
        op = self.ads.calls[-1].mutate_operations[0].shared_set_operation
        self.assertEqual(op.create.status.name, "UNSPECIFIED")

    def test_review_custom_empty_pack_is_rejected_with_a_valid_retail_tree(
        self,
    ):
        self.ads.data["campaign"][
            CAM
        ].advertising_channel_type = "PERFORMANCE_MAX"
        self.ads.data["campaign"][CAM].shopping_setting.merchant_id = 999
        group = f"customers/{C}/assetGroups/40"
        self.ads.put(
            "asset_group",
            resource_name=group,
            id=40,
            campaign=CAM,
            name="Retail",
            status="PAUSED",
        )
        self.ads.put(
            "asset_group_listing_group_filter",
            resource_name=f"customers/{C}/assetGroupListingGroupFilters/40~50",
            id=50,
            asset_group=group,
            listing_source="SHOPPING",
            type_="UNIT_INCLUDED",
        )
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "asset_group_assets",
                    "campaign_id": "10",
                    "asset_group_id": "40",
                    "mode": "CUSTOM",
                    "assets": [],
                }
            )

    def test_review_shared_attachment_rejects_list_changes_since_preview(self):
        self.shared_fixture()
        p = self.preview(
            {
                "operation": "negative_list_attach",
                "campaign_id": "10",
                "shared_set_id": "80",
            }
        )
        self.ads.data["shared_criterion"][
            f"customers/{C}/sharedCriteria/80~50"
        ].keyword.text = "bmw"
        with self.assertRaises(ToolError):
            self.apply(p)

    def test_review_multiple_strategy_branches_are_one_logical_conflict(self):
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "campaign_bidding",
                    "campaign_id": "10",
                    "strategy": "MAXIMIZE_CONVERSIONS",
                },
                {
                    "operation": "campaign_bidding",
                    "campaign_id": "10",
                    "strategy": "MAXIMIZE_CONVERSION_VALUE",
                },
            )

    def test_review_asset_association_conflict_reserves_noop_intents(self):
        self.ads.put(
            "asset",
            resource_name=f"customers/{C}/assets/80",
            id=80,
            type_="CALLOUT",
            source="ADVERTISER",
            callout_asset={"callout_text": "Visit Today"},
        )
        with self.assertRaises(ToolError):
            self.preview(
                {
                    "operation": "asset_link",
                    "campaign_id": "10",
                    "level": "campaign",
                    "asset_id": "80",
                    "field_type": "CALLOUT",
                },
                {
                    "operation": "asset_unlink",
                    "campaign_id": "10",
                    "level": "campaign",
                    "asset_id": "80",
                    "field_type": "CALLOUT",
                },
            )

    def test_targeting_constant_creation_lets_google_assign_fixed_criterion_ids(
        self,
    ):
        p = self.preview(self.creation())
        criteria = [
            m.campaign_criterion_operation.create
            for m in self.ads.calls[-1].mutate_operations
            if m._pb.WhichOneof("operation") == "campaign_criterion_operation"
        ]
        self.assertEqual(len(criteria), 2)
        self.assertTrue(
            all(not criterion.resource_name for criterion in criteria)
        )
        self.assertEqual(self.apply(p)["status"], "applied")

    def test_vehicle_creation_requires_explicit_feed_scope_and_supports_all_feeds(
        self,
    ):
        change = self.creation(
            operation="pmax_campaign_create",
            vehicles=True,
            merchant_id="999",
            all_feeds=True,
            brand_assets=self.brand(),
            asset_groups=[
                {
                    "alias": "vehicles",
                    "name": "Vehicles",
                    "mode": "FEED_ONLY",
                    "inventory": {"mode": "FILTERED", "condition": "NEW"},
                }
            ],
        )
        self.ads.put(
            "product_link",
            resource_name=f"customers/{C}/productLinks/70",
            product_link_id=70,
            type_="MERCHANT_CENTER",
            merchant_center={"merchant_center_id": 999},
        )
        p = self.preview(change)
        self.assertEqual(
            p["items"][0]["feed_selection"],
            {"merchant_id": "999", "all_feeds": True, "feed_label": None},
        )
        camp = next(
            m.campaign_operation.create
            for m in self.ads.calls[-1].mutate_operations
            if m._pb.WhichOneof("operation") == "campaign_operation"
        )
        self.assertEqual(camp.shopping_setting.feed_label, "")
        self.assertEqual(self.apply(p)["status"], "applied")
        for invalid in (
            change | {"all_feeds": False},
            change | {"feed_label": "US"},
            change | {"all_feeds": False, "feed_label": "lowercase"},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ToolError):
                    self.preview(invalid)

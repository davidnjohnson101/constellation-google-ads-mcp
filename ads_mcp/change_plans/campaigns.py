"""Paused Search and PMax/Vehicle Ads creation; no account/feed provisioning."""

import re
from fastmcp.exceptions import ToolError
from ads_mcp.change_plans import bidding, creative, targeting
from ads_mcp.change_plans.core import FIELDS, amount_micros
from ads_mcp.tools import negatives as n

FIELDS["product_link"] = [
    "product_link_id",
    "type",
    "merchant_center.merchant_center_id",
]
if "delivery_method" not in FIELDS["campaign_budget"]:
    FIELDS["campaign_budget"].append("delivery_method")


def build(b, c):
    pmax = c["operation"] == "pmax_campaign_create"
    channel = "PERFORMANCE_MAX" if pmax else "SEARCH"
    if c["currency_code"] != b.reader.account["currency_code"]:
        raise ToolError(
            "The new budget currency must match the account currency."
        )
    for name, flag in (
        ("location_ids", "all_locations"),
        ("language_ids", "all_languages"),
    ):
        if bool(c[name]) == c[flag]:
            raise ToolError(
                "Specify explicit targets or explicit all-location/all-language scope."
            )
        if len(set(c[name])) != len(c[name]):
            raise ToolError("Target constants must be distinct.")
    if not pmax and (
        c.get("merchant_id")
        or c.get("feed_label")
        or c["all_feeds"]
        or c["vehicles"]
        or c["brand_assets"]
        or c["asset_groups"]
    ):
        raise ToolError(
            "Merchant, vehicle and asset-group settings require Performance Max."
        )
    if pmax and (c["search_partners"] or c["display_network"]):
        raise ToolError(
            "Search network toggles do not apply to Performance Max."
        )
    budget = b.reserve("campaign_budget")
    b.emit(
        "campaign_budget",
        "create",
        budget,
        {
            "name": bidding.text(c["name"]),
            "amount_micros": amount_micros(c["daily_amount"]),
            "period": "DAILY",
            "delivery_method": "STANDARD",
            "explicitly_shared": False,
        },
    )
    resource = b.reserve("campaign", c["alias"])
    after = {
        "name": bidding.text(c["name"]),
        "status": "PAUSED",
        "advertising_channel_type": channel,
        "campaign_budget": budget,
        "contains_eu_political_advertising": c["eu_political_ads"],
        "geo_target_type_setting.positive_geo_target_type": "PRESENCE",
        "geo_target_type_setting.negative_geo_target_type": "PRESENCE",
    }
    path, data, strategy_expected = bidding.scheme(
        b, c["bidding"] | {"currency_code": c["currency_code"]}, channel
    )
    after |= (
        {path + "." + key: val for key, val in data.items()}
        if data
        else {path: {}}
    )
    for name in ("start_date", "end_date"):
        if c.get(name) is not None:
            after[name + "_time"] = targeting.date_time(
                c[name], name == "end_date"
            )
    if after.get("start_date_time", "") > after.get("end_date_time", "9999"):
        raise ToolError("The campaign start must not follow its end date.")
    if pmax:
        if not c["asset_groups"]:
            raise ToolError(
                "Performance Max creation requires at least one complete asset group."
            )
        after["brand_guidelines_enabled"] = True
        if c.get("merchant_id"):
            merchant = n._id(c["merchant_id"], "merchant_id")
            links = b.reader.query(
                "product_link",
                f"product_link.merchant_center.merchant_center_id = {merchant} AND product_link.type = MERCHANT_CENTER",
            )
            if len(links) != 1:
                raise ToolError(
                    "The Merchant Center account must already be linked to this Google Ads client."
                )
            after["shopping_setting.merchant_id"] = int(merchant)
            label = c.get("feed_label")
            if bool(label) == c["all_feeds"]:
                raise ToolError(
                    "Specify a feed_label or explicit all_feeds=true, not both."
                )
            if label is not None:
                if not re.fullmatch(r"[A-Z0-9_-]{1,20}", label):
                    raise ToolError(
                        "Feed labels require 1–20 uppercase letters, numbers, hyphens or underscores."
                    )
                after["shopping_setting.feed_label"] = label
            b.current["feed_selection"] = {
                "merchant_id": merchant,
                "all_feeds": c["all_feeds"],
                "feed_label": label,
            }
            if c["vehicles"]:
                after["listing_type"] = "VEHICLES"
        elif c["vehicles"] or c.get("feed_label") or c["all_feeds"]:
            raise ToolError(
                "Vehicle Ads/feed selection requires an existing linked Merchant Center account."
            )
    else:
        after |= {
            "network_settings.target_google_search": True,
            "network_settings.target_search_network": c["search_partners"],
            "network_settings.target_content_network": c["display_network"],
        }
    expected = {
        key: val for key, val in after.items() if key != path
    } | strategy_expected
    b.emit(
        "campaign",
        "create",
        resource,
        after,
        alias=c["alias"],
        expected=expected,
    )
    b.virtual[resource]["bidding_strategy_type"] = strategy_expected[
        "bidding_strategy_type"
    ]
    b.current["effective_scope"] = {
        "all_locations": c["all_locations"],
        "all_languages": c["all_languages"],
        "activation": "PAUSED; separate approval required to enable",
    }
    for ident in c["location_ids"]:
        targeting.build(
            b,
            {
                "operation": "location_add",
                "campaign_id": "@" + c["alias"],
                "geo_target_id": ident,
                "negative": False,
            },
        )
    for ident in c["language_ids"]:
        targeting.build(
            b,
            {
                "operation": "language_add",
                "campaign_id": "@" + c["alias"],
                "language_id": ident,
            },
        )
    if pmax:
        for asset in c["brand_assets"]:
            if asset["field_type"] not in {
                "BUSINESS_NAME",
                "LOGO",
                "LANDSCAPE_LOGO",
            }:
                raise ToolError(
                    "Only business-name/logo associations belong in the brand asset pack."
                )
            creative.binding(
                b,
                {
                    "operation": "asset_link",
                    "campaign_id": "@" + c["alias"],
                    "level": "campaign",
                    **asset,
                },
            )
        for group in c["asset_groups"]:
            creative.build(
                b,
                {
                    "operation": "asset_group_create",
                    "campaign_id": "@" + c["alias"],
                    **group,
                },
            )

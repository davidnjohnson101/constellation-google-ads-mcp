"""Eligible ad groups, manual CPC and explicit bid-strategy/target edits."""

import re
from decimal import Decimal

from fastmcp.exceptions import ToolError

from ads_mcp.change_plans.core import amount_micros


def text(value, limit=255):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(c) < 32 for c in value)
    ):
        raise ToolError(
            f"Supply nonempty text within {limit} characters without controls."
        )
    return value


def money(b, c, key):
    if c.get("currency_code") != b.reader.account["currency_code"]:
        raise ToolError(
            "An exact matching account currency is required for monetary changes."
        )
    return amount_micros(c[key])


def ratio(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6})?", value)
        or Decimal(value) <= 0
    ):
        raise ToolError(
            "ROAS must be an explicit positive decimal ratio string, e.g. '3.5' for 350%."
        )
    return float(Decimal(value))


def manual(camp):
    if camp["bidding_strategy_type"] != "MANUAL_CPC":
        raise ToolError(
            "Manual CPC edits would be ignored by this bidding strategy."
        )


def scheme(b, c, channel):
    strategy = c["strategy"]
    if channel == "PERFORMANCE_MAX" and strategy not in {
        "MAXIMIZE_CONVERSIONS",
        "MAXIMIZE_CONVERSION_VALUE",
    }:
        raise ToolError(
            "Performance Max supports its Maximize Conversions/Conversion Value bidding families."
        )
    if strategy in {"TARGET_CPA", "TARGET_ROAS"} and channel in {
        "SEARCH",
        "PERFORMANCE_MAX",
    }:
        raise ToolError(
            "For Search/PMax select a Maximize strategy with its explicit CPA/ROAS target."
        )
    if strategy == "MANUAL_CPC" and channel not in {
        "SEARCH",
        "SHOPPING",
        "DISPLAY",
    }:
        raise ToolError("Manual CPC is unsupported for this campaign type.")
    field = {
        "MANUAL_CPC": "manual_cpc",
        "MAXIMIZE_CLICKS": "target_spend",
        "MAXIMIZE_CONVERSIONS": "maximize_conversions",
        "MAXIMIZE_CONVERSION_VALUE": "maximize_conversion_value",
        "TARGET_CPA": "target_cpa",
        "TARGET_ROAS": "target_roas",
    }[strategy]
    data = {}
    if c.get("target_cpa") is not None:
        if strategy not in {"MAXIMIZE_CONVERSIONS", "TARGET_CPA"}:
            raise ToolError("CPA is incompatible with the selected strategy.")
        data["target_cpa_micros"] = money(b, c, "target_cpa")
    if c.get("target_roas") is not None:
        if strategy not in {"MAXIMIZE_CONVERSION_VALUE", "TARGET_ROAS"}:
            raise ToolError("ROAS is incompatible with the selected strategy.")
        data["target_roas"] = ratio(c["target_roas"])
    if c.get("cpc_ceiling") is not None:
        if strategy != "MAXIMIZE_CLICKS":
            raise ToolError(
                "This campaign CPC ceiling is supported only for Maximize Clicks."
            )
        data["cpc_bid_ceiling_micros"] = money(b, c, "cpc_ceiling")
    if (
        strategy == "TARGET_CPA"
        and "target_cpa_micros" not in data
        or strategy == "TARGET_ROAS"
        and "target_roas" not in data
    ):
        raise ToolError("A target is required for the selected strategy.")
    actual = "TARGET_SPEND" if strategy == "MAXIMIZE_CLICKS" else strategy
    expected = {"bidding_strategy_type": actual, "bidding_strategy": ""}
    for path in (
        "maximize_conversions.target_cpa_micros",
        "maximize_conversion_value.target_roas",
        "target_cpa.target_cpa_micros",
        "target_roas.target_roas",
        "target_spend.cpc_bid_ceiling_micros",
    ):
        expected[path] = (
            data.get(path.split(".", 1)[1], 0)
            if path.startswith(field + ".")
            else 0
        )
    return field, data, expected


def build(b, c):
    action = c["operation"]
    if action == "portfolio_targets":
        portfolio = b.read(
            "bidding_strategy", c["bidding_strategy_id"], existing=True
        )
        b.affected(
            "campaign",
            f"campaign.bidding_strategy = '{portfolio['resource_name']}' AND campaign.status != REMOVED",
        )
        after = {}
        current = portfolio["type"]
        if c.get("target_cpa") is not None:
            prefix = {
                "TARGET_CPA": "target_cpa",
                "MAXIMIZE_CONVERSIONS": "maximize_conversions",
            }.get(current)
            if not prefix:
                raise ToolError(
                    "CPA is incompatible with this portfolio strategy."
                )
            after[prefix + ".target_cpa_micros"] = money(b, c, "target_cpa")
        if c.get("target_roas") is not None:
            prefix = {
                "TARGET_ROAS": "target_roas",
                "MAXIMIZE_CONVERSION_VALUE": "maximize_conversion_value",
            }.get(current)
            if not prefix:
                raise ToolError(
                    "ROAS is incompatible with this portfolio strategy."
                )
            after[prefix + ".target_roas"] = ratio(c["target_roas"])
        if not after:
            raise ToolError("Supply an explicit portfolio target change.")
        b.emit(
            "bidding_strategy",
            "update",
            portfolio["resource_name"],
            after,
            portfolio,
        )
        return
    camp = b.campaign(c["campaign_id"], existing=action == "campaign_bidding")
    if action == "campaign_bidding":
        b.intent("campaign_bidding", camp["resource_name"])
        if camp["bidding_strategy"]:
            if not c["detach_portfolio"]:
                raise ToolError(
                    "This campaign uses a portfolio. Use a portfolio-target plan or explicitly detach it."
                )
            b.affected(
                "campaign",
                f"campaign.bidding_strategy = '{camp['bidding_strategy']}' AND campaign.status != REMOVED",
            )
        path, data, expected = scheme(b, c, camp["advertising_channel_type"])
        if not data:
            leaf = {
                "manual_cpc": "enhanced_cpc_enabled",
                "target_spend": "cpc_bid_ceiling_micros",
                "maximize_conversions": "target_cpa_micros",
                "maximize_conversion_value": "target_roas",
            }[path]
            data = {leaf: False if path == "manual_cpc" else 0}
        after = (
            {"bidding_strategy": ""} if camp["bidding_strategy"] else {}
        ) | (
            {path + "." + key: value for key, value in data.items()}
            if data
            else {path: {}}
        )
        b.emit(
            "campaign",
            "update",
            camp["resource_name"],
            after,
            camp,
            expected=expected,
        )
        return
    if camp["advertising_channel_type"] != "SEARCH":
        raise ToolError(
            "These ad-group and keyword operations require a Search campaign."
        )
    if action == "ad_group_create":
        after = {
            "campaign": camp["resource_name"],
            "name": text(c["name"]),
            "status": "PAUSED",
            "type": "SEARCH_STANDARD",
        }
        if c.get("cpc_bid") is not None:
            manual(camp)
            after["cpc_bid_micros"] = money(b, c, "cpc_bid")
        resource = b.reserve("ad_group", c["alias"])
        b.emit("ad_group", "create", resource, after, alias=c["alias"])
        return
    group = b.group(c["ad_group_id"], camp)
    b.read("ad_group", group["resource_name"], existing=True)
    if action == "keyword_bid":
        manual(camp)
        resource = f"customers/{b.customer}/adGroupCriteria/{group['resource_name'].rsplit('/',1)[1]}~{c['criterion_id']}"
        keyword = b.read("ad_group_criterion", resource, existing=True)
        if (
            keyword["ad_group"] != group["resource_name"]
            or keyword["type"] != "KEYWORD"
            or keyword["negative"]
        ):
            raise ToolError("Select an existing positive Search keyword.")
        b.emit(
            "ad_group_criterion",
            "update",
            resource,
            {"cpc_bid_micros": money(b, c, "cpc_bid")},
            keyword,
        )
        return
    after = {
        key: text(c[key]) if key == "name" else c[key]
        for key in ("name", "status")
        if c.get(key) is not None
    }
    if c.get("cpc_bid") is not None:
        manual(camp)
        after["cpc_bid_micros"] = money(b, c, "cpc_bid")
    effective = {}
    for target, clear, eligible, path in (
        (
            "target_cpa",
            "clear_target_cpa",
            {"TARGET_CPA", "MAXIMIZE_CONVERSIONS"},
            "target_cpa_micros",
        ),
        (
            "target_roas",
            "clear_target_roas",
            {"TARGET_ROAS", "MAXIMIZE_CONVERSION_VALUE"},
            "target_roas",
        ),
    ):
        if c.get(target) is not None or c[clear]:
            if (
                camp["bidding_strategy_type"] not in eligible
                or c.get(target) is not None
                and c[clear]
            ):
                raise ToolError(
                    "The requested target override would be ignored or is conflicting."
                )
            strategy = camp["bidding_strategy_type"]
            parent = (
                b.read("bidding_strategy", camp["bidding_strategy"])
                if camp["bidding_strategy"]
                else camp
            )
            prefix = {
                "TARGET_CPA": "target_cpa",
                "MAXIMIZE_CONVERSIONS": "maximize_conversions",
                "TARGET_ROAS": "target_roas",
                "MAXIMIZE_CONVERSION_VALUE": "maximize_conversion_value",
            }[strategy]
            inherited = parent[prefix + "." + path]
            if inherited <= 0:
                raise ToolError(
                    "Ad-group overrides require an effective campaign or portfolio target; this override would be ignored."
                )
            if c[clear] and any(
                meta["kind"] == "bidding_strategy"
                and meta["resource"] == camp["bidding_strategy"]
                for meta in b.metadata
            ):
                raise ToolError(
                    "A portfolio target change and inherited-target clear require separate previews."
                )
            after[path] = (
                None
                if c[clear]
                else (
                    money(b, c, target)
                    if target == "target_cpa"
                    else ratio(c[target])
                )
            )
            effective_path = "effective_" + path
            source_path = (
                "effective_target_cpa_source"
                if target == "target_cpa"
                else "effective_target_roas_source"
            )
            effective.update(
                {
                    effective_path: inherited if c[clear] else after[path],
                    source_path: (
                        "CAMPAIGN_BIDDING_STRATEGY" if c[clear] else "AD_GROUP"
                    ),
                }
            )
    if not after:
        raise ToolError("Supply an explicit ad-group change.")
    expected = {
        path: 0 if value is None else value for path, value in after.items()
    } | effective
    if effective:
        b.current["effective_bidding"] = {
            "before": {key: group[key] for key in effective},
            "after": effective,
        }
    b.emit(
        "ad_group",
        "update",
        group["resource_name"],
        after,
        group,
        expected=expected,
    )

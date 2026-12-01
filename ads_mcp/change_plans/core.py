"""Cached live reads, resource ownership, deterministic typed protobuf plans."""

import copy
import enum
import hashlib
import json
import re
from collections.abc import Mapping, Sequence

from fastmcp.exceptions import ToolError

from ads_mcp.management_state import amount_micros
from ads_mcp.tools import negatives as n

PATHS = {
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
    "ad_group_ad": "adGroupAds",
    "campaign_asset": "campaignAssets",
    "ad_group_asset": "adGroupAssets",
    "customer_asset": "customerAssets",
    "asset_group_asset": "assetGroupAssets",
    "campaign_shared_set": "campaignSharedSets",
    "shared_criterion": "sharedCriteria",
    "asset_group_listing_group_filter": "assetGroupListingGroupFilters",
    "geo_target_constant": "geoTargetConstants",
    "language_constant": "languageConstants",
}
FIELDS = {
    "campaign": [
        "id",
        "name",
        "status",
        "advertising_channel_type",
        "campaign_budget",
        "bidding_strategy_type",
        "bidding_strategy",
        "maximize_conversions.target_cpa_micros",
        "maximize_conversion_value.target_roas",
        "target_cpa.target_cpa_micros",
        "target_roas.target_roas",
        "target_spend.cpc_bid_ceiling_micros",
        "network_settings.target_google_search",
        "network_settings.target_search_network",
        "network_settings.target_content_network",
        "network_settings.target_partner_search_network",
        "geo_target_type_setting.positive_geo_target_type",
        "geo_target_type_setting.negative_geo_target_type",
        "start_date_time",
        "end_date_time",
        "contains_eu_political_advertising",
        "brand_guidelines_enabled",
        "shopping_setting.merchant_id",
        "shopping_setting.feed_label",
        "listing_type",
    ],
    "campaign_budget": [
        "id",
        "name",
        "status",
        "period",
        "amount_micros",
        "total_amount_micros",
        "explicitly_shared",
    ],
    "ad_group": [
        "id",
        "name",
        "status",
        "campaign",
        "type",
        "cpc_bid_micros",
        "target_cpa_micros",
        "target_roas",
        "effective_target_cpa_micros",
        "effective_target_cpa_source",
        "effective_target_roas",
        "effective_target_roas_source",
    ],
    "campaign_criterion": [
        "criterion_id",
        "campaign",
        "type",
        "negative",
        "status",
        "keyword.text",
        "keyword.match_type",
        "location.geo_target_constant",
        "language.language_constant",
        "ad_schedule.day_of_week",
        "ad_schedule.start_hour",
        "ad_schedule.start_minute",
        "ad_schedule.end_hour",
        "ad_schedule.end_minute",
        "device.type",
        "bid_modifier",
    ],
    "ad_group_criterion": [
        "criterion_id",
        "ad_group",
        "type",
        "negative",
        "status",
        "keyword.text",
        "keyword.match_type",
        "cpc_bid_micros",
    ],
    "bidding_strategy": [
        "id",
        "name",
        "status",
        "type",
        "target_cpa.target_cpa_micros",
        "target_roas.target_roas",
        "maximize_conversions.target_cpa_micros",
        "maximize_conversion_value.target_roas",
    ],
}


def canonical(value):
    if isinstance(value, enum.Enum):
        return value.name
    if hasattr(value, "_meta"):
        if type(value).__name__ == "AdTextAsset":
            return {
                name: canonical(getattr(value, name))
                for name in ("text", "pinned_field")
            }
        return {
            name: canonical(getattr(value, name)) for name in value._meta.fields
        }
    if isinstance(value, Mapping):
        return {key: canonical(val) for key, val in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [canonical(v) for v in value]
    return value


def field(obj, path):
    for part in path.split("."):
        obj = getattr(obj, "type_" if part == "type" else part)
    return canonical(obj)


def matches(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and matches(actual[key], value)
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(matches(a, e) for a, e in zip(actual, expected))
        )
    return actual == expected


def values(flat):
    """Convert internally selected field paths to a nested protobuf dictionary."""
    result = {}
    for path, value in flat.items():
        current = result
        bits = path.split(".")
        for bit in bits[:-1]:
            current = current.setdefault(bit, {})
        current[bits[-1]] = value
    return result


class Reader:
    def __init__(self, client, customer, manager):
        self.client, self.customer, self.manager = client, customer, manager
        self.snapshots = {}
        self.cache = {}
        hierarchy = n._rows(
            client,
            manager,
            f"SELECT customer_client.id, customer_client.level, customer_client.manager, customer_client.status FROM customer_client WHERE customer_client.id = {customer}",
        )
        if not any(
            str(r.customer_client.id) == customer
            and r.customer_client.level > 0
            and not r.customer_client.manager
            and r.customer_client.status.name == "ENABLED"
            for r in hierarchy
        ):
            raise ToolError(
                "Select an active client under the connected manager."
            )
        rows = n._rows(
            client,
            customer,
            "SELECT customer.id, customer.descriptive_name, customer.currency_code, customer.time_zone, customer.status, customer.manager FROM customer LIMIT 1",
        )
        if len(rows) != 1:
            raise ToolError("The client account was not found.")
        a = rows[0].customer
        if str(a.id) != customer or a.manager or a.status.name != "ENABLED":
            raise ToolError("The client account is not enabled.")
        self.account = {
            "customer_id": customer,
            "account_name": a.descriptive_name,
            "currency_code": a.currency_code,
            "time_zone": a.time_zone,
        }
        self.snapshots["account"] = self.account

    def query(self, kind, condition):
        key = kind + ":" + condition
        if key in self.cache:
            return copy.deepcopy(self.cache[key])
        selected = ["resource_name"] + FIELDS[kind]
        query = f"SELECT {','.join(kind+'.'+name for name in selected)} FROM {kind} WHERE {condition}"
        rows = n._rows(self.client, self.customer, query)
        result = [
            {name: field(getattr(row, kind), name) for name in selected}
            for row in rows
        ]
        result.sort(key=lambda row: row["resource_name"])
        self.snapshots[key] = {
            "count": len(result),
            "sha256": hashlib.sha256(
                json.dumps(
                    result,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode()
            ).hexdigest(),
        }
        self.cache[key] = result
        return copy.deepcopy(result)

    def get(self, kind, resource, absent=False):
        rows = self.query(kind, f"{kind}.resource_name = '{resource}'")
        if not rows and absent:
            return None
        if len(rows) != 1 or rows[0]["resource_name"] != resource:
            raise ToolError(f"The selected {kind} was not found unambiguously.")
        if rows[0].get("status") == "REMOVED" and not absent:
            raise ToolError(f"The selected {kind} is removed.")
        return rows[0]


class Builder:
    def __init__(self, client, customer, manager):
        self.client, self.customer, self.manager = client, customer, manager
        self.reader = Reader(client, customer, manager)
        self.operations, self.metadata, self.items = [], [], []
        self.aliases, self.virtual, self.touched = {}, {}, set()
        self.next_temp = -1
        self.current = None
        self.requirements = set()
        self.scope_checks = set()
        self.lists_to_remove = set()
        self.inventory_checks = set()
        self.logical_intents = set()
        self.group_modes = {}
        self.brand_checks = set()

    def intent(self, *identity):
        if identity in self.logical_intents:
            raise ToolError(
                "Conflicting or duplicate logical changes require a separate preview."
            )
        self.logical_intents.add(identity)

    def resource(self, kind, ident):
        if ident.startswith("@"):
            alias = ident[1:]
            if alias not in self.aliases or self.aliases[alias][0] != kind:
                raise ToolError(
                    f"Unknown or wrong-type alias {ident} for {kind}."
                )
            return self.aliases[alias][1]
        return (
            f"customers/{self.customer}/{PATHS[kind]}/{n._id(ident,kind+'_id')}"
        )

    def reserve(self, kind, alias=None, owner=None):
        ident = self.next_temp
        self.next_temp -= 1
        suffix = f"{owner}~{ident}" if owner else str(ident)
        resource = f"customers/{self.customer}/{PATHS[kind]}/{suffix}"
        if alias:
            if alias in self.aliases:
                raise ToolError("Every new-resource alias must be unique.")
            self.aliases[alias] = (kind, resource)
        return resource

    def read(self, kind, ident, existing=False):
        resource = (
            ident
            if ident.startswith("customers/")
            else self.resource(kind, ident)
        )
        if not resource.startswith(f"customers/{self.customer}/{PATHS[kind]}/"):
            raise ToolError(
                "A resource belongs to a different account or type."
            )
        if resource in self.virtual:
            if existing:
                raise ToolError(
                    "Creating and editing/activating the same resource requires a separate approved preview."
                )
            return copy.deepcopy(self.virtual[resource])
        return self.reader.get(kind, resource)

    def campaign(self, ident, channels=None, existing=False):
        row = self.read("campaign", ident, existing=existing)
        if row["status"] not in {"ENABLED", "PAUSED"} or (
            channels and row["advertising_channel_type"] not in channels
        ):
            raise ToolError("The campaign is not eligible for this operation.")
        return row

    def group(self, ident, campaign):
        row = self.read("ad_group", ident)
        if row["campaign"] != campaign["resource_name"] or row[
            "status"
        ] not in {"ENABLED", "PAUSED"}:
            raise ToolError(
                "The ad group is not active in the selected campaign."
            )
        return row

    def begin(self, change):
        self.current = {
            "operation": change["operation"],
            "alias": change.get("alias"),
            "changes": [],
            "affected": [],
        }
        self.items.append(self.current)

    def affected(self, kind, condition):
        if any(resource in condition for resource in self.virtual):
            return []
        rows = self.reader.query(kind, condition)
        for row in rows:
            campaign = row.get("campaign")
            if row.get("ad_group"):
                parent = self.read("ad_group", row["ad_group"])
                row.update(
                    ad_group_name=parent["name"], ad_group_id=str(parent["id"])
                )
                campaign = parent["campaign"]
            if row.get("asset_group"):
                parent = self.read("asset_group", row["asset_group"])
                row.update(
                    asset_group_name=parent["name"],
                    asset_group_id=str(parent["id"]),
                )
                campaign = parent["campaign"]
            if campaign:
                parent = self.read("campaign", campaign)
                row.update(
                    campaign_name=parent["name"],
                    campaign_id=str(parent["id"]),
                    campaign_status=parent["status"],
                )
            if kind == "customer_asset":
                row["account_name"] = self.reader.account["account_name"]
        self.current["affected"].extend(rows)
        return rows

    def emit(
        self,
        kind,
        verb,
        resource,
        after=None,
        before=None,
        alias=None,
        named=True,
        expected=None,
    ):
        after = after or {}
        if verb == "update":
            for path in after:
                for touched_resource, touched in self.touched:
                    if resource == touched_resource and (
                        touched == "*"
                        or path == touched
                        or path.startswith(touched + ".")
                        or touched.startswith(path + ".")
                    ):
                        raise ToolError(
                            "Conflicting or duplicate changes target the same resource field."
                        )
                self.touched.add((resource, path))
        elif (resource, "*") in self.touched or any(
            r == resource for r, p in self.touched
        ):
            raise ToolError(
                "Conflicting creates/removes target the same resource."
            )
        else:
            self.touched.add((resource, "*"))
        mutation = self.client.get_type("MutateOperation")
        op = getattr(mutation, kind + "_operation")
        if verb == "remove":
            op.remove = resource
            wire_expected = {}
        else:
            data = values(after)
            if verb == "update" or named:
                data["resource_name"] = resource
            setattr(op, verb, data)
            wire_expected = {
                name: field(getattr(op, verb), name) for name in after
            }
            if verb == "update":
                op.update_mask.paths.extend(sorted(after))
        comparison = wire_expected if expected is None else expected
        unchanged = verb == "update" and all(
            matches((before or {}).get(k), v) for k, v in comparison.items()
        )
        self.current["changes"].append(
            {
                "resource_type": kind,
                "resource_name": resource,
                "operation": verb,
                "before": before,
                "after": after if verb != "remove" else None,
                "unchanged": unchanged,
            }
        )
        if unchanged:
            return
        if len(self.operations) >= 100:
            raise ToolError(
                "A plan may contain at most 100 generated Google Ads mutations."
            )
        if verb == "create":
            self.virtual[resource] = {
                "resource_name": resource,
                **{name: field(op.create, name) for name in FIELDS[kind]},
            }
        self.operations.append(mutation)
        self.metadata.append(
            {
                "kind": kind,
                "verb": verb,
                "resource": resource,
                "expected": wire_expected if expected is None else expected,
                "alias": alias,
                "item": len(self.items) - 1,
            }
        )

    def view(self):
        return {
            "account": self.reader.account,
            "items": self.items,
            "snapshots": self.reader.snapshots,
            "operation_count": len(self.operations),
        }


def order_changes(changes):
    aliases = {}

    def declarations(value):
        result = []
        if isinstance(value, dict):
            if isinstance(value.get("alias"), str):
                result.append(value["alias"])
            for key, child in value.items():
                if key != "alias":
                    result.extend(declarations(child))
        elif isinstance(value, list):
            for child in value:
                result.extend(declarations(child))
        return result

    for i, c in enumerate(changes):
        for alias in declarations(c):
            if alias in aliases:
                raise ToolError("New resource aliases must be unique.")
            aliases[alias] = i

    def references(value, is_ref=False):
        if is_ref and isinstance(value, str) and value.startswith("@"):
            return {value[1:]}
        if isinstance(value, dict):
            return (
                set().union(
                    *(
                        references(v, k.endswith("_id"))
                        for k, v in value.items()
                    )
                )
                if value
                else set()
            )
        if isinstance(value, list):
            return (
                set().union(*(references(v, is_ref) for v in value))
                if value
                else set()
            )
        return set()

    pending = {
        i: references({k: v for k, v in c.items() if k != "alias"})
        for i, c in enumerate(changes)
    }
    if any(ref not in aliases for refs in pending.values() for ref in refs):
        raise ToolError("A change refers to an undefined plan-local alias.")
    result, done = [], set()
    while pending:
        ready = [
            i
            for i, refs in pending.items()
            if all(aliases[ref] in done for ref in refs)
        ]
        if not ready:
            raise ToolError("Plan-local resource dependencies contain a cycle.")
        for i in ready:
            result.append(changes[i])
            done.add(i)
            del pending[i]
    return result


def core_change(b, c):
    action = c["operation"]
    camp = b.campaign(
        c["campaign_id"], existing=action in {"campaign_status", "daily_budget"}
    )
    if action == "campaign_status":
        budget = b.read("campaign_budget", camp["campaign_budget"])
        b.affected(
            "campaign",
            f"campaign.campaign_budget = '{budget['resource_name']}' AND campaign.status != REMOVED",
        )
        b.emit(
            "campaign",
            "update",
            camp["resource_name"],
            {"status": c["status"]},
            camp,
        )
    elif action == "daily_budget":
        budget = b.read("campaign_budget", camp["campaign_budget"])
        if (
            c["currency_code"] != b.reader.account["currency_code"]
            or budget["period"] != "DAILY"
            or budget["total_amount_micros"]
        ):
            raise ToolError(
                "Select a DAILY budget and the exact account currency."
            )
        b.affected(
            "campaign",
            f"campaign.campaign_budget = '{budget['resource_name']}' AND campaign.status != REMOVED",
        )
        b.emit(
            "campaign_budget",
            "update",
            budget["resource_name"],
            {"amount_micros": amount_micros(c["amount"])},
            budget,
        )
    else:
        group = (
            b.group(c["ad_group_id"], camp) if c.get("ad_group_id") else None
        )
        negative = c.get("negative", False)
        if (group and camp["advertising_channel_type"] != "SEARCH") or (
            not group
            and (
                not negative
                or camp["advertising_channel_type"]
                not in {"SEARCH", "SHOPPING", "PERFORMANCE_MAX"}
            )
        ):
            raise ToolError(
                "Keywords require a supported Search ad group or direct campaign negative."
            )
        kind = "ad_group_criterion" if group else "campaign_criterion"
        owner = group or camp
        parent = "ad_group" if group else "campaign"
        if action == "keyword_add":
            normalized, _ = n._keywords(c["keywords"])
            found = b.affected(
                kind,
                f"{kind}.{parent} = '{owner['resource_name']}' AND {kind}.status != REMOVED",
            )
            present = {
                n._keyword_key(
                    {
                        "text": r["keyword.text"],
                        "match_type": r["keyword.match_type"],
                    }
                )
                for r in found
                if r["type"] == "KEYWORD" and r["negative"] == negative
            }
            for word in normalized:
                if n._keyword_key(word) in present:
                    continue
                resource = b.reserve(
                    kind, owner=owner["resource_name"].rsplit("/", 1)[1]
                )
                after = {
                    parent: owner["resource_name"],
                    "negative": negative,
                    "keyword.text": word["text"],
                    "keyword.match_type": word["match_type"],
                }
                if group and not negative:
                    after["status"] = c["status"]
                b.emit(kind, "create", resource, after, named=True)
        else:
            resource = f"customers/{b.customer}/{PATHS[kind]}/{owner['resource_name'].rsplit('/',1)[1]}~{c['criterion_id']}"
            keyword = b.read(kind, resource, existing=True)
            if keyword["type"] != "KEYWORD" or keyword["negative"] != negative:
                raise ToolError(
                    "The selected criterion is not the requested positive/negative keyword."
                )
            if action == "keyword_status":
                b.emit(
                    kind, "update", resource, {"status": c["status"]}, keyword
                )
            else:
                b.emit(kind, "remove", resource, before=keyword)

"""Allowed creative edits and association changes with complete shared impact."""

from urllib.parse import urlsplit

from fastmcp.exceptions import ToolError

from ads_mcp.change_plans.bidding import text
from ads_mcp.change_plans.core import FIELDS

AD_FIELDS = [
    "id",
    "type",
    "name",
    "final_urls",
    "final_mobile_urls",
    "responsive_search_ad.headlines",
    "responsive_search_ad.descriptions",
    "responsive_search_ad.path1",
    "responsive_search_ad.path2",
    "added_by_google_ads",
]
FIELDS.update(
    {
        "ad": AD_FIELDS,
        "ad_group_ad": ["ad_group", "status"] + ["ad." + f for f in AD_FIELDS],
        "asset": [
            "id",
            "name",
            "type",
            "source",
            "final_urls",
            "text_asset.text",
            "sitelink_asset.link_text",
            "sitelink_asset.description1",
            "sitelink_asset.description2",
            "callout_asset.callout_text",
        ],
        "asset_group": [
            "id",
            "campaign",
            "name",
            "status",
            "final_urls",
            "final_mobile_urls",
        ],
        "campaign_asset": [
            "campaign",
            "asset",
            "field_type",
            "status",
            "source",
        ],
        "ad_group_asset": [
            "ad_group",
            "asset",
            "field_type",
            "status",
            "source",
        ],
        "customer_asset": ["asset", "field_type", "status", "source"],
        "asset_group_asset": [
            "asset_group",
            "asset",
            "field_type",
            "status",
            "source",
        ],
    }
)


def urls(values, required=False):
    if (
        not isinstance(values, list)
        or required
        and not values
        or len(values) > 10
    ):
        raise ToolError(
            "Supply the final URL list explicitly, with at most ten entries."
        )
    for value in values:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"https", "http"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or any(ord(c) < 33 for c in value)
        ):
            raise ToolError(
                "URLs must be complete HTTP(S) URLs without embedded credentials or controls."
            )
    return values


def rsa(c, existing=None):
    after = {}
    for key, low, high, limit, prefix in (
        ("headlines", 3, 15, 30, "HEADLINE_"),
        ("descriptions", 2, 4, 90, "DESCRIPTION_"),
    ):
        value = c.get(key)
        if value is None:
            if existing is None:
                raise ToolError("A complete responsive search ad is required.")
            continue
        if not low <= len(value) <= high:
            raise ToolError(f"{key} requires {low} to {high} entries.")
        normalized = []
        for entry in value:
            item = {"text": text(entry["text"], limit)}
            if entry.get("pinned_field"):
                if not entry["pinned_field"].startswith(prefix):
                    raise ToolError(
                        "The pinned position is incompatible with this text field."
                    )
                item["pinned_field"] = entry["pinned_field"]
            normalized.append(item)
        if len({item["text"].casefold() for item in normalized}) != len(
            normalized
        ):
            raise ToolError("Ad text entries must be distinct.")
        after["responsive_search_ad." + key] = normalized
    for key in ("final_urls", "final_mobile_urls"):
        if c.get(key) is not None:
            after[key] = urls(c[key], required=key == "final_urls")
    for key in ("path1", "path2"):
        if c.get(key) is not None:
            if len(c[key]) > 15 or any(ord(x) < 32 for x in c[key]):
                raise ToolError(
                    "Display paths must fit 15 characters without controls."
                )
            after["responsive_search_ad." + key] = c[key]
    if not after:
        raise ToolError("Supply an explicit responsive search ad change.")
    return after


def asset_values(c, kind, create=False):
    after = {}
    if c.get("name") is not None:
        after["name"] = text(c["name"])
    if kind == "TEXT":
        if not create:
            raise ToolError(
                "Text assets are immutable. Create a replacement and approve explicit association changes."
            )
        after["text_asset.text"] = text(c.get("text"), 90)
        if any(
            c.get(k) is not None
            for k in ("link_text", "description1", "description2", "final_urls")
        ):
            raise ToolError("Those fields are not text-asset fields.")
    elif kind == "CALLOUT":
        if create or c.get("text") is not None:
            after["callout_asset.callout_text"] = text(c.get("text"), 25)
        if any(
            c.get(k) is not None
            for k in ("link_text", "description1", "description2", "final_urls")
        ):
            raise ToolError("Those fields are not callout-asset fields.")
    elif kind == "SITELINK":
        if c.get("text") is not None:
            raise ToolError("Use link_text for a sitelink.")
        if create or c.get("link_text") is not None:
            after["sitelink_asset.link_text"] = text(c.get("link_text"), 25)
        for key in ("description1", "description2"):
            if c.get(key) is not None:
                after["sitelink_asset." + key] = text(c[key], 35)
        if create or c.get("final_urls") is not None:
            after["final_urls"] = urls(c.get("final_urls"), required=True)
    else:
        raise ToolError(
            "Only explicit sitelink/callout edits and new text assets are supported."
        )
    if not after:
        raise ToolError("Supply an explicit asset change.")
    return after


def advertiser(asset, b):
    if (
        asset["resource_name"] not in b.virtual
        and asset["source"] != "ADVERTISER"
    ):
        raise ToolError(
            "Select an advertiser-owned asset; system-generated assets are not editable."
        )


def asset_impact(b, asset):
    for kind in (
        "customer_asset",
        "campaign_asset",
        "ad_group_asset",
        "asset_group_asset",
    ):
        b.affected(
            kind, f"{kind}.asset = '{asset}' AND {kind}.status != REMOVED"
        )


def asset_group(b, ident, camp, existing=False):
    row = b.read("asset_group", ident, existing=existing)
    if row["campaign"] != camp["resource_name"] or row["status"] not in {
        "ENABLED",
        "PAUSED",
    }:
        raise ToolError(
            "Select an active asset group in the selected campaign."
        )
    return row


def binding(b, c, camp=None):
    camp = camp or b.campaign(c["campaign_id"])
    level = c["level"]
    if level == "campaign":
        owner = camp
    elif level == "ad_group":
        owner = b.group(c.get("ad_group_id") or "", camp)
    else:
        if camp["advertising_channel_type"] != "PERFORMANCE_MAX":
            raise ToolError("Asset groups require Performance Max.")
        owner = asset_group(b, c.get("asset_group_id") or "", camp)
    asset = b.read("asset", c["asset_id"])
    advertiser(asset, b)
    field = c["field_type"]
    expected_type = (
        "SITELINK"
        if field == "SITELINK"
        else (
            "CALLOUT"
            if field == "CALLOUT"
            else (
                "YOUTUBE_VIDEO"
                if field == "YOUTUBE_VIDEO"
                else (
                    "TEXT"
                    if field
                    in {
                        "HEADLINE",
                        "LONG_HEADLINE",
                        "DESCRIPTION",
                        "BUSINESS_NAME",
                    }
                    else "IMAGE"
                )
            )
        )
    )
    if asset["type"] != expected_type:
        raise ToolError(
            "The selected asset type does not match its association field."
        )
    if level in {"campaign", "ad_group"} and field not in {
        "SITELINK",
        "CALLOUT",
        "BUSINESS_NAME",
        "LOGO",
        "LANDSCAPE_LOGO",
    }:
        raise ToolError(
            "That creative field requires a Performance Max asset-group association."
        )
    if level == "ad_group" and field not in {"SITELINK", "CALLOUT"}:
        raise ToolError(
            "This release supports sitelink/callout ad-group associations."
        )
    if level == "asset_group" and field in {"SITELINK", "CALLOUT"}:
        raise ToolError(
            "Use campaign/ad-group associations for sitelinks and callouts."
        )
    if (
        level == "asset_group"
        and camp["brand_guidelines_enabled"]
        and field in {"BUSINESS_NAME", "LOGO", "LANDSCAPE_LOGO"}
    ):
        raise ToolError(
            "With brand guidelines, business-name/logo assets belong at campaign level."
        )
    kind = level + "_asset"
    b.intent(kind, owner["resource_name"], asset["resource_name"], field)
    found = b.affected(
        kind,
        f"{kind}.{level} = '{owner['resource_name']}' AND {kind}.asset = '{asset['resource_name']}' AND {kind}.field_type = {field} AND {kind}.status != REMOVED",
    )
    if len(found) > 1:
        raise ToolError("The asset association is ambiguous.")
    if c["operation"] == "asset_unlink":
        if found:
            b.emit(kind, "remove", found[0]["resource_name"], before=found[0])
    elif not found:
        resource = b.reserve(kind)
        b.emit(
            kind,
            "create",
            resource,
            {
                level: owner["resource_name"],
                "asset": asset["resource_name"],
                "field_type": field,
            },
            named=False,
        )
    if level == "asset_group":
        b.requirements.add((camp["resource_name"], owner["resource_name"]))
    if (
        level == "campaign"
        and camp["advertising_channel_type"] == "PERFORMANCE_MAX"
        and field in {"BUSINESS_NAME", "LOGO", "LANDSCAPE_LOGO"}
    ):
        b.brand_checks.add(camp["resource_name"])


def active_links(b, kind, parent, resource):
    current = (
        b.reader.query(
            kind, f"{kind}.{parent} = '{resource}' AND {kind}.status != REMOVED"
        )
        if resource not in b.virtual
        else []
    )
    links = {row["resource_name"]: row for row in current}
    for meta in b.metadata:
        if meta["kind"] == kind:
            if meta["verb"] == "remove":
                links.pop(meta["resource"], None)
            elif meta["expected"].get(parent) == resource:
                links[meta["resource"]] = meta["expected"]
    return list(links.values())


def validate_final(b):
    for camp_resource, group_resource in b.requirements:
        camp = b.read("campaign", camp_resource)
        group = b.read("asset_group", group_resource)
        for meta in b.metadata:
            if (
                meta["kind"] == "asset_group"
                and meta["verb"] == "update"
                and meta["resource"] == group_resource
            ):
                group.update(meta["expected"])
        links = active_links(
            b, "asset_group_asset", "asset_group", group_resource
        )
        fields = {}
        for link in links:
            fields.setdefault(link["field_type"], set()).add(link["asset"])
        retail = bool(camp["shopping_setting.merchant_id"])
        if retail:
            b.inventory_checks.add(group_resource)
        mode = b.group_modes.get(group_resource)
        if mode == "FEED_ONLY" and links:
            raise ToolError(
                "FEED_ONLY requires removal of all custom asset associations."
            )
        if mode == "CUSTOM" or links or not retail:
            minima = {
                "HEADLINE": 3,
                "LONG_HEADLINE": 1,
                "DESCRIPTION": 2,
                "MARKETING_IMAGE": 1,
                "SQUARE_MARKETING_IMAGE": 1,
            }
            if not camp["brand_guidelines_enabled"]:
                minima |= {"BUSINESS_NAME": 1, "LOGO": 1}
            if not group["final_urls"] or any(
                len(fields.get(field, set())) < count
                for field, count in minima.items()
            ):
                raise ToolError(
                    "A custom Performance Max group requires final URLs and a complete headline, description, image and brand asset pack in one plan."
                )
        b.brand_checks.add(camp_resource)
    for camp_resource in b.brand_checks:
        camp = b.read("campaign", camp_resource)
        if camp["brand_guidelines_enabled"]:
            brand = active_links(b, "campaign_asset", "campaign", camp_resource)
            if sum(
                link["field_type"] == "BUSINESS_NAME" for link in brand
            ) != 1 or not any(link["field_type"] == "LOGO" for link in brand):
                raise ToolError(
                    "Brand guidelines require exactly one campaign business-name asset and at least one campaign logo."
                )


def build(b, c):
    action = c["operation"]
    if action in {"asset_create", "asset_update"}:
        if action == "asset_create":
            after = asset_values(c, c["asset_type"], create=True)
            resource = b.reserve("asset", c["alias"])
            b.emit(
                "asset",
                "create",
                resource,
                after,
                alias=c["alias"],
                expected=after,
            )
            # Asset.type is output-only and inferred from its content.
            b.virtual[resource]["type"] = c["asset_type"]
        else:
            asset = b.read("asset", c["asset_id"], existing=True)
            advertiser(asset, b)
            asset_impact(b, asset["resource_name"])
            b.emit(
                "asset",
                "update",
                asset["resource_name"],
                asset_values(c, asset["type"]),
                asset,
            )
        return
    if action in {"asset_link", "asset_unlink"}:
        binding(b, c)
        return
    camp = b.campaign(c["campaign_id"])
    if action in {"rsa_create", "rsa_update", "ad_status"}:
        group = b.group(c["ad_group_id"], camp)
        if action == "rsa_create":
            if camp["advertising_channel_type"] != "SEARCH":
                raise ToolError(
                    "Responsive search ads require Search ad groups."
                )
            after = {"ad_group": group["resource_name"], "status": "PAUSED"} | {
                "ad." + key: value for key, value in rsa(c).items()
            }
            resource = b.reserve("ad_group_ad", c["alias"])
            b.emit(
                "ad_group_ad",
                "create",
                resource,
                after,
                alias=c["alias"],
                named=False,
            )
        else:
            resource = f"customers/{b.customer}/adGroupAds/{group['resource_name'].rsplit('/',1)[1]}~{c['ad_id']}"
            association = b.read("ad_group_ad", resource, existing=True)
            if (
                association["ad_group"] != group["resource_name"]
                or str(association["ad.id"]) != c["ad_id"]
            ):
                raise ToolError("The ad is not in the selected ad group.")
            if action == "ad_status":
                b.emit(
                    "ad_group_ad",
                    "update",
                    resource,
                    {"status": c["status"]},
                    association,
                )
            else:
                ad = b.read("ad", c["ad_id"], existing=True)
                if (
                    ad["type"] != "RESPONSIVE_SEARCH_AD"
                    or ad["added_by_google_ads"]
                ):
                    raise ToolError(
                        "Select an advertiser-owned responsive search ad."
                    )
                b.affected(
                    "ad_group_ad",
                    f"ad_group_ad.ad.id = {c['ad_id']} AND ad_group_ad.status != REMOVED",
                )
                b.emit("ad", "update", ad["resource_name"], rsa(c, ad), ad)
        return
    if camp["advertising_channel_type"] != "PERFORMANCE_MAX":
        raise ToolError("Asset-group management requires Performance Max.")
    if action == "asset_group_create":
        resource = b.reserve("asset_group", c["alias"])
        after = {
            "campaign": camp["resource_name"],
            "name": text(c["name"]),
            "status": "PAUSED",
            "final_urls": urls(c["final_urls"]),
            "final_mobile_urls": urls(c["final_mobile_urls"]),
        }
        b.emit("asset_group", "create", resource, after, alias=c["alias"])
        group = b.virtual[resource]
    else:
        group = asset_group(b, c["asset_group_id"], camp, existing=True)
        resource = group["resource_name"]
    if action == "asset_group_update":
        after = {
            key: text(c[key]) if key == "name" else c[key]
            for key in ("name", "status")
            if c.get(key) is not None
        }
        for key in ("final_urls", "final_mobile_urls"):
            if c.get(key) is not None:
                after[key] = urls(c[key], required=key == "final_urls")
        if not after:
            raise ToolError("Supply an explicit asset-group change.")
        b.emit("asset_group", "update", resource, after, group)
    else:
        b.intent("asset_group_mode", resource)
        b.group_modes[resource] = c["mode"]
        b.current["creative_mode"] = c["mode"]
        if c["mode"] == "FEED_ONLY" and (
            c["assets"] or not camp["shopping_setting.merchant_id"]
        ):
            raise ToolError(
                "Feed-only groups require a retail feed and no custom asset links."
            )
        if action == "asset_group_assets":
            existing = b.affected(
                "asset_group_asset",
                f"asset_group_asset.asset_group = '{resource}' AND asset_group_asset.status != REMOVED",
            )
            desired = {
                (b.resource("asset", a["asset_id"]), a["field_type"])
                for a in c["assets"]
            }
            for link in existing:
                if (link["asset"], link["field_type"]) not in desired:
                    b.emit(
                        "asset_group_asset",
                        "remove",
                        link["resource_name"],
                        before=link,
                    )
            if c.get("final_urls") is not None:
                b.emit(
                    "asset_group",
                    "update",
                    resource,
                    {
                        "final_urls": urls(
                            c["final_urls"], required=c["mode"] == "CUSTOM"
                        )
                    },
                    group,
                )
        for link in c["assets"]:
            binding(
                b,
                {
                    "operation": "asset_link",
                    "campaign_id": c["campaign_id"],
                    "level": "asset_group",
                    "asset_group_id": (
                        "@" + c["alias"]
                        if action == "asset_group_create"
                        else c["asset_group_id"]
                    ),
                    **link,
                },
                camp,
            )
    if (
        action != "asset_group_update"
        or c.get("status") == "ENABLED"
        or c.get("final_urls") is not None
        or c.get("final_mobile_urls") is not None
    ):
        b.requirements.add((camp["resource_name"], resource))
    if action == "asset_group_create":
        if c.get("inventory") is not None:
            if not camp["shopping_setting.merchant_id"]:
                raise ToolError("Inventory filters require a retail campaign.")
            from ads_mcp.change_plans import inventory

            inventory.replace(b, resource, c["inventory"])
        elif camp["shopping_setting.merchant_id"]:
            raise ToolError(
                "A retail asset group requires explicit ALL or FILTERED inventory."
            )

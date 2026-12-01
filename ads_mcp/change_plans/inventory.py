"""Complete, explicit retail listing trees with excluded everything-else nodes."""

from fastmcp.exceptions import ToolError
from ads_mcp.change_plans.core import FIELDS
from ads_mcp.change_plans.bidding import text

KIND = "asset_group_listing_group_filter"
FIELDS[KIND] = [
    "id",
    "asset_group",
    "type",
    "listing_source",
    "parent_listing_group_filter",
    "case_value.product_condition.condition",
    "case_value.product_brand.value",
    "case_value.product_custom_attribute.index",
    "case_value.product_custom_attribute.value",
    "case_value.product_item_id.value",
    "case_value.product_category.category_id",
    "case_value.product_category.level",
    "case_value.product_channel.channel",
    "case_value.product_type.level",
    "case_value.product_type.value",
    "case_value.retail_filter_bundle.shared_set",
]


def nodes(b, group):
    return (
        []
        if group in b.virtual
        else b.reader.query(
            KIND,
            f"{KIND}.asset_group = '{group}' AND {KIND}.listing_source = SHOPPING",
        )
    )


def replace(b, group, scope):
    dimensions = []
    if scope.get("condition"):
        dimensions.append(
            ("product_condition", [{"condition": scope["condition"]}], {})
        )
    if scope.get("brand"):
        dimensions.append(
            ("product_brand", [{"value": text(scope["brand"], 200)}], {})
        )
    labels = scope["custom_labels"]
    if len({label["index"] for label in labels}) != len(labels):
        raise ToolError(
            "Each custom-label index can occur only once in an inventory scope."
        )
    for label in sorted(labels, key=lambda r: r["index"]):
        index = "INDEX" + str(label["index"])
        dimensions.append(
            (
                "product_custom_attribute",
                [{"index": index, "value": text(label["value"], 200)}],
                {"index": index},
            )
        )
    if scope["item_ids"]:
        if len(set(scope["item_ids"])) != len(scope["item_ids"]):
            raise ToolError("Inventory item IDs must be distinct.")
        dimensions.append(
            (
                "product_item_id",
                [{"value": text(item, 200)} for item in scope["item_ids"]],
                {},
            )
        )
    if (scope["mode"] == "ALL") == bool(dimensions):
        raise ToolError(
            "Select explicit ALL inventory without filters, or FILTERED inventory with at least one filter."
        )
    b.current.setdefault("inventory_scopes", []).append(
        {"asset_group": group, "selection": scope}
    )
    previous = nodes(b, group)
    b.current["affected"].extend(previous)
    by_name = {row["resource_name"]: row for row in previous}

    def depth(row):
        parent = row["parent_listing_group_filter"]
        visited = set()
        while parent:
            if parent not in by_name or parent in visited:
                raise ToolError("The existing listing tree is inconsistent.")
            visited.add(parent)
            parent = by_name[parent]["parent_listing_group_filter"]
        return len(visited)

    for row in sorted(previous, key=depth, reverse=True):
        b.emit(KIND, "remove", row["resource_name"], before=row)

    def node(parent, typ, dimension=None, case=None):
        resource = b.reserve(KIND, owner=group.rsplit("/", 1)[1])
        after = {
            "asset_group": group,
            "type": typ,
            "listing_source": "SHOPPING",
        }
        if parent:
            after["parent_listing_group_filter"] = parent
        expected = None
        if dimension:
            if case:
                after |= {
                    "case_value." + dimension + "." + k: v
                    for k, v in case.items()
                }
            else:
                after["case_value." + dimension] = {}
                leaf = (
                    "condition" if dimension == "product_condition" else "value"
                )
                expected = {
                    k: v
                    for k, v in after.items()
                    if k != "case_value." + dimension
                }
                expected["case_value." + dimension + "." + leaf] = (
                    "UNSPECIFIED" if dimension == "product_condition" else ""
                )
        b.emit(KIND, "create", resource, after, expected=expected)
        return resource

    if not dimensions:
        node(None, "UNIT_INCLUDED")
    else:
        parent = node(None, "SUBDIVISION")
        for i, (dimension, allowed, other) in enumerate(dimensions):
            last = i == len(dimensions) - 1
            matched = None
            for case in allowed:
                matched = node(
                    parent,
                    "UNIT_INCLUDED" if last else "SUBDIVISION",
                    dimension,
                    case,
                )
            node(parent, "UNIT_EXCLUDED", dimension, other)
            parent = matched
    b.inventory_checks.add(group)


def validate_final(b):
    for group in b.inventory_checks:
        current = {row["resource_name"]: row for row in nodes(b, group)}
        for meta in b.metadata:
            if meta["kind"] != KIND:
                continue
            if meta["verb"] == "remove":
                current.pop(meta["resource"], None)
            elif meta["expected"].get("asset_group") == group:
                current[meta["resource"]] = {
                    "resource_name": meta["resource"],
                    "parent_listing_group_filter": "",
                    **meta["expected"],
                }
        roots = [
            r for r in current.values() if not r["parent_listing_group_filter"]
        ]
        if len(roots) != 1 or not any(
            r["type"] == "UNIT_INCLUDED" for r in current.values()
        ):
            raise ToolError(
                "Retail asset groups require a complete listing tree with an included inventory unit."
            )
        if any(
            r["parent_listing_group_filter"]
            and r["parent_listing_group_filter"] not in current
            for r in current.values()
        ):
            raise ToolError(
                "Listing tree nodes must reference a parent in the same group."
            )


def build(b, c):
    from ads_mcp.change_plans.creative import asset_group

    camp = b.campaign(c["campaign_id"], {"PERFORMANCE_MAX"})
    if not camp["shopping_setting.merchant_id"]:
        raise ToolError(
            "Inventory listing trees require a retail Performance Max campaign."
        )
    group = asset_group(b, c["asset_group_id"], camp, existing=True)
    replace(b, group["resource_name"], c["inventory"])

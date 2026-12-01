"""Negative keyword shared sets with all attached-campaign effects exposed."""

from fastmcp.exceptions import ToolError
from ads_mcp.change_plans.bidding import text
from ads_mcp.change_plans.core import FIELDS
from ads_mcp.tools import negatives as n

FIELDS.update(
    {
        "shared_set": ["id", "name", "type", "status"],
        "shared_criterion": [
            "shared_set",
            "criterion_id",
            "type",
            "keyword.text",
            "keyword.match_type",
        ],
        "campaign_shared_set": ["campaign", "shared_set", "status"],
    }
)
SUPPORTED = {"SEARCH", "DISPLAY", "SHOPPING", "MULTI_CHANNEL", "LOCAL"}


def selected(b, ident, existing=False):
    row = b.read("shared_set", ident, existing=existing)
    if row["type"] != "NEGATIVE_KEYWORDS" or row["status"] != "ENABLED":
        raise ToolError(
            "Select an enabled campaign-level negative-keyword shared list."
        )
    return row


def impact(b, resource):
    links = b.affected(
        "campaign_shared_set",
        f"campaign_shared_set.shared_set = '{resource}' AND campaign_shared_set.status != REMOVED",
    )
    for link in links:
        camp = b.campaign(link["campaign"])
        link.update(campaign_name=camp["name"], campaign_status=camp["status"])
    return links


def contents(b, resource):
    if resource in b.virtual:
        return []
    return b.reader.query(
        "shared_criterion", f"shared_criterion.shared_set = '{resource}'"
    )


def keywords(b, shared, adds, removes):
    current = contents(b, shared["resource_name"])
    present = {
        n._keyword_key(
            {"text": r["keyword.text"], "match_type": r["keyword.match_type"]}
        ): r
        for r in current
        if r["type"] == "KEYWORD"
    }
    normalized, _ = n._keywords(adds) if adds else ([], 0)
    for word in normalized:
        key = n._keyword_key(word)
        if key in present:
            b.current.setdefault("already_present", []).append(word)
            continue
        resource = b.reserve(
            "shared_criterion", owner=shared["resource_name"].rsplit("/", 1)[1]
        )
        b.emit(
            "shared_criterion",
            "create",
            resource,
            {
                "shared_set": shared["resource_name"],
                "keyword.text": word["text"],
                "keyword.match_type": word["match_type"],
            },
        )
    seen = set()
    for ident in removes:
        ident = n._id(ident, "criterion_id")
        if ident in seen:
            raise ToolError(
                "Duplicate shared criterion removals are conflicting."
            )
        seen.add(ident)
        found = [r for r in current if str(r["criterion_id"]) == ident]
        if len(found) != 1 or found[0]["type"] != "KEYWORD":
            raise ToolError(
                "The selected list keyword criterion was not found."
            )
        if n._keyword_key(
            {
                "text": found[0]["keyword.text"],
                "match_type": found[0]["keyword.match_type"],
            }
        ) in {n._keyword_key(w) for w in normalized}:
            raise ToolError(
                "The same shared keyword cannot be added and removed in one plan."
            )
        b.emit(
            "shared_criterion",
            "remove",
            found[0]["resource_name"],
            before=found[0],
        )


def validate_final(b):
    for resource in b.lists_to_remove:
        remaining_links = {
            r["resource_name"]
            for r in b.reader.query(
                "campaign_shared_set",
                f"campaign_shared_set.shared_set = '{resource}' AND campaign_shared_set.status != REMOVED",
            )
        }
        remaining_words = {r["resource_name"] for r in contents(b, resource)}
        for meta in b.metadata:
            if meta["verb"] == "remove":
                remaining_links.discard(meta["resource"])
                remaining_words.discard(meta["resource"])
            elif meta["expected"].get("shared_set") == resource:
                if meta["kind"] == "campaign_shared_set":
                    remaining_links.add(meta["resource"])
                if meta["kind"] == "shared_criterion":
                    remaining_words.add(meta["resource"])
        if remaining_links or remaining_words:
            raise ToolError(
                "Remove a shared list only after explicitly detaching its campaigns and removing its keywords in this plan."
            )
    pairs = list(zip(b.operations, b.metadata))
    pairs.sort(
        key=lambda pair: pair[1]["kind"] == "shared_set"
        and pair[1]["verb"] == "remove"
    )
    b.operations = [p[0] for p in pairs]
    b.metadata = [p[1] for p in pairs]


def build(b, c):
    action = c["operation"]
    if action == "negative_list_create":
        resource = b.reserve("shared_set", c["alias"])
        b.emit(
            "shared_set",
            "create",
            resource,
            {
                "name": text(c["name"]),
                "type": "NEGATIVE_KEYWORDS",
            },
            alias=c["alias"],
            expected={
                "name": text(c["name"]),
                "type": "NEGATIVE_KEYWORDS",
                "status": "ENABLED",
            },
        )
        b.virtual[resource]["status"] = "ENABLED"
        keywords(b, b.virtual[resource], c["keywords"], [])
        return
    shared = selected(
        b,
        c["shared_set_id"],
        existing=action in {"negative_list_update", "negative_list_remove"},
    )
    links = impact(b, shared["resource_name"])
    if action == "negative_list_keywords":
        if not c["add_keywords"] and not c["remove_criterion_ids"]:
            raise ToolError("Supply an explicit shared-keyword edit.")
        keywords(b, shared, c["add_keywords"], c["remove_criterion_ids"])
    elif action == "negative_list_update":
        b.emit(
            "shared_set",
            "update",
            shared["resource_name"],
            {"name": text(c["name"])},
            shared,
        )
    elif action == "negative_list_remove":
        contents(b, shared["resource_name"])
        b.lists_to_remove.add(shared["resource_name"])
        b.emit("shared_set", "remove", shared["resource_name"], before=shared)
    else:
        camp = b.campaign(c["campaign_id"], SUPPORTED)
        b.intent(
            "campaign_shared_set",
            camp["resource_name"],
            shared["resource_name"],
        )
        b.current["shared_keywords"] = [
            {
                "criterion_id": str(r["criterion_id"]),
                "text": r["keyword.text"],
                "match_type": r["keyword.match_type"],
            }
            for r in contents(b, shared["resource_name"])
        ]
        existing = [r for r in links if r["campaign"] == camp["resource_name"]]
        if len(existing) > 1:
            raise ToolError("The list attachment is ambiguous.")
        if action == "negative_list_detach":
            if existing:
                b.emit(
                    "campaign_shared_set",
                    "remove",
                    existing[0]["resource_name"],
                    before=existing[0],
                )
        elif not existing:
            resource = b.reserve("campaign_shared_set")
            b.emit(
                "campaign_shared_set",
                "create",
                resource,
                {
                    "campaign": camp["resource_name"],
                    "shared_set": shared["resource_name"],
                },
                named=False,
            )

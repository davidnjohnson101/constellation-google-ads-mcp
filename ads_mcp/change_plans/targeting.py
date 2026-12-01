"""Typed targeting changes and effective-scope checks."""

import re
from datetime import date
from decimal import Decimal

from fastmcp.exceptions import ToolError

from ads_mcp.change_plans.bidding import text
from ads_mcp.change_plans.core import FIELDS
from ads_mcp.tools import negatives as n

FIELDS.update(
    {
        "geo_target_constant": [
            "id",
            "name",
            "canonical_name",
            "country_code",
            "status",
        ],
        "language_constant": ["id", "name", "code", "targetable"],
    }
)
DAYS = [
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
]
MINUTES = {0: "ZERO", 15: "FIFTEEN", 30: "THIRTY", 45: "FORTY_FIVE"}


def constant(b, kind, ident):
    ident = n._id(ident, kind + "_id")
    rows = b.reader.query(kind, f"{kind}.id = {ident}")
    if len(rows) != 1 or str(rows[0]["id"]) != ident:
        raise ToolError("The selected targeting constant was not found.")
    row = rows[0]
    if (
        kind == "geo_target_constant"
        and row["status"] != "ENABLED"
        or kind == "language_constant"
        and not row["targetable"]
    ):
        raise ToolError("The targeting constant is not currently targetable.")
    return row


def criterion(b, camp, after):
    resource = b.reserve(
        "campaign_criterion", owner=camp["resource_name"].rsplit("/", 1)[1]
    )
    b.emit(
        "campaign_criterion",
        "create",
        resource,
        {"campaign": camp["resource_name"], **after},
        named=False,
    )


def active(b, camp, kind):
    return b.affected(
        "campaign_criterion",
        f"campaign_criterion.campaign = '{camp['resource_name']}' AND campaign_criterion.type = {kind} AND campaign_criterion.status != REMOVED",
    )


def projected(b, resource, kind, rows):
    items = {row["resource_name"]: row for row in rows}
    for meta in b.metadata:
        if meta["kind"] != "campaign_criterion":
            continue
        if meta["verb"] == "remove":
            items.pop(meta["resource"], None)
        elif meta["expected"].get("campaign") == resource:
            data = meta["expected"]
            typ = (
                "LOCATION"
                if "location.geo_target_constant" in data
                else (
                    "LANGUAGE" if "language.language_constant" in data else None
                )
            )
            if typ == kind:
                items[meta["resource"]] = data
    return list(items.values())


def validate_final(b):
    for resource, kind, allowed, item_index in b.scope_checks:
        camp = b.read("campaign", resource)
        rows = b.reader.query(
            "campaign_criterion",
            f"campaign_criterion.campaign = '{resource}' AND campaign_criterion.type = {kind} AND campaign_criterion.status != REMOVED",
        )
        after = projected(b, resource, kind, rows)
        positive = [r for r in after if not r.get("negative", False)]
        if not positive and not allowed:
            raise ToolError(
                "Removing the final positive restriction requires explicit allow_unrestricted=true."
            )
        b.items[item_index]["effective_scope"] = {
            "campaign_id": str(camp["id"]),
            "campaign_name": camp["name"],
            (
                "all_locations" if kind == "LOCATION" else "all_languages"
            ): not positive,
            "remaining_positive_targets": positive,
            "remaining_exclusions": [
                r for r in after if r.get("negative", False)
            ],
            "meaning": (
                "All locations/languages eligible, subject to remaining exclusions and other campaign settings"
                if not positive
                else "Restricted to remaining positive targets"
            ),
        }


def schedule(slots):
    expanded = []

    def minute(value, ending=False):
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{2}:[0-9]{2}", value
        ):
            raise ToolError(
                "Schedule times must use HH:MM in the account time zone."
            )
        hour, part = map(int, value.split(":"))
        if part not in MINUTES or not 0 <= hour <= (
            24 if ending and part == 0 else 23
        ):
            raise ToolError(
                "Schedule boundaries must use valid quarter hours; only an end can be 24:00."
            )
        return hour * 60 + part

    for slot in slots:
        start, end = minute(slot["start"]), minute(slot["end"], True)
        day = DAYS.index(slot["day"])
        if start == end:
            raise ToolError(
                "A schedule interval cannot have identical start/end times."
            )
        if end < start:
            expanded.extend([(day, start, 1440), ((day + 1) % 7, 0, end)])
        else:
            expanded.append((day, start, end))
    expanded = [v for v in sorted(expanded) if v[1] != v[2]]
    for day in range(7):
        ranges = [(a, z) for d, a, z in expanded if d == day]
        if len(ranges) > 6 or any(
            ranges[i][0] < ranges[i - 1][1] for i in range(1, len(ranges))
        ):
            raise ToolError(
                "Schedules may have at most six nonoverlapping intervals per day."
            )
    return expanded


def date_time(value, end=False):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError()
        return value + (" 23:59:59" if end else " 00:00:00")
    except Exception as exc:
        raise ToolError(
            "Dates must be exact YYYY-MM-DD dates in the account time zone."
        ) from exc


def build(b, c):
    camp = b.campaign(
        c["campaign_id"],
        existing=c["operation"]
        in {
            "campaign_settings",
            "device_bid",
            "schedule_replace",
            "target_remove",
        },
    )
    action = c["operation"]
    if action in {"location_add", "language_add"}:
        geo = action == "location_add"
        kind = "LOCATION" if geo else "LANGUAGE"
        row = constant(
            b,
            "geo_target_constant" if geo else "language_constant",
            c["geo_target_id"] if geo else c["language_id"],
        )
        path = (
            "location.geo_target_constant"
            if geo
            else "language.language_constant"
        )
        negative = c["negative"] if geo else False
        current = active(b, camp, kind)
        if not any(
            r[path] == row["resource_name"] and r["negative"] == negative
            for r in current
        ):
            criterion(
                b, camp, {path: row["resource_name"], "negative": negative}
            )
        return
    if action == "target_remove":
        resource = f"customers/{b.customer}/campaignCriteria/{camp['resource_name'].rsplit('/',1)[1]}~{c['criterion_id']}"
        row = b.read("campaign_criterion", resource, existing=True)
        if (
            row["campaign"] != camp["resource_name"]
            or row["type"] != c["criterion_type"]
            or row["negative"] != c["negative"]
        ):
            raise ToolError(
                "The criterion does not match the selected campaign, type and exclusion flag."
            )
        active(b, camp, c["criterion_type"])
        target_path = (
            "location.geo_target_constant"
            if c["criterion_type"] == "LOCATION"
            else "language.language_constant"
        )
        constant_kind = (
            "geo_target_constant"
            if c["criterion_type"] == "LOCATION"
            else "language_constant"
        )
        removed = b.reader.query(
            constant_kind,
            f"{constant_kind}.resource_name = '{row[target_path]}'",
        )
        if len(removed) != 1:
            raise ToolError(
                "The removed targeting constant could not be resolved."
            )
        b.current["removed_target_name"] = removed[0]["name"]
        b.emit("campaign_criterion", "remove", resource, before=row)
        if not c["negative"]:
            b.scope_checks.add(
                (
                    camp["resource_name"],
                    c["criterion_type"],
                    c["allow_unrestricted"],
                    len(b.items) - 1,
                )
            )
        return
    if action == "schedule_replace":
        if bool(c["slots"]) == c["all_hours"]:
            raise ToolError(
                "Specify a weekly schedule or explicitly all_hours=true, not both."
            )
        intervals = schedule(c["slots"])
        current = active(b, camp, "AD_SCHEDULE")
        b.current["effective_scope"] = {
            "time_zone": b.reader.account["time_zone"],
            "all_hours": c["all_hours"],
            "weekly_intervals": [
                {"day": DAYS[d], "start_minutes": a, "end_minutes": z}
                for d, a, z in intervals
            ],
        }
        for row in current:
            b.emit(
                "campaign_criterion", "remove", row["resource_name"], before=row
            )
        for day, start, end in intervals:
            criterion(
                b,
                camp,
                {
                    "ad_schedule.day_of_week": DAYS[day],
                    "ad_schedule.start_hour": start // 60,
                    "ad_schedule.start_minute": MINUTES[start % 60],
                    "ad_schedule.end_hour": end // 60,
                    "ad_schedule.end_minute": MINUTES[end % 60],
                },
            )
        return
    if action == "device_bid":
        value = c["modifier"]
        if not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,6})?", value):
            raise ToolError("Device modifier must be a decimal string.")
        amount = Decimal(value)
        if amount != 0 and not Decimal("0.1") <= amount <= Decimal("10"):
            raise ToolError(
                "Device modifier must be 0 (exclude) or between 0.1 and 10."
            )
        if (
            camp["advertising_channel_type"] == "PERFORMANCE_MAX"
            or amount != 0
            and camp["bidding_strategy_type"]
            not in {
                "MANUAL_CPC",
                "TARGET_SPEND",
                "TARGET_CPA",
            }
        ):
            raise ToolError(
                "This device adjustment is unsupported or would be ignored by the campaign's bidding strategy."
            )
        found = [
            r
            for r in active(b, camp, "DEVICE")
            if r["device.type"] == c["device"]
        ]
        if len(found) > 1:
            raise ToolError("The device criterion is ambiguous.")
        b.current["effective_scope"] = {
            "device": c["device"],
            "modifier": value,
            "excluded": amount == 0,
            "changes_target_cpa": camp["bidding_strategy_type"] == "TARGET_CPA",
        }
        after = {"bid_modifier": float(amount)}
        if found:
            b.emit(
                "campaign_criterion",
                "update",
                found[0]["resource_name"],
                after,
                found[0],
            )
        else:
            criterion(b, camp, {"device.type": c["device"], **after})
        return
    after = {}
    if c.get("name") is not None:
        after["name"] = text(c["name"])
    for key in ("start_date", "end_date"):
        if c.get(key) is not None:
            after[key + "_time"] = date_time(c[key], key == "end_date")
    start = after.get("start_date_time", camp["start_date_time"])
    end = after.get("end_date_time", camp["end_date_time"])
    if start and end and start > end:
        raise ToolError("Campaign start must not follow the end date.")
    for key, path in (
        ("google_search", "target_google_search"),
        ("search_partners", "target_search_network"),
        ("display_network", "target_content_network"),
    ):
        if c.get(key) is not None:
            if camp["advertising_channel_type"] != "SEARCH":
                raise ToolError(
                    "Search network settings require a Search campaign."
                )
            after["network_settings." + path] = c[key]
    for key, path in (
        ("positive_geo_target", "positive_geo_target_type"),
        ("negative_geo_target", "negative_geo_target_type"),
    ):
        if c.get(key) is not None:
            after["geo_target_type_setting." + path] = c[key]
    if not after:
        raise ToolError("Supply an explicit campaign-setting change.")
    b.emit("campaign", "update", camp["resource_name"], after, camp)

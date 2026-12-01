"""Common approval and atomic execution for typed, single-customer plans."""

import hashlib
import hmac
import os
import time
import uuid

from fastmcp.exceptions import ToolError
from pydantic import TypeAdapter

from ads_mcp.change_plans.core import (
    Builder,
    Reader,
    core_change,
    matches,
    order_changes,
)
from ads_mcp.change_plans.models import Change
from ads_mcp.tools import management as m, negatives as n

KIND = "bulk-change-plan-v1"


def context(customer):
    if (
        os.environ.get("GOOGLE_ADS_MCP_ENABLE_BULK_WRITES", "").lower()
        != "true"
    ):
        raise ToolError("Bulk write plans are not enabled on this deployment.")
    caller, key, manager = m._context(customer)
    return caller, hmac.digest(key, KIND.encode(), "sha256"), manager


def normalize(changes):
    if not isinstance(changes, list) or not 1 <= len(changes) <= 100:
        raise ToolError(
            "Supply between 1 and 100 typed changes for one account."
        )
    try:
        return [
            c.model_dump(mode="json", exclude_none=True)
            for c in TypeAdapter(list[Change]).validate_python(changes)
        ]
    except Exception as exc:
        raise ToolError(
            "Invalid typed change. Use only the documented operation and fields: "
            + str(exc)
        ) from exc


def build(client, customer, manager, changes):
    from ads_mcp.change_plans import (
        bidding,
        creative,
        targeting,
        shared_lists,
        campaigns,
        inventory,
    )

    b = Builder(client, customer, manager)
    edited_portfolios = {
        b.resource("bidding_strategy", c["bidding_strategy_id"])
        for c in changes
        if c["operation"] == "portfolio_targets"
    }
    for c in changes:
        if (
            edited_portfolios
            and c["operation"] == "ad_group_update"
            and (c["clear_target_cpa"] or c["clear_target_roas"])
        ):
            campaign = b.campaign(c["campaign_id"], existing=True)
            if campaign["bidding_strategy"] in edited_portfolios:
                raise ToolError(
                    "A portfolio target change and inherited-target clear require separate approved previews."
                )
    switching = {
        c["campaign_id"]
        for c in changes
        if c["operation"] == "campaign_bidding"
    }
    for c in changes:
        if c.get("campaign_id") in switching and (
            c["operation"] in {"keyword_bid", "device_bid"}
            or c["operation"] in {"ad_group_create", "ad_group_update"}
            and any(
                c.get(k) not in (None, False)
                for k in (
                    "cpc_bid",
                    "target_cpa",
                    "target_roas",
                    "clear_target_cpa",
                    "clear_target_roas",
                )
            )
        ):
            raise ToolError(
                "A bidding-strategy switch and dependent bid edits require separate approved previews."
            )
    for c in order_changes(changes):
        b.begin(c)
        if c["operation"] in {
            "ad_group_create",
            "ad_group_update",
            "keyword_bid",
            "campaign_bidding",
            "portfolio_targets",
        }:
            bidding.build(b, c)
        elif c["operation"] in {
            "rsa_create",
            "rsa_update",
            "ad_status",
            "asset_create",
            "asset_update",
            "asset_link",
            "asset_unlink",
            "asset_group_create",
            "asset_group_update",
            "asset_group_assets",
        }:
            creative.build(b, c)
        elif c["operation"] in {
            "location_add",
            "language_add",
            "target_remove",
            "schedule_replace",
            "device_bid",
            "campaign_settings",
        }:
            targeting.build(b, c)
        elif c["operation"] in {
            "search_campaign_create",
            "pmax_campaign_create",
        }:
            campaigns.build(b, c)
        elif c["operation"] == "asset_group_inventory":
            inventory.build(b, c)
        elif c["operation"].startswith("negative_list_"):
            shared_lists.build(b, c)
        else:
            core_change(b, c)
    creative.validate_final(b)
    targeting.validate_final(b)
    shared_lists.validate_final(b)
    inventory.validate_final(b)
    for item in b.items:
        affected = {}
        for row in item["affected"]:
            affected.setdefault(row["resource_name"], {}).update(row)
        item["affected"] = list(affected.values())
    return b


def mutate(b, validate_only):
    request = b.client.get_type("MutateGoogleAdsRequest")
    request.customer_id = b.customer
    request.partial_failure = False
    request.validate_only = validate_only
    request.mutate_operations.extend(b.operations)
    service = b.client.get_service("GoogleAdsService")
    return service.mutate(request=request, retry=None, timeout=60)


def preview(client, customer_id, changes):
    customer = n._id(customer_id, "customer_id", True)
    changes = normalize(changes)
    caller, key, manager = context(customer)
    b = build(client, customer, manager, changes)
    if b.operations:
        try:
            mutate(b, True)
        except Exception as exc:
            raise ToolError(
                "Google Ads rejected whole-plan validation. No changes were made. "
                + validation_message(exc)
            ) from exc
    now = int(time.time())
    payload = {
        "version": 1,
        "kind": KIND,
        "preview_id": str(uuid.uuid4()),
        "issued_at": now,
        "expires_at": now + n._TTL,
        "caller": caller,
        "manager": manager,
        "customer_id": customer,
        "changes": changes,
        "view": b.view(),
    }
    token = n._encode(payload, key)
    if len(token) > 1048576:
        raise ToolError(
            "This preview exceeds the size limit. Use a smaller plan."
        )
    m._permit(payload["preview_id"], payload["expires_at"])
    return {
        "status": "validated" if b.operations else "no_change",
        "account": b.reader.account,
        "items": b.items,
        "operation_count": len(b.operations),
        "preview_id": payload["preview_id"],
        "expires_at": payload["expires_at"],
        "preview_token": token,
        "approval_required": True,
        "google_ads_changes_made": False,
    }


def validation_message(exc):
    failure = getattr(exc, "failure", None)
    errors = getattr(failure, "errors", []) if failure else []
    return " ".join(error.message for error in errors[:10])


def apply(client, preview_token, approved):
    if approved is not True:
        raise ToolError(
            "Explicit approval of the exact displayed plan is required."
        )
    body, signature, payload = n._decode(preview_token, max_length=1048576)
    try:
        caller, key, manager = context(
            n._id(payload["customer_id"], "customer_id", True)
        )
        expected = hmac.new(
            key, n._DOMAIN + body.encode(), hashlib.sha256
        ).hexdigest()
        if (
            not hmac.compare_digest(expected, signature)
            or payload.get("kind") != KIND
        ):
            raise ToolError(
                "Invalid plan signature or plan kind. Preview again."
            )
        if caller != payload["caller"] or manager != payload["manager"]:
            raise ToolError(
                "The preview belongs to a different caller or manager."
            )
        expiry(payload)
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError("Invalid approved plan. Preview again.") from exc
    with m._guard(payload["customer_id"]) as lock:
        b = build(
            client,
            payload["customer_id"],
            manager,
            normalize(payload["changes"]),
        )
        if b.view() != payload["view"]:
            raise ToolError(
                "The account, resource state or shared impact changed. Generate and approve a fresh preview."
            )
        expiry(payload)
        if b.operations:
            try:
                mutate(b, True)
            except Exception as exc:
                raise ToolError(
                    "Google Ads rejected revalidation. No live request was attempted. "
                    + validation_message(exc)
                ) from exc
        expiry(payload)
        m._claim(payload["preview_id"], payload["expires_at"])
        expiry(payload)
        if not lock.owned():
            raise ToolError(
                "The account lock was lost. No live request was attempted."
            )
        if not b.operations:
            return {
                "status": "no_change",
                "preview_id": payload["preview_id"],
                "verified": True,
                "results": [],
                "google_ads_changes_made": False,
            }
        response = None
        try:
            response = mutate(b, False)
        except Exception:
            pass
        result = verify(b, payload, response)
        if not lock.owned():
            result.update(
                status="uncertain", verified=False, account_lock_lost=True
            )
        return result


def expiry(payload):
    if (
        not payload["issued_at"] <= int(time.time()) < payload["expires_at"]
        or payload["expires_at"] - payload["issued_at"] != n._TTL
    ):
        raise ToolError(
            "The preview expired. Generate and approve a new preview."
        )


def verify(b, payload, response):
    outputs = (
        list(response.mutate_operation_responses)
        if response is not None
        else []
    )
    returned, mapping = [], {}
    for i, meta in enumerate(b.metadata):
        value = (
            getattr(outputs[i], meta["kind"] + "_result", None)
            if i < len(outputs)
            else None
        )
        name = getattr(value, "resource_name", None)
        returned.append(name)
        if meta["verb"] == "create" and name:
            mapping[meta["resource"]] = name

    def resolved(value):
        if isinstance(value, str):
            return mapping.get(value, value)
        if isinstance(value, list):
            return [resolved(v) for v in value]
        if isinstance(value, dict):
            return {k: resolved(v) for k, v in value.items()}
        return value

    results = []
    try:
        reader = Reader(b.client, b.customer, b.manager)
    except Exception:
        reader = None
    for i, meta in enumerate(b.metadata):
        resource = returned[i] if meta["verb"] == "create" else meta["resource"]
        observed, verified = None, False
        if reader and resource:
            try:
                observed = reader.get(meta["kind"], resource, absent=True)
                verified = (
                    (observed is None or observed.get("status") == "REMOVED")
                    if meta["verb"] == "remove"
                    else observed is not None
                    and matches(observed, resolved(meta["expected"]))
                )
            except Exception:
                pass
        results.append(
            {
                "item_index": meta["item"],
                "resource_type": meta["kind"],
                "resource_name": resource,
                "alias": meta["alias"],
                "verified": verified,
                "observed": observed,
            }
        )
    verified = all(r["verified"] for r in results)
    confirmed = (
        len(outputs) == len(b.metadata)
        and all(returned)
        and all(
            meta["verb"] == "create" or returned[i] == meta["resource"]
            for i, meta in enumerate(b.metadata)
        )
    )
    status = (
        "applied"
        if verified and confirmed
        else "observed_applied" if verified else "uncertain"
    )
    return {
        "status": status,
        "preview_id": payload["preview_id"],
        "account": b.reader.account,
        "verified": verified,
        "results": results,
        "aliases": {
            meta["alias"]: returned[i]
            for i, meta in enumerate(b.metadata)
            if meta["alias"] and returned[i]
        },
        "google_ads_changes_made": True if confirmed else None,
        "automatic_retry_performed": False,
    }

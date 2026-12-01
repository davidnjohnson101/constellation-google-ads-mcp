"""MCP boundaries for strictly typed, previewed advertising change plans."""

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import StrictBool

from ads_mcp import utils
from ads_mcp.change_plans import engine
from ads_mcp.change_plans.models import Change

plans_mcp = FastMCP("plans")


def preview_changes(customer_id: str, changes: list[Change]) -> dict:
    """Preview an itemized typed change plan for ONE account. No Ads writes.
    Show all before/after values and affected shared resources, validate the
    entire plan, and obtain explicit approval. Up to 100 generated mutations.
    New resources use unique aliases referenced as @alias; creations are paused.
    Approval expires in ten minutes and remains caller-bound. Never infer consent
    from an analysis or preview request. No durable history/recovery is retained.
    """
    return engine.preview(utils.get_googleads_client(), customer_id, changes)


def apply_approved_changes(
    preview_token: str, approved: StrictBool = False
) -> dict:
    """Apply ONLY the exact displayed plan after explicit user approval.
    Set approved=true only after the host obtained that approval. This is a host
    assertion, not independent proof of a human click. Rechecks caller, expiry,
    account, exact state and shared impact; consumes one approval and sends one
    atomic request without retries. Reports each verified result or uncertainty.
    Never retry uncertain creates. A new attempt requires a fresh approved plan.
    """
    return engine.apply(utils.get_googleads_client(), preview_token, approved)


plans_mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True)
)(preview_changes)
plans_mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )
)(apply_approved_changes)

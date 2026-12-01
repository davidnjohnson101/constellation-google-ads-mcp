"""Explicit retail inventory scope; ALL is never inferred from empty filters."""

from typing import Literal
from ads_mcp.change_plans.schema import Input


class CustomLabel(Input):
    index: Literal[0, 1, 2, 3, 4]
    value: str


class InventoryScope(Input):
    mode: Literal["ALL", "FILTERED"]
    condition: Literal["NEW", "USED", "REFURBISHED"] | None = None
    brand: str | None = None
    custom_labels: list[CustomLabel] = []
    item_ids: list[str] = []


class AssetGroupInventory(Input):
    operation: Literal["asset_group_inventory"]
    campaign_id: str
    asset_group_id: str
    inventory: InventoryScope

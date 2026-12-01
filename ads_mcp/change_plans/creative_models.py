"""Typed search creative, shared assets and Performance Max asset groups."""

from typing import Literal

from ads_mcp.change_plans.schema import Input, Status
from ads_mcp.change_plans.inventory_models import InventoryScope


class AdText(Input):
    text: str
    pinned_field: (
        Literal[
            "HEADLINE_1",
            "HEADLINE_2",
            "HEADLINE_3",
            "DESCRIPTION_1",
            "DESCRIPTION_2",
        ]
        | None
    ) = None


class RSACreate(Input):
    operation: Literal["rsa_create"]
    campaign_id: str
    ad_group_id: str
    alias: str
    headlines: list[AdText]
    descriptions: list[AdText]
    final_urls: list[str]
    final_mobile_urls: list[str] = []
    path1: str | None = None
    path2: str | None = None


class RSAUpdate(Input):
    operation: Literal["rsa_update"]
    campaign_id: str
    ad_group_id: str
    ad_id: str
    headlines: list[AdText] | None = None
    descriptions: list[AdText] | None = None
    final_urls: list[str] | None = None
    final_mobile_urls: list[str] | None = None
    path1: str | None = None
    path2: str | None = None


class AdStatus(Input):
    operation: Literal["ad_status"]
    campaign_id: str
    ad_group_id: str
    ad_id: str
    status: Status


class AssetCreate(Input):
    operation: Literal["asset_create"]
    alias: str
    asset_type: Literal["TEXT", "SITELINK", "CALLOUT"]
    name: str | None = None
    text: str | None = None
    link_text: str | None = None
    description1: str | None = None
    description2: str | None = None
    final_urls: list[str] | None = None


class AssetUpdate(Input):
    operation: Literal["asset_update"]
    asset_id: str
    name: str | None = None
    text: str | None = None
    link_text: str | None = None
    description1: str | None = None
    description2: str | None = None
    final_urls: list[str] | None = None


AssetField = Literal[
    "SITELINK",
    "CALLOUT",
    "HEADLINE",
    "LONG_HEADLINE",
    "DESCRIPTION",
    "BUSINESS_NAME",
    "LOGO",
    "LANDSCAPE_LOGO",
    "MARKETING_IMAGE",
    "SQUARE_MARKETING_IMAGE",
    "PORTRAIT_MARKETING_IMAGE",
    "YOUTUBE_VIDEO",
]


class AssetBinding(Input):
    asset_id: str
    field_type: AssetField


class AssetLink(Input):
    operation: Literal["asset_link", "asset_unlink"]
    campaign_id: str
    level: Literal["campaign", "ad_group", "asset_group"]
    ad_group_id: str | None = None
    asset_group_id: str | None = None
    asset_id: str
    field_type: AssetField


class AssetGroupCreate(Input):
    operation: Literal["asset_group_create"]
    campaign_id: str
    alias: str
    name: str
    mode: Literal["CUSTOM", "FEED_ONLY"]
    final_urls: list[str] = []
    final_mobile_urls: list[str] = []
    assets: list[AssetBinding] = []
    inventory: InventoryScope | None = None


class AssetGroupUpdate(Input):
    operation: Literal["asset_group_update"]
    campaign_id: str
    asset_group_id: str
    name: str | None = None
    status: Status | None = None
    final_urls: list[str] | None = None
    final_mobile_urls: list[str] | None = None


class AssetGroupAssets(Input):
    operation: Literal["asset_group_assets"]
    campaign_id: str
    asset_group_id: str
    mode: Literal["CUSTOM", "FEED_ONLY"]
    assets: list[AssetBinding]
    final_urls: list[str] | None = None

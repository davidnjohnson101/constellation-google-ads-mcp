"""Paused campaign creation with explicit targeting, bidding and prerequisites."""

from typing import Literal
from pydantic import StrictBool
from ads_mcp.change_plans.schema import Input
from ads_mcp.change_plans.creative_models import AssetBinding
from ads_mcp.change_plans.inventory_models import InventoryScope


class BiddingConfig(Input):
    strategy: Literal[
        "MANUAL_CPC",
        "MAXIMIZE_CLICKS",
        "MAXIMIZE_CONVERSIONS",
        "MAXIMIZE_CONVERSION_VALUE",
        "TARGET_CPA",
        "TARGET_ROAS",
    ]
    target_cpa: str | None = None
    target_roas: str | None = None
    cpc_ceiling: str | None = None


class NewAssetGroup(Input):
    alias: str
    name: str
    mode: Literal["CUSTOM", "FEED_ONLY"]
    final_urls: list[str] = []
    final_mobile_urls: list[str] = []
    assets: list[AssetBinding] = []
    inventory: InventoryScope | None = None


class CampaignCreate(Input):
    operation: Literal["search_campaign_create", "pmax_campaign_create"]
    alias: str
    name: str
    daily_amount: str
    currency_code: str
    bidding: BiddingConfig
    location_ids: list[str]
    language_ids: list[str]
    eu_political_ads: Literal[
        "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",
        "CONTAINS_EU_POLITICAL_ADVERTISING",
    ]
    all_locations: StrictBool = False
    all_languages: StrictBool = False
    start_date: str | None = None
    end_date: str | None = None
    search_partners: StrictBool = False
    display_network: StrictBool = False
    merchant_id: str | None = None
    feed_label: str | None = None
    all_feeds: StrictBool = False
    vehicles: StrictBool = False
    brand_assets: list[AssetBinding] = []
    asset_groups: list[NewAssetGroup] = []

"""Public inputs: explicitly allowed operations, never raw API payloads."""

from typing import Annotated, Literal, Union

from pydantic import Field, StrictBool

from ads_mcp.tools.negatives import NegativeKeyword
from ads_mcp.change_plans.schema import Input, Status
from ads_mcp.change_plans.campaign_models import CampaignCreate
from ads_mcp.change_plans.inventory_models import AssetGroupInventory
from ads_mcp.change_plans.targeting_models import (
    LocationAdd,
    LanguageAdd,
    TargetRemove,
    ScheduleReplace,
    DeviceBid,
    CampaignSettings,
)
from ads_mcp.change_plans.shared_models import (
    NegativeListCreate,
    NegativeListKeywords,
    NegativeListUpdate,
    NegativeListLink,
    NegativeListRemove,
)
from ads_mcp.change_plans.creative_models import (
    RSACreate,
    RSAUpdate,
    AdStatus,
    AssetCreate,
    AssetUpdate,
    AssetLink,
    AssetGroupCreate,
    AssetGroupUpdate,
    AssetGroupAssets,
)


class CampaignStatus(Input):
    operation: Literal["campaign_status"]
    campaign_id: str
    status: Status


class DailyBudget(Input):
    operation: Literal["daily_budget"]
    campaign_id: str
    amount: str
    currency_code: str


class KeywordAdd(Input):
    operation: Literal["keyword_add"]
    campaign_id: str
    ad_group_id: str | None = None
    keywords: list[NegativeKeyword]
    negative: StrictBool
    status: Status = "PAUSED"


class KeywordStatus(Input):
    operation: Literal["keyword_status"]
    campaign_id: str
    ad_group_id: str
    criterion_id: str
    status: Status


class KeywordRemove(Input):
    operation: Literal["keyword_remove"]
    campaign_id: str
    ad_group_id: str | None = None
    criterion_id: str
    negative: StrictBool


class AdGroupCreate(Input):
    operation: Literal["ad_group_create"]
    campaign_id: str
    alias: str
    name: str
    cpc_bid: str | None = None
    currency_code: str | None = None


class AdGroupUpdate(Input):
    operation: Literal["ad_group_update"]
    campaign_id: str
    ad_group_id: str
    name: str | None = None
    status: Status | None = None
    cpc_bid: str | None = None
    target_cpa: str | None = None
    target_roas: str | None = None
    clear_target_cpa: StrictBool = False
    clear_target_roas: StrictBool = False
    currency_code: str | None = None


class KeywordBid(Input):
    operation: Literal["keyword_bid"]
    campaign_id: str
    ad_group_id: str
    criterion_id: str
    cpc_bid: str
    currency_code: str


class CampaignBidding(Input):
    operation: Literal["campaign_bidding"]
    campaign_id: str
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
    currency_code: str | None = None
    detach_portfolio: StrictBool = False


class PortfolioTargets(Input):
    operation: Literal["portfolio_targets"]
    bidding_strategy_id: str
    target_cpa: str | None = None
    target_roas: str | None = None
    currency_code: str | None = None


Change = Annotated[
    Union[
        CampaignStatus,
        DailyBudget,
        KeywordAdd,
        KeywordStatus,
        KeywordRemove,
        AdGroupCreate,
        AdGroupUpdate,
        KeywordBid,
        CampaignBidding,
        PortfolioTargets,
        RSACreate,
        RSAUpdate,
        AdStatus,
        AssetCreate,
        AssetUpdate,
        AssetLink,
        AssetGroupCreate,
        AssetGroupUpdate,
        AssetGroupAssets,
        LocationAdd,
        LanguageAdd,
        TargetRemove,
        ScheduleReplace,
        DeviceBid,
        CampaignSettings,
        NegativeListCreate,
        NegativeListKeywords,
        NegativeListUpdate,
        NegativeListLink,
        NegativeListRemove,
        CampaignCreate,
        AssetGroupInventory,
    ],
    Field(discriminator="operation"),
]

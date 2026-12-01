"""Explicit geographic, language, schedule, device and campaign-setting inputs."""

from typing import Literal
from pydantic import StrictBool
from ads_mcp.change_plans.schema import Input


class LocationAdd(Input):
    operation: Literal["location_add"]
    campaign_id: str
    geo_target_id: str
    negative: StrictBool


class LanguageAdd(Input):
    operation: Literal["language_add"]
    campaign_id: str
    language_id: str


class TargetRemove(Input):
    operation: Literal["target_remove"]
    campaign_id: str
    criterion_id: str
    criterion_type: Literal["LOCATION", "LANGUAGE"]
    negative: StrictBool
    allow_unrestricted: StrictBool = False


class ScheduleSlot(Input):
    day: Literal[
        "MONDAY",
        "TUESDAY",
        "WEDNESDAY",
        "THURSDAY",
        "FRIDAY",
        "SATURDAY",
        "SUNDAY",
    ]
    start: str
    end: str


class ScheduleReplace(Input):
    operation: Literal["schedule_replace"]
    campaign_id: str
    slots: list[ScheduleSlot]
    all_hours: StrictBool = False


class DeviceBid(Input):
    operation: Literal["device_bid"]
    campaign_id: str
    device: Literal["DESKTOP", "MOBILE", "TABLET", "CONNECTED_TV"]
    modifier: str


class CampaignSettings(Input):
    operation: Literal["campaign_settings"]
    campaign_id: str
    name: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    google_search: StrictBool | None = None
    search_partners: StrictBool | None = None
    display_network: StrictBool | None = None
    positive_geo_target: (
        Literal["PRESENCE", "PRESENCE_OR_INTEREST", "SEARCH_INTEREST"] | None
    ) = None
    negative_geo_target: Literal["PRESENCE", "PRESENCE_OR_INTEREST"] | None = (
        None
    )

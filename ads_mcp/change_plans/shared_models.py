"""Only negative-keyword shared sets, never arbitrary shared-set resources."""

from typing import Literal
from ads_mcp.change_plans.schema import Input
from ads_mcp.tools.negatives import NegativeKeyword


class NegativeListCreate(Input):
    operation: Literal["negative_list_create"]
    alias: str
    name: str
    keywords: list[NegativeKeyword] = []


class NegativeListKeywords(Input):
    operation: Literal["negative_list_keywords"]
    shared_set_id: str
    add_keywords: list[NegativeKeyword] = []
    remove_criterion_ids: list[str] = []


class NegativeListUpdate(Input):
    operation: Literal["negative_list_update"]
    shared_set_id: str
    name: str


class NegativeListLink(Input):
    operation: Literal["negative_list_attach", "negative_list_detach"]
    shared_set_id: str
    campaign_id: str


class NegativeListRemove(Input):
    operation: Literal["negative_list_remove"]
    shared_set_id: str

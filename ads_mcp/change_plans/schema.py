"""Strict reusable input primitives for typed change plans."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

Status = Literal["ENABLED", "PAUSED"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @field_validator("*", mode="after")
    @classmethod
    def identifiers(cls, value, info):
        if info.field_name.endswith("_id") and value is not None:
            if not isinstance(value, str) or not re.fullmatch(
                r"(?:[1-9][0-9]{0,18}|@[A-Za-z][A-Za-z0-9_-]{0,39})", value
            ):
                raise ValueError(
                    "Use a positive numeric ID or a plan-local @alias."
                )
        if info.field_name == "alias" and not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_-]{0,39}", value
        ):
            raise ValueError(
                "alias must start with a letter and contain letters, digits, underscores or hyphens."
            )
        return value

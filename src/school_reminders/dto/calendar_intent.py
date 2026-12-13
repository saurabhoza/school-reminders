"""Calendar filter payload returned by the local language model."""

from datetime import date
from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints


Category = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Audience = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]


class CalendarFilters(BaseModel):
    """Fields emitted by the local model. SQL and authorization remain in the application."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scope: Literal[
        "upcoming", "all", "latest_newsletter", "yesterday", "today", "tomorrow",
        "last_week", "this_week", "next_week", "last_month", "this_month", "next_month",
        "last_weekend", "this_weekend", "next_weekend", "weekday", "range", "past_days", "next_days", "unclear",
    ]
    offset: Annotated[int, Field(strict=True, ge=-1, le=1)] = 0
    start: date | None = Field(default=None, validation_alias=AliasChoices("start", "start_date"))
    end: date | None = Field(default=None, validation_alias=AliasChoices("end", "end_date"))
    days: Annotated[int, Field(strict=True, ge=1, le=366)] | None = None
    weekday: Annotated[int, Field(strict=True, ge=0, le=6)] | None = None
    category: Category | None = None
    audience: Audience | None = None

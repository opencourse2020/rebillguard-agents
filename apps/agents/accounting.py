from datetime import date
from decimal import Decimal

from django.conf import settings
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, model_validator


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    input_tokens: NonNegativeInt | None = None
    cached_input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    reasoning_tokens: NonNegativeInt | None = None
    requests: NonNegativeInt = 0
    turns: NonNegativeInt = 0
    tools: NonNegativeInt = 0
    duration_ms: NonNegativeInt = 0

    @model_validator(mode="after")
    def check_subsets(self):
        for part, total in (
            (self.cached_input_tokens, self.input_tokens),
            (self.reasoning_tokens, self.output_tokens),
        ):
            if part is not None and total is not None and part > total:
                raise ValueError("invalid token breakdown")
        return self

    @classmethod
    def zero(cls):
        return cls(
            input_tokens=0, cached_input_tokens=0, output_tokens=0, reasoning_tokens=0
        )

    def plus(self, other):
        values = {}
        for key, value in self.model_dump().items():
            added = getattr(other, key)
            values[key] = None if value is None or added is None else value + added
        return Usage(**values)

    @classmethod
    def from_response(cls, raw):
        data = raw or {}
        return cls(
            input_tokens=data.get("input_tokens"),
            output_tokens=data.get("output_tokens"),
            cached_input_tokens=(data.get("input_tokens_details") or {}).get(
                "cached_tokens"
            ),
            reasoning_tokens=(data.get("output_tokens_details") or {}).get(
                "reasoning_tokens"
            ),
            requests=1,
        )


class Rates(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input: Decimal = Field(ge=0, allow_inf_nan=False)
    output: Decimal = Field(ge=0, allow_inf_nan=False)
    cached: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)


class PriceTable(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str
    effective_from: date
    verified_at: date | None = None
    review_until: date | None = None
    short_context: int | None = None
    usd_per_tokens: int = Field(gt=0)
    models: dict[str, Rates]


def estimate(provider, model, usage, *, on_date=None):
    """Return state, USD estimate and rate version. Output includes reasoning tokens."""
    if provider == "fake":
        return "free", Decimal(0), "fake-v1"
    table = PriceTable.model_validate(settings.RAOS_PRICING)
    rates = table.models.get(model)
    if not rates or (on_date or date.today()) < table.effective_from:
        return "unknown", None, table.version
    if None in (usage.input_tokens, usage.output_tokens, usage.cached_input_tokens):
        return "incomplete", None, table.version
    cached = usage.cached_input_tokens
    if cached and rates.cached is None:
        return "incomplete", None, table.version
    cost = (
        (usage.input_tokens - cached) * rates.input
        + cached * (rates.cached or 0)
        + usage.output_tokens * rates.output
    )
    return "estimated", cost / table.usd_per_tokens, table.version

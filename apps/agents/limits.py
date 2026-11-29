"""Execution limits are spent before work begins, on one event loop per attempt."""

import json
import time
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# Only these internal diagnostic labels are suitable for durable audit.
CODES = frozenset(
    {
        "transient",
        "invalid_output",
        "handler_failure",
        "invalid_input",
        "timeout",
        "definition_denied",
        "routing_denied",
        "invalid_reasoning",
        "unsupported_capability",
        "escalation_denied",
        "turn_limit",
        "tool_limit",
        "child_limit",
        "depth_limit",
        "input_limit",
        "output_limit",
        "tool_denied",
        "evidence_denied",
        "invalid_tool_data",
        "delegation_cycle",
        "delegation_denied",
        "refusal",
        "policy_blocked",
        "provider_failure",
        "unexpected_model",
        "unsafe_configuration",
    }
)


class Fault(Exception):
    """Only application-defined codes may cross the persistence boundary."""

    def __init__(self, code: str):
        self.code = code if code in CODES else "handler_failure"
        super().__init__(self.code)


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    turns: int = Field(default=6, ge=1, le=8)
    tools: int = Field(default=8, ge=0, le=12)
    depth: int = Field(default=2, ge=0, le=2)
    children: int = Field(default=3, ge=0, le=3)
    input_bytes: int = Field(default=8192, ge=1, le=16384)
    output_bytes: int = Field(default=4096, ge=1, le=8192)
    seconds: float = Field(default=45, gt=0, le=45, allow_inf_nan=False)
    output_tokens: int = Field(default=512, ge=16, le=2048)
    max_attempts: int = Field(default=3, ge=1, le=3)


def bounded_json(value, maximum, code):
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    encoded = json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    if len(encoded.encode()) > maximum:
        raise Fault(code)
    return encoded


@dataclass
class Allowance:
    limits: Limits
    turns: int = 0
    tools: int = 0
    children: int = 0


@dataclass(frozen=True)
class ExecutionContext:
    task_id: UUID
    correlation_id: UUID
    attempt: int
    scope: str
    evidence: frozenset[str]
    tools: frozenset[str]
    path: tuple[str, ...]
    deadline: float  # Absolute monotonic time, clipped to the task and lease deadlines.
    allowances: tuple[Allowance, ...] = field(repr=False)

    memory_proposals: list = field(default_factory=list, repr=False)

    @property
    def depth(self):
        return len(self.path) - 1

    @property
    def limits(self):
        return self.allowances[-1].limits

    def seconds_left(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Fault("timeout")
        return remaining

    def remaining(self, counter):
        return min(
            getattr(a.limits, counter) - getattr(a, counter) for a in self.allowances
        )

    def spend(self, counter):
        self.seconds_left()
        if self.remaining(counter) <= 0:
            raise Fault(
                {
                    "turns": "turn_limit",
                    "tools": "tool_limit",
                    "children": "child_limit",
                }[counter]
            )
        for a in self.allowances:
            setattr(a, counter, getattr(a, counter) + 1)

    def child(self, role, permitted_roles):
        if role.key in self.path:
            raise Fault("delegation_cycle")
        if role.key not in permitted_roles or not role.tools <= self.tools:
            raise Fault("delegation_denied")
        if self.depth + 1 > self.limits.depth:
            raise Fault("depth_limit")
        self.spend("children")
        # Inherit every numeric ceiling as well as the live ancestral counters.
        limits = Limits(
            **{
                key: min(value, getattr(self.limits, key))
                for key, value in role.limits.model_dump().items()
            }
        )
        return ExecutionContext(
            self.task_id,
            self.correlation_id,
            self.attempt,
            self.scope,
            self.evidence,
            role.tools,
            self.path + (role.key,),
            min(self.deadline, time.monotonic() + limits.seconds),
            (*self.allowances, Allowance(limits)),
        )

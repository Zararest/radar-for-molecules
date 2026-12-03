"""Run profiles from radar.toml: per-step agent count, work per agent, model tier and effort."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

AGENT_STEPS = ("search", "dedup", "context", "estimate", "verify")
Tier = Literal["small", "medium", "large"]
Effort = Literal["low", "medium", "high"]


class StepLimits(BaseModel):
    max_agents: int = Field(ge=1, le=50)
    tier: Tier
    effort: Effort
    max_records_per_agent: int | None = Field(default=None, ge=1, le=50)   # search
    candidates_per_agent: int | None = Field(default=None, ge=1, le=20)    # estimate / verify


class Profile(BaseModel):
    description: str = ""
    # What get_task does when an agent reports a model other than the one mapped for its step's tier.
    on_model_mismatch: Literal["warn", "stop"] = "warn"
    # Spending guard: past either limit the server stops the whole run (single calls are never refused, D17).
    # Defaults are about 3x the largest values seen in test runs.
    max_research_calls_per_task: int = Field(default=200, ge=1)
    max_run_minutes: int = Field(default=450, ge=1)
    search: StepLimits
    dedup: StepLimits
    context: StepLimits
    estimate: StepLimits
    verify: StepLimits

    def step(self, name: str) -> StepLimits:
        return getattr(self, name)


class Config(BaseModel):
    default_profile: str
    default_harness: str
    harness: dict[str, dict[Tier, str]]
    profiles: dict[str, Profile]
    # Harness -> whether non-smoke profiles need one smoke run on that harness first (A4). Unlisted harnesses:
    # true, except the reference harness claude.
    require_smoke: dict[str, bool] = Field(default_factory=dict)

    def requires_smoke(self, harness: str) -> bool:
        return self.require_smoke.get(harness, harness != "claude")

    def resolve(self, profile: str | None, harness: str | None) -> tuple[str, Profile, str, dict[str, str]]:
        name = profile or self.default_profile
        hname = harness or self.default_harness
        if name not in self.profiles:
            raise ValueError(f"Unknown profile '{name}'. Available: {sorted(self.profiles)}")
        if hname not in self.harness:
            raise ValueError(f"No model mapping for harness '{hname}'. Available: {sorted(self.harness)}")
        return name, self.profiles[name], hname, self.harness[hname]


def load_config(path: Path) -> Config:
    with path.open("rb") as f:
        return Config.model_validate(tomllib.load(f))


def spawn_spec(step: str, limits: dict, models: dict[str, str]) -> dict:
    """What the main agent must use when it spawns subagents for this step."""
    return {
        "agent": f"radar-{step}",
        "model": models[limits["tier"]],
        "tier": limits["tier"],
        "effort": limits["effort"],
    }

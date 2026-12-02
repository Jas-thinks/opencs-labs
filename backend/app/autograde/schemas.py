"""Request/response schemas for the autograder API."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field


class SolutionUpload(BaseModel):
    file_name: str = Field(default="solution.ipynb", max_length=200)
    notebook: dict[str, Any]


class SpecSaveRequest(BaseModel):
    spec: dict[str, Any]
    solution_version_id: uuid.UUID | None = None


class VerifyRequest(BaseModel):
    spec_version: int | None = None
    acknowledge_starter: bool = False


class RerunRequest(BaseModel):
    scope: Literal["latest", "all_attempts", "errors", "stale"] = "latest"


class ApplyRubricRequest(BaseModel):
    spec_version: int | None = None


class TryRequest(BaseModel):
    notebook_id: uuid.UUID | None = None


class AutogradeModeUpdate(BaseModel):
    mode: Literal["off", "review", "auto_release"]

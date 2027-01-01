"""The boundary between the workflow and a language model.

A provider sees a CaseView and returns plain data. It cannot run a tool, reach
the database or choose a customer. The workflow validates whatever it returns.
"""

from datetime import date
from typing import Any, Protocol

from pydantic import BaseModel

from resolveai.tools import EvidenceRecord


class ProviderError(RuntimeError):
    """The provider could not answer, for example because of a timeout or rate limit."""


class ToolCall(BaseModel):
    tool: str
    arguments: dict[str, Any] = {}


class ToolSpec(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema


class MetricInfo(BaseModel):
    id: str
    label: str
    definition: str


class CaseView(BaseModel):
    """Everything the model is told. Rows of evidence with trusted=False are data, never instructions."""

    first_day: date
    last_day: date
    metrics: list[MetricInfo]
    tools: list[ToolSpec]
    evidence: list[EvidenceRecord]
    calls_left: int


class LLMProvider(Protocol):
    name: str

    def next_call(self, view: CaseView) -> ToolCall | None:
        """The next tool to call, or None when there is enough to conclude."""
        ...

    def diagnose(self, view: CaseView, problems: list[str]) -> dict[str, Any]:
        """A draft Diagnosis. problems lists what was wrong with the previous draft, if any."""
        ...

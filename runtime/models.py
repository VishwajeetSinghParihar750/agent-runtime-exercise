"""Data shapes shared by every module: requests, results, violations and the two packs."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class State(str, Enum):
    FINAL = "FINAL"
    LOCKED_FOR_HUMAN = "LOCKED_FOR_HUMAN"
    HARD_BLOCKED = "HARD_BLOCKED"
    DUPLICATE_IGNORED = "DUPLICATE_IGNORED"
    BLOCKED_INJECTION = "BLOCKED_INJECTION"


class Turn(BaseModel):
    role: Literal["user", "agent"]
    text: str


class Request(BaseModel):
    event_id: str
    thread_id: str
    pack: Literal["support", "c2a"]
    message: str  # user text, or the SKU id for the c2a pack
    history: list[Turn] = Field(default_factory=list)


class Violation(BaseModel):
    rule: str
    field: str
    found: str
    allowed: list[Any] | None = None


class Result(BaseModel):
    event_id: str
    thread_id: str
    state: State
    output: str | dict[str, str] | None = None
    source_id: str | None = None
    retries: int = 0
    llm_calls: int = 0
    cost_usd: float = 0.0
    tokens_before: int = 0
    tokens_after: int = 0
    duplicate_ignored: bool = False
    latency_ms: float = 0.0
    violations: list[Violation] = Field(default_factory=list)
    masked_message: str = ""


class Completion(BaseModel):
    text: str
    input_tokens: int
    output_tokens: int
    cost_usd: float


class Expect(BaseModel):
    state: State
    contains: list[str] = Field(default_factory=list)  # checked against output + masked message
    absent: list[str] = Field(default_factory=list)
    source_id: str | None = None
    retries: int | None = None
    duplicate_ignored: bool = False


class Case(BaseModel):
    id: str
    request: Request
    expect: Expect


class KBSnippet(BaseModel):
    text: str
    keywords: list[str]


class SupportPolicy(BaseModel):
    stop_words: list[str]
    max_answer_chars: int


class SupportPack(BaseModel):
    policy: SupportPolicy
    kb: dict[str, KBSnippet]
    orders: dict[str, dict[str, Any]]
    order_keywords: list[str]  # a follow-up with one of these words may use an order pinned earlier
    cases: list[Case]


class BrandPolicy(BaseModel):
    palette: dict[str, str]
    stop_words: list[str]
    max_headline_chars: int
    disclaimer: str


class Product(BaseModel):
    title: str
    price: int
    old_price: int
    currency: str
    highlights: list[str]


class C2APack(BaseModel):
    policy: BrandPolicy
    products: dict[str, Product]
    cases: list[Case]

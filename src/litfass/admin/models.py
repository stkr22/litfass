"""Response models of the admin API (request bodies are the crawler's own ``Source`` and ``Defaults``)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class Me(BaseModel):
    """The signed-in user, or ``authenticated: false``."""

    authenticated: bool
    admin: bool = False
    sub: str | None = None
    name: str | None = None
    email: str | None = None
    oidc: bool = True
    roles: list[str] = []
    required_role: str | None = None


class RunView(BaseModel):
    """One crawl of one source."""

    id: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    error: str | None
    extractor: str | None
    llm_provider: str | None
    llm_calls: int
    llm_input_chars: int
    items_seen: int
    items_new: int
    items_updated: int
    items_touched: int
    items_rejected: int


class Effective(BaseModel):
    """What the crawler will actually use once defaults are applied."""

    interval: str
    city: str | None
    timezone: str
    render: str
    extractor: str
    kind: str
    hosts: list[str]
    primary_url: str


class SourceView(BaseModel):
    """A source with its configuration and how it is doing."""

    name: str
    type: str
    url: str
    enabled: bool
    config: dict[str, Any]
    effective: Effective | None
    problem: str | None
    item_count: int
    unlocated_count: int
    """Current events whose place is not known; a default venue helps."""
    last_run: RunView | None
    last_success_at: datetime | None
    run_request: Literal["due", "full"] | None
    updated_at: datetime


class SourceDetail(SourceView):
    """A source with its recent runs and changes."""

    runs: list[RunView]
    history: list[HistoryEntry]


class HistoryEntry(BaseModel):
    """One configuration change."""

    id: int
    source_name: str
    action: str
    actor: str
    changed_at: datetime
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class RunRequest(BaseModel):
    """Body of ``POST /sources/{name}/run``."""

    mode: Literal["due", "full"] = "due"


class Options(BaseModel):
    """The choices the forms offer, so the UI never hard-codes the crawler's vocabulary."""

    source_types: list[str]
    renders: list[str]
    extractors: list[str]
    kinds: list[str]
    run_modes: list[str]


EventView = Literal["events", "rows"]
"""``events``: an event that is stored more than once is listed once. ``rows``: everything as stored."""
EventState = Literal["upcoming", "ongoing", "ended", "undated", "published", "stale"]
EventSort = Literal["found", "date"]


class EventFilters(BaseModel):
    """Query of ``GET /events``."""

    view: EventView = "events"
    q: str = Field(default="", max_length=200)
    source: str = ""
    kind: str = ""
    state: EventState | None = None
    duplicates: bool = False
    unlocated: bool = False
    sort: EventSort = "found"
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=10_000_000)


class EventSummary(BaseModel):
    """One stored row."""

    id: int
    main_id: int | None
    """The row that listings show instead of this one, when this one is a copy."""
    title: str
    kind: str
    source: str
    source_type: str
    source_configured: bool
    """False for a source that only ``litfass import`` knows: it has no page of its own in the admin app."""
    venue: str | None
    city: str | None
    precision: str | None
    """How well the place is known: ``exact``, ``town`` or not at all."""
    starts_at: datetime | None
    ends_at: datetime | None
    timezone: str
    """Of the source; a day without a time starts at midnight there."""
    lifecycle: str
    is_stale: bool
    status: str | None
    url: str | None
    first_seen: datetime
    last_seen: datetime


class EventRow(EventSummary):
    """A listed row with the copies it stands for."""

    copies: list[EventSummary]


class EventPage(BaseModel):
    """One page of events and how many there are in all."""

    total: int
    items: list[EventRow]
    sources: list[str]
    """All sources that can be filtered by, also the imported ones."""


class VenueView(BaseModel):
    """The stored venue of an event."""

    id: int
    name: str
    city: str | None
    address: str | None
    lat: float | None
    lon: float | None
    precision: str | None
    town: str | None
    lookup_at: datetime | None


class EventDetail(EventSummary):
    """Everything stored about one row, without the embedding vector itself."""

    summary: str | None
    raw_text: str | None
    tickets_url: str | None
    registration_opens_at: datetime | None
    registration_closes_at: datetime | None
    registration_state: str | None
    dedupe_key: str
    embedding_model: str | None
    at_default_venue: bool
    venue_detail: VenueView | None
    group: list[EventSummary]
    """All rows of the same event, the one shown first; empty when it is stored once."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.schemas.meets import AthleteSummary, RelaySummary


class LeagueStatus(StrEnum):
    SETUP = "setup"
    DRAFTING = "drafting"
    COMPLETE = "complete"


class LeagueCreateRequest(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=128)]
    meet_id: int
    roster_size: Annotated[int, Field(ge=1, le=32)] = 8
    relays_enabled: bool = True


class LeagueUpdateRequest(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    roster_size: Annotated[int, Field(ge=1, le=32)] | None = None
    pick_seconds: Annotated[int, Field(ge=15, le=600)] | None = None
    relays_enabled: bool | None = None


class LeagueJoinRequest(BaseModel):
    invite_code: Annotated[str, Field(min_length=1, max_length=12)]


class UserSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str


class MeetSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class LeagueResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    meet: MeetSummary
    status: LeagueStatus
    roster_size: int
    pick_seconds: int
    relays_enabled: bool
    member_count: int
    owner: UserSummary
    invite_code: str


class LeagueMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    username: str
    role: str


class DraftOrderRequest(BaseModel):
    user_ids: list[int]


class DraftPickRequest(BaseModel):
    athlete_id: int | None = None
    relay_entry_id: int | None = None

    @model_validator(mode="after")
    def exactly_one_target(self) -> "DraftPickRequest":
        if (self.athlete_id is None) == (self.relay_entry_id is None):
            raise ValueError("Provide exactly one of athlete_id or relay_entry_id")
        return self


class DraftStateResponse(BaseModel):
    league_id: int
    status: LeagueStatus
    current_pick_number: int | None
    current_drafter_user_id: int | None
    picks_made: int
    total_picks: int
    available_count: int
    draft_order: list[int]
    roster_size: int


class AvailableKind(StrEnum):
    SWIMMER = "swimmer"
    RELAY = "relay"


class AvailableEventSeed(BaseModel):
    event_number: int
    event_name: str
    seed_time_cs: int | None
    seed_rank: int | None


class AvailableItem(BaseModel):
    kind: AvailableKind
    id: int
    display_name: str
    team_key: str
    team_display: str
    projected_points: float
    events: list[AvailableEventSeed] | None
    event: AvailableEventSeed | None


class RosterPickResponse(BaseModel):
    pick_number: int
    picked_at: datetime
    athlete: AthleteSummary | None
    relay: RelaySummary | None


class MemberRosterResponse(BaseModel):
    user_id: int
    username: str
    role: str
    picks: list[RosterPickResponse]


class LeagueRosterResponse(BaseModel):
    league_id: int
    members: list[MemberRosterResponse]

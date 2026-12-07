from datetime import date

from pydantic import BaseModel, ConfigDict


class MeetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    start_date: date
    end_date: date | None
    event_count: int


class AthleteSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    first_name: str
    last_name: str
    team_display: str


class RelaySummary(BaseModel):
    id: int
    event_name: str
    team_display: str
    seed_time_cs: int | None


class ResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    result_id: int
    event_name: str
    event_number: int
    athlete: AthleteSummary
    final_time_cs: int | None
    place: int | None
    result_status: str


class EntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    entry_id: int
    event_number: int
    event_name: str
    athlete: AthleteSummary
    seed_time_cs: int | None
    entry_status: str


class MeetEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_number: int
    event_name: str
    gender: str
    entry_count: int

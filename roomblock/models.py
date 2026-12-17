"""Domain models for RoomBlock allocation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class Room:
    room_no: str
    accessible: bool


@dataclass(frozen=True)
class Hotel:
    hotel_id: str
    name: str
    is_venue: bool
    distance_to_venue_min: int
    rooms: tuple[Room, ...]

    @property
    def total_rooms(self) -> int:
        return len(self.rooms)

    @property
    def accessible_rooms(self) -> tuple[Room, ...]:
        return tuple(r for r in self.rooms if r.accessible)

    @property
    def standard_rooms(self) -> tuple[Room, ...]:
        return tuple(r for r in self.rooms if not r.accessible)


@dataclass(frozen=True)
class HotelConfig:
    event: str
    first_check_in: date
    last_check_out: date
    hotels: tuple[Hotel, ...]
    overflow_hotel_id: str
    overflow_name: str
    overflow_rate_inr: int

    @property
    def nights(self) -> tuple[date, ...]:
        from datetime import timedelta

        days: list[date] = []
        cur = self.first_check_in
        while cur < self.last_check_out:
            days.append(cur)
            cur += timedelta(days=1)
        return tuple(days)

    def hotel_by_id(self, hotel_id: str) -> Hotel:
        for h in self.hotels:
            if h.hotel_id == hotel_id:
                return h
        raise KeyError(f"Unknown hotel_id: {hotel_id}")


@dataclass
class Guest:
    reg_id: str
    submitted_at: datetime
    name: str
    primary_email: str
    all_emails: frozenset[str]
    phone_10: str
    company: str | None
    ticket_type: str
    is_speaker: bool
    needs_accessible: bool
    check_in: date
    check_out: date
    roommate_request_raw: str


@dataclass
class RoomUnit:
    """One logical room booking: either 1 guest or 2 mutually requesting guests."""

    unit_id: str
    guests: tuple[Guest, ...]

    @property
    def check_in(self) -> date:
        return min(g.check_in for g in self.guests)

    @property
    def check_out(self) -> date:
        return max(g.check_out for g in self.guests)

    @property
    def is_speaker(self) -> bool:
        return any(g.is_speaker for g in self.guests)

    @property
    def needs_accessible(self) -> bool:
        return any(g.needs_accessible for g in self.guests)

    @property
    def companies(self) -> tuple[str, ...]:
        return tuple(g.company for g in self.guests if g.company)

    def covers_night(self, night: date) -> bool:
        return self.check_in <= night < self.check_out


@dataclass(frozen=True)
class RoomingRow:
    reg_id: str
    name: str
    hotel_id: str
    room_no: str
    check_in: date
    check_out: date


@dataclass(frozen=True)
class ExceptionRecord:
    reg_id: str
    action: str
    reason: str


@dataclass
class SolveResult:
    rooming_rows: list[RoomingRow] = field(default_factory=list)
    exceptions: list[ExceptionRecord] = field(default_factory=list)
    hotel_night_rooms: dict[str, dict[date, int]] = field(default_factory=dict)
    overflow_room_nights: int = 0
    overflow_cost_inr: int = 0
    company_cohesion_stats: dict[str, int] = field(default_factory=dict)

"""Hard-rule invariant verification for generated rooming lists."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from .models import Guest, HotelConfig, RoomingRow, RoomUnit


def validate_solution(
    guests: list[Guest],
    units: list[RoomUnit],
    rows: list[RoomingRow],
    config: HotelConfig,
) -> None:
    """Assert that every hard rule (1-5) and schema constraint holds. Raises AssertionError on failure."""
    guest_by_id = {g.reg_id: g for g in guests}
    row_ids = [r.reg_id for r in rows]
    assert len(row_ids) == len(set(row_ids)), "Duplicate reg_id in rooming_list"
    assert set(row_ids) == set(guest_by_id.keys()), (
        f"Guest mismatch: missing={set(guest_by_id) - set(row_ids)}, "
        f"extra={set(row_ids) - set(guest_by_id)}"
    )

    venue_hotel_id = next(h.hotel_id for h in config.hotels if h.is_venue)
    valid_rooms: dict[tuple[str, str], bool] = {}
    for h in config.hotels:
        for r in h.rooms:
            valid_rooms[(h.hotel_id, r.room_no)] = r.accessible

    mutual_pairs: set[frozenset[str]] = {
        frozenset(g.reg_id for g in u.guests)
        for u in units
        if len(u.guests) == 2
    }

    nights = config.nights
    occupancy: dict[tuple[str, str, date], list[str]] = defaultdict(list)

    for r in rows:
        g = guest_by_id[r.reg_id]
        assert r.check_in == g.check_in and r.check_out == g.check_out, (
            f"Dates altered for {r.reg_id}"
        )
        assert config.first_check_in <= r.check_in < r.check_out <= config.last_check_out, (
            f"Stay out of contract window for {r.reg_id}: {r.check_in}..{r.check_out}"
        )
        if r.hotel_id != config.overflow_hotel_id:
            assert (r.hotel_id, r.room_no) in valid_rooms, (
                f"Invalid room {r.hotel_id}/{r.room_no} for {r.reg_id}"
            )
            if g.needs_accessible:
                assert valid_rooms[(r.hotel_id, r.room_no)] is True, (
                    f"Accessible guest {r.reg_id} placed in non-accessible room {r.room_no}"
                )
        else:
            assert not g.needs_accessible, (
                f"Accessible guest {r.reg_id} placed in OVERFLOW"
            )

        if g.is_speaker:
            assert r.hotel_id == venue_hotel_id, (
                f"Speaker {r.reg_id} placed in {r.hotel_id} instead of {venue_hotel_id}"
            )

        for d in nights:
            if r.check_in <= d < r.check_out:
                occupancy[(r.hotel_id, r.room_no, d)].append(r.reg_id)

    for (hid, room_no, night), occupants in occupancy.items():
        assert len(occupants) <= 2, (
            f"Room {hid}/{room_no} on {night} has {len(occupants)} guests: {occupants}"
        )
        if len(occupants) == 2:
            pair = frozenset(occupants)
            assert pair in mutual_pairs, (
                f"Non-mutual sharing in {hid}/{room_no} on {night}: {occupants}"
            )
        for reg_id in occupants:
            if guest_by_id[reg_id].is_speaker:
                assert len(occupants) == 1, (
                    f"Speaker {reg_id} is sharing {hid}/{room_no} on {night}: {occupants}"
                )

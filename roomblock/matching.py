"""Mutual roommate matching with disambiguation and conflict logging."""

from __future__ import annotations

from .cleaning import normalize_whitespace
from .models import ExceptionRecord, Guest, RoomUnit


def _matches_request(request_str: str, candidate: Guest) -> bool:
    req = normalize_whitespace(request_str).lower()
    if not req:
        return False
    if "@" in req:
        return req in candidate.all_emails

    cand_name = candidate.name.lower()
    if req == cand_name:
        return True

    req_parts = req.split()
    cand_parts = cand_name.split()
    if (
        len(req_parts) == 2
        and len(cand_parts) >= 2
        and req_parts[0] == cand_parts[0]
        and len(req_parts[1].rstrip(".")) == 1
        and cand_parts[1].startswith(req_parts[1].rstrip("."))
    ):
        return True
    if len(req_parts) == 1 and req_parts[0] == cand_parts[0]:
        return True
    return False


def build_room_units(
    guests: list[Guest],
) -> tuple[list[RoomUnit], list[ExceptionRecord]]:
    """Pair mutually requesting non-speaker guests into RoomUnits and log exceptions."""
    by_id = {g.reg_id: g for g in guests}
    candidates_map: dict[str, list[str]] = {}

    for g in guests:
        if not g.roommate_request_raw:
            continue
        matches = [
            other.reg_id
            for other in guests
            if other.reg_id != g.reg_id and _matches_request(g.roommate_request_raw, other)
        ]
        candidates_map[g.reg_id] = matches

    paired: set[str] = set()
    units: list[RoomUnit] = []
    exceptions: list[ExceptionRecord] = []

    for reg_id in sorted(candidates_map):
        if reg_id in paired:
            continue
        cands = candidates_map[reg_id]
        mutual_ids = [
            other_id
            for other_id in cands
            if other_id not in paired and reg_id in candidates_map.get(other_id, [])
        ]

        ga = by_id[reg_id]
        if not mutual_ids:
            if not cands:
                reason = (
                    f"Roommate request '{ga.roommate_request_raw}' did not match any active guest; "
                    "housed solo"
                )
            else:
                target_desc = ", ".join(
                    f"{by_id[c].name} ({c})" for c in sorted(cands)
                )
                reason = (
                    f"Roommate request '{ga.roommate_request_raw}' ({target_desc}) was not mutual; "
                    "housed solo per Rule 3"
                )
            exceptions.append(
                ExceptionRecord(reg_id=reg_id, action="ROOMMATE_UNMATCHED", reason=reason)
            )
            continue

        if len(mutual_ids) > 1:
            # Extremely unlikely: pick deterministically if multiple mutual matches exist.
            mutual_ids.sort()
        partner_id = mutual_ids[0]
        gb = by_id[partner_id]

        if ga.is_speaker or gb.is_speaker:
            paired.add(reg_id)
            paired.add(partner_id)
            speaker_guest = ga if ga.is_speaker else gb
            other_guest = gb if ga.is_speaker else ga
            exceptions.append(
                ExceptionRecord(
                    reg_id=speaker_guest.reg_id,
                    action="ROOMMATE_BLOCKED",
                    reason=(
                        f"Mutual roommate request with {other_guest.name} ({other_guest.reg_id}) "
                        "cannot be honored because speakers require a private room at CB (Rule 4)"
                    ),
                )
            )
            exceptions.append(
                ExceptionRecord(
                    reg_id=other_guest.reg_id,
                    action="ROOMMATE_BLOCKED",
                    reason=(
                        f"Mutual roommate request with speaker {speaker_guest.name} "
                        f"({speaker_guest.reg_id}) cannot be honored; housed solo (Rule 4)"
                    ),
                )
            )
            units.append(RoomUnit(unit_id=ga.reg_id, guests=(ga,)))
            units.append(RoomUnit(unit_id=gb.reg_id, guests=(gb,)))
            continue

        paired.add(reg_id)
        paired.add(partner_id)
        overlaps = max(ga.check_in, gb.check_in) < min(ga.check_out, gb.check_out)
        if not overlaps:
            msg = (
                f"Mutual roommates {ga.name} ({ga.check_in}..{ga.check_out}) and "
                f"{gb.name} ({gb.check_in}..{gb.check_out}) have non-overlapping stays; "
                "assigned to the same room sequentially"
            )
            exceptions.append(ExceptionRecord(reg_id=ga.reg_id, action="INFO", reason=msg))
            exceptions.append(ExceptionRecord(reg_id=gb.reg_id, action="INFO", reason=msg))

        units.append(RoomUnit(unit_id=f"{ga.reg_id}+{gb.reg_id}", guests=(ga, gb)))

    for g in guests:
        if g.reg_id not in paired:
            units.append(RoomUnit(unit_id=g.reg_id, guests=(g,)))

    units.sort(key=lambda u: u.unit_id)
    return units, exceptions

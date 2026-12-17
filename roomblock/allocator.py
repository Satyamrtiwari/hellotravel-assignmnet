"""Constraint-aware hotel & room allocation engine (Rules 1-7)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from .models import HotelConfig, Room, RoomingRow, RoomUnit, SolveResult


def _unit_nights(unit: RoomUnit, nights: tuple[date, ...]) -> tuple[int, ...]:
    return tuple(i for i, d in enumerate(nights) if unit.covers_night(d))


def _can_fit(
    load: list[int], cap: int, night_indices: tuple[int, ...]
) -> bool:
    return all(load[i] + 1 <= cap for i in night_indices)


def _add_load(load: list[int], night_indices: tuple[int, ...], delta: int) -> None:
    for i in night_indices:
        load[i] += delta


def _interval_color_rooms(
    units: list[RoomUnit],
    rooms: tuple[Room, ...],
) -> tuple[dict[str, str], list[RoomUnit]]:
    """
    Exact interval graph coloring on identical rooms.
    Returns (unit_id -> room_no, spillover_units_that_did_not_fit).
    """
    ordered = sorted(units, key=lambda u: (u.check_in, u.check_out, u.unit_id))
    room_free_from: list[date | None] = [None] * len(rooms)
    assigned: dict[str, str] = {}
    spillover: list[RoomUnit] = []

    for unit in ordered:
        placed = False
        for idx, free_from in enumerate(room_free_from):
            if free_from is None or free_from <= unit.check_in:
                room_free_from[idx] = unit.check_out
                assigned[unit.unit_id] = rooms[idx].room_no
                placed = True
                break
        if not placed:
            spillover.append(unit)
    return assigned, spillover


def allocate_rooms(
    units: list[RoomUnit], config: HotelConfig
) -> tuple[list[RoomingRow], SolveResult]:
    """Assign every RoomUnit to a hotel and physical room number, minimizing overflow."""
    nights = config.nights
    num_nights = len(nights)
    venue_hotel_id = next(h.hotel_id for h in config.hotels if h.is_venue)
    hotel_ids = [h.hotel_id for h in config.hotels]
    unit_by_id = {u.unit_id: u for u in units}
    u_nights = {u.unit_id: _unit_nights(u, nights) for u in units}

    std_cap = {h.hotel_id: len(h.standard_rooms) for h in config.hotels}
    acc_cap = {h.hotel_id: len(h.accessible_rooms) for h in config.hotels}

    std_load = {hid: [0] * num_nights for hid in hotel_ids}
    acc_load = {hid: [0] * num_nights for hid in hotel_ids}
    assignment: dict[str, str] = {}

    def eligible_hotels(unit: RoomUnit) -> list[str]:
        if unit.is_speaker:
            return [venue_hotel_id]
        if unit.needs_accessible:
            return [h.hotel_id for h in config.hotels if acc_cap[h.hotel_id] > 0]
        return list(hotel_ids)

    def place_unit(unit: RoomUnit, hid: str) -> None:
        assignment[unit.unit_id] = hid
        if hid == config.overflow_hotel_id:
            return
        pool = acc_load[hid] if unit.needs_accessible else std_load[hid]
        _add_load(pool, u_nights[unit.unit_id], 1)

    def unplace_unit(unit: RoomUnit) -> str:
        hid = assignment.pop(unit.unit_id)
        if hid != config.overflow_hotel_id:
            pool = acc_load[hid] if unit.needs_accessible else std_load[hid]
            _add_load(pool, u_nights[unit.unit_id], -1)
        return hid

    def fits(unit: RoomUnit, hid: str) -> bool:
        if hid not in eligible_hotels(unit):
            return False
        cap = acc_cap[hid] if unit.needs_accessible else std_cap[hid]
        pool = acc_load[hid] if unit.needs_accessible else std_load[hid]
        return _can_fit(pool, cap, u_nights[unit.unit_id])

    # 1. Speakers must go to the venue hotel (CB).
    speakers = sorted(
        [u for u in units if u.is_speaker],
        key=lambda u: (u.check_in, u.check_out, u.unit_id),
    )
    for u in speakers:
        if fits(u, venue_hotel_id):
            place_unit(u, venue_hotel_id)
        else:
            place_unit(u, config.overflow_hotel_id)

    # Track companies that already have a speaker at CB so colleagues prefer CB.
    speaker_companies = {c for u in speakers for c in u.companies}

    # 2. Accessible units go to CB or PG accessible pools.
    accessible_units = sorted(
        [u for u in units if not u.is_speaker and u.needs_accessible],
        key=lambda u: (u.check_in, u.check_out, u.unit_id),
    )
    for u in accessible_units:
        cands = [hid for hid in eligible_hotels(u) if fits(u, hid)]
        if cands:
            # Prefer a hotel where colleagues already sit (or CB if speaker company), else most slack.
            def acc_rank(hid: str) -> tuple[int, int, str]:
                colleague_hits = sum(
                    1
                    for uid, h in assignment.items()
                    if h == hid and set(unit_by_id[uid].companies) & set(u.companies)
                )
                speaker_bonus = 1 if (hid == venue_hotel_id and set(u.companies) & speaker_companies) else 0
                min_slack = min(acc_cap[hid] - acc_load[hid][i] for i in u_nights[u.unit_id])
                return (colleague_hits + speaker_bonus, min_slack, hid)

            best_hid = max(cands, key=acc_rank)
            place_unit(u, best_hid)
        else:
            place_unit(u, config.overflow_hotel_id)

    # 3. Remaining non-speaker, standard units grouped by company for Rule 7.
    remaining = [u for u in units if u.unit_id not in assignment]
    by_company: dict[str, list[RoomUnit]] = defaultdict(list)
    independents: list[RoomUnit] = []
    for u in remaining:
        comps = u.companies
        if comps:
            # Assign unit to its first guest's company bucket (or dominant company).
            by_company[comps[0]].append(u)
        else:
            independents.append(u)

    # Order companies: speaker companies first, then largest groups descending.
    company_order = sorted(
        by_company.keys(),
        key=lambda c: (
            0 if c in speaker_companies else 1,
            -len(by_company[c]),
            c,
        ),
    )

    for comp in company_order:
        comp_units = sorted(
            by_company[comp],
            key=lambda u: (-(u.check_out - u.check_in).days, u.check_in, u.unit_id),
        )
        # Prefer CB if speaker company, otherwise try hotel that fits ALL (or most) of this company.
        preferred_order = sorted(
            hotel_ids,
            key=lambda hid: (
                -(1 if (hid == venue_hotel_id and comp in speaker_companies) else 0),
                -sum(1 for u in comp_units if fits(u, hid)),
                -min(std_cap[hid] - std_load[hid][i] for i in range(num_nights)),
                hid,
            ),
        )
        # Try placing as many units of this company together as possible, starting with best anchor hotel.
        anchor = preferred_order[0]
        for u in comp_units:
            if fits(u, anchor):
                place_unit(u, anchor)
            else:
                cands = [hid for hid in hotel_ids if fits(u, hid)]
                if cands:
                    best_hid = max(
                        cands,
                        key=lambda hid: (
                            sum(
                                1
                                for uid, h in assignment.items()
                                if h == hid and comp in unit_by_id[uid].companies
                            ),
                            min(std_cap[hid] - std_load[hid][i] for i in u_nights[u.unit_id]),
                        ),
                    )
                    place_unit(u, best_hid)
                else:
                    place_unit(u, config.overflow_hotel_id)

    for u in sorted(
        independents,
        key=lambda u: (-(u.check_out - u.check_in).days, u.check_in, u.unit_id),
    ):
        cands = [hid for hid in hotel_ids if fits(u, hid)]
        if cands:
            best_hid = max(
                cands,
                key=lambda hid: (
                    min(std_cap[hid] - std_load[hid][i] for i in u_nights[u.unit_id]),
                    hid,
                ),
            )
            place_unit(u, best_hid)
        else:
            place_unit(u, config.overflow_hotel_id)

    # 4. Repair any OVERFLOW via 1-move or 2-swap among contracted hotels.
    overflow_uids = [
        uid for uid, hid in sorted(assignment.items()) if hid == config.overflow_hotel_id
    ]
    for ov_uid in overflow_uids:
        ov_u = unit_by_id[ov_uid]
        placed = False
        for target_hid in eligible_hotels(ov_u):
            if fits(ov_u, target_hid):
                unplace_unit(ov_u)
                place_unit(ov_u, target_hid)
                placed = True
                break
        if placed:
            continue
        # Try relocating one unit out of target_hid into another hotel to make space for ov_u.
        for target_hid in eligible_hotels(ov_u):
            blockers = [
                unit_by_id[uid]
                for uid, hid in sorted(assignment.items())
                if hid == target_hid and unit_by_id[uid].needs_accessible == ov_u.needs_accessible
                and not unit_by_id[uid].is_speaker
            ]
            for blk in blockers:
                unplace_unit(blk)
                relocated = False
                for alt_hid in eligible_hotels(blk):
                    if alt_hid != target_hid and fits(blk, alt_hid) and fits(ov_u, target_hid):
                        place_unit(blk, alt_hid)
                        unplace_unit(ov_u)
                        place_unit(ov_u, target_hid)
                        relocated = True
                        break
                if relocated:
                    placed = True
                    break
                place_unit(blk, target_hid)
            if placed:
                break

    # 5. Deterministic local search (1-moves and 2-swaps) to maximize Rule 7 without adding overflow.
    comp_hotel_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for uid, hid in assignment.items():
        if hid == config.overflow_hotel_id:
            continue
        for g in unit_by_id[uid].guests:
            if g.company:
                comp_hotel_counts[g.company][hid] += 1

    def score_from_counts() -> tuple[int, int]:
        pairs = 0
        splits = 0
        for hmap in comp_hotel_counts.values():
            active_hotels = 0
            for cnt in hmap.values():
                if cnt > 0:
                    active_hotels += 1
                    pairs += cnt * (cnt - 1) // 2
            if active_hotels > 1:
                splits += active_hotels - 1
        return pairs, -splits

    def adjust_counts(unit: RoomUnit, hid: str, delta: int) -> None:
        if hid == config.overflow_hotel_id:
            return
        for g in unit.guests:
            if g.company:
                comp_hotel_counts[g.company][hid] += delta

    movable = sorted(
        [u for u in units if not u.is_speaker and assignment[u.unit_id] != config.overflow_hotel_id],
        key=lambda u: u.unit_id,
    )
    improved = True
    while improved:
        improved = False
        cur_score = score_from_counts()
        for u in movable:
            if not u.companies:
                continue
            orig_hid = assignment[u.unit_id]
            for cand_hid in eligible_hotels(u):
                if cand_hid == orig_hid:
                    continue
                if not any(comp_hotel_counts[c][cand_hid] > 0 for c in u.companies):
                    continue
                unplace_unit(u)
                if fits(u, cand_hid):
                    adjust_counts(u, orig_hid, -1)
                    adjust_counts(u, cand_hid, 1)
                    new_score = score_from_counts()
                    if new_score > cur_score:
                        place_unit(u, cand_hid)
                        cur_score = new_score
                        orig_hid = cand_hid
                        improved = True
                        continue
                    adjust_counts(u, cand_hid, -1)
                    adjust_counts(u, orig_hid, 1)
                place_unit(u, orig_hid)

        # Try 2-swaps between units in different hotels (same accessibility pool).
        for i, u1 in enumerate(movable):
            h1 = assignment[u1.unit_id]
            for u2 in movable[i + 1 :]:
                h2 = assignment[u2.unit_id]
                if h1 == h2 or u1.needs_accessible != u2.needs_accessible:
                    continue
                if h2 not in eligible_hotels(u1) or h1 not in eligible_hotels(u2):
                    continue
                has_link = any(comp_hotel_counts[c][h2] > 0 for c in u1.companies) or any(
                    comp_hotel_counts[c][h1] > 0 for c in u2.companies
                )
                if not has_link:
                    continue
                unplace_unit(u1)
                unplace_unit(u2)
                if fits(u1, h2) and fits(u2, h1):
                    adjust_counts(u1, h1, -1)
                    adjust_counts(u1, h2, 1)
                    adjust_counts(u2, h2, -1)
                    adjust_counts(u2, h1, 1)
                    new_score = score_from_counts()
                    if new_score > cur_score:
                        place_unit(u1, h2)
                        place_unit(u2, h1)
                        cur_score = new_score
                        h1 = h2
                        improved = True
                        continue
                    adjust_counts(u1, h2, -1)
                    adjust_counts(u1, h1, 1)
                    adjust_counts(u2, h1, -1)
                    adjust_counts(u2, h2, 1)
                place_unit(u1, h1)
                place_unit(u2, h2)

    # 6. Stage 2: Exact Interval Coloring to assign physical room numbers per hotel & pool.
    rooming_rows: list[RoomingRow] = []
    overflow_units: list[RoomUnit] = [
        unit_by_id[uid]
        for uid, hid in sorted(assignment.items())
        if hid == config.overflow_hotel_id
    ]
    hotel_night_rooms: dict[str, dict[date, int]] = {
        hid: {d: 0 for d in nights} for hid in hotel_ids + [config.overflow_hotel_id]
    }

    for hotel in config.hotels:
        hid = hotel.hotel_id
        acc_units = [
            unit_by_id[uid]
            for uid, h in assignment.items()
            if h == hid and unit_by_id[uid].needs_accessible
        ]
        std_units = [
            unit_by_id[uid]
            for uid, h in assignment.items()
            if h == hid and not unit_by_id[uid].needs_accessible
        ]

        acc_room_map, acc_spill = _interval_color_rooms(acc_units, hotel.accessible_rooms)
        std_room_map, std_spill = _interval_color_rooms(std_units, hotel.standard_rooms)
        overflow_units.extend(acc_spill)
        overflow_units.extend(std_spill)

        # If any standard units spilled over while accessible rooms in same hotel were totally free,
        # try packing them into unused accessible rooms before overflow.
        used_acc_rooms = set(acc_room_map.values())
        free_acc_rooms = tuple(r for r in hotel.accessible_rooms if r.room_no not in used_acc_rooms)
        if std_spill and free_acc_rooms:
            still_spill: list[RoomUnit] = []
            extra_map, still_spill = _interval_color_rooms(std_spill, free_acc_rooms)
            std_room_map.update(extra_map)
            # remove rescued from overflow_units
            rescued_ids = set(extra_map.keys())
            overflow_units = [u for u in overflow_units if u.unit_id not in rescued_ids]

        unit_room_map = {**acc_room_map, **std_room_map}
        room_nights_used: dict[str, set[date]] = defaultdict(set)
        for uid, room_no in unit_room_map.items():
            unit = unit_by_id[uid]
            for d in nights:
                if unit.covers_night(d):
                    room_nights_used[room_no].add(d)
            for g in unit.guests:
                rooming_rows.append(
                    RoomingRow(
                        reg_id=g.reg_id,
                        name=g.name,
                        hotel_id=hid,
                        room_no=room_no,
                        check_in=g.check_in,
                        check_out=g.check_out,
                    )
                )
        for occupied_dates in room_nights_used.values():
            for d in occupied_dates:
                hotel_night_rooms[hid][d] += 1

    # Pack any overflow units with exact interval coloring too so overflow room-nights are minimal.
    overflow_room_nights = 0
    if overflow_units:
        ordered_ov = sorted(overflow_units, key=lambda u: (u.check_in, u.check_out, u.unit_id))
        ov_free_from: list[date] = []
        ov_labels: list[str] = []
        ov_nights_used: dict[str, set[date]] = defaultdict(set)
        for u in ordered_ov:
            chosen_label = None
            for idx, free_from in enumerate(ov_free_from):
                if free_from <= u.check_in:
                    ov_free_from[idx] = u.check_out
                    chosen_label = ov_labels[idx]
                    break
            if chosen_label is None:
                chosen_label = f"OV-{len(ov_labels) + 1:03d}"
                ov_labels.append(chosen_label)
                ov_free_from.append(u.check_out)
            for d in nights:
                if u.covers_night(d):
                    ov_nights_used[chosen_label].add(d)
            for g in u.guests:
                rooming_rows.append(
                    RoomingRow(
                        reg_id=g.reg_id,
                        name=g.name,
                        hotel_id=config.overflow_hotel_id,
                        room_no=chosen_label,
                        check_in=g.check_in,
                        check_out=g.check_out,
                    )
                )
        for occupied_dates in ov_nights_used.values():
            for d in occupied_dates:
                hotel_night_rooms[config.overflow_hotel_id][d] += 1
                overflow_room_nights += 1

    rooming_rows.sort(key=lambda r: r.reg_id)

    # Compute final company cohesion stats.
    comp_hotels: dict[str, set[str]] = defaultdict(set)
    guest_company = {g.reg_id: g.company for u in units for g in u.guests}
    for row in rooming_rows:
        comp = guest_company.get(row.reg_id)
        if comp:
            comp_hotels[comp].add(row.hotel_id)
    multi_hotel_companies = sum(1 for hs in comp_hotels.values() if len(hs) > 1)
    single_hotel_companies = sum(1 for hs in comp_hotels.values() if len(hs) == 1)

    result = SolveResult(
        rooming_rows=rooming_rows,
        hotel_night_rooms=hotel_night_rooms,
        overflow_room_nights=overflow_room_nights,
        overflow_cost_inr=overflow_room_nights * config.overflow_rate_inr,
        company_cohesion_stats={
            "total_companies": len(comp_hotels),
            "kept_in_single_hotel": single_hotel_companies,
            "split_across_hotels": multi_hotel_companies,
        },
    )
    return rooming_rows, result

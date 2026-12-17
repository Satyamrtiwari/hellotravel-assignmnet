"""CLI entrypoint for RoomBlock rooming list generator."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from roomblock.allocator import allocate_rooms
from roomblock.cleaning import clean_registrations, load_hotels
from roomblock.matching import build_room_units
from roomblock.models import ExceptionRecord, HotelConfig, SolveResult
from roomblock.validator import validate_solution


def solve(
    registrations_path: Path, hotels_path: Path, out_dir: Path
) -> tuple[SolveResult, HotelConfig]:
    config = load_hotels(hotels_path)
    guests, clean_exceptions = clean_registrations(registrations_path, config)
    units, match_exceptions = build_room_units(guests)
    rooming_rows, result = allocate_rooms(units, config)

    validate_solution(guests, units, rooming_rows, config)

    all_exceptions = sorted(
        clean_exceptions + match_exceptions,
        key=lambda e: (e.reg_id, e.action, e.reason),
    )
    result.exceptions = all_exceptions

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_rooming_csv(out_dir / "rooming_list.csv", rooming_rows)
    _write_exceptions_csv(out_dir / "exceptions.csv", all_exceptions)
    return result, config


def _write_rooming_csv(path: Path, rows: list) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["reg_id", "name", "hotel_id", "room_no", "check_in", "check_out"])
        for r in rows:
            writer.writerow(
                [
                    r.reg_id,
                    r.name,
                    r.hotel_id,
                    r.room_no,
                    r.check_in.isoformat(),
                    r.check_out.isoformat(),
                ]
            )


def _write_exceptions_csv(path: Path, exceptions: list[ExceptionRecord]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["reg_id", "action", "reason"])
        for ex in exceptions:
            writer.writerow([ex.reg_id, ex.action, ex.reason])


def format_summary(result: SolveResult, config: HotelConfig) -> str:
    nights = config.nights
    header = "Hotel    | Cap | " + " | ".join(d.strftime("%b %d") for d in nights)
    sep = "-" * len(header)
    lines = [
        f"=== {config.event} — RoomBlock Summary ===",
        f"Guests housed: {len(result.rooming_rows)}",
        f"Exceptions logged: {len(result.exceptions)}",
        "",
        header,
        sep,
    ]
    for h in config.hotels:
        counts = " | ".join(
            f"{result.hotel_night_rooms[h.hotel_id][d]:>6}" for d in nights
        )
        lines.append(f"{h.hotel_id:<8} | {h.total_rooms:>3} | {counts}")
    ov_id = config.overflow_hotel_id
    ov_counts = " | ".join(f"{result.hotel_night_rooms[ov_id][d]:>6}" for d in nights)
    lines.append(f"{ov_id:<8} | inf | {ov_counts}")
    lines.extend(
        [
            sep,
            f"Overflow room-nights: {result.overflow_room_nights}",
            f"Total overflow cost:  INR {result.overflow_cost_inr:,}",
            (
                "Company cohesion (Rule 7): "
                f"{result.company_cohesion_stats['kept_in_single_hotel']}/"
                f"{result.company_cohesion_stats['total_companies']} companies in a single hotel "
                f"({result.company_cohesion_stats['split_across_hotels']} split)"
            ),
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate hotel rooming list and exceptions log from summit registrations."
    )
    parser.add_argument("registrations", type=Path, help="Path to registrations.csv")
    parser.add_argument("hotels", type=Path, help="Path to hotels.json")
    parser.add_argument("out_dir", type=Path, help="Output directory for CSV files")
    args = parser.parse_args()

    result, config = solve(args.registrations, args.hotels, args.out_dir)
    print(format_summary(result, config))


if __name__ == "__main__":
    main()

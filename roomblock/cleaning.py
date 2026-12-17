"""Input loading, data cleaning, deduplication, and normalization."""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from .models import ExceptionRecord, Guest, Hotel, HotelConfig, Room

TEST_NAMES = {
    "asdf",
    "test test",
    "test user",
    "demo attendee",
    "registration test - ignore",
}
TEST_COMPANIES = {"asdf", "test"}
TEST_PHONES = {"9999999999", "9000000000", "1234567890"}
TEST_EMAILS = {"asdf@asdf.com", "ops@konkansummit.in", "test@konkansummit.in"}

NO_ACCOMMODATION_VALUES = {
    "n",
    "no",
    "false",
    "0",
    "not needed",
    "no - local",
    "no, i live in panjim",
}
YES_ACCOMMODATION_VALUES = {"y", "yes", "yes please", "true", "1"}

ACCESSIBILITY_KEYWORDS = (
    "wheelchair",
    "mobility",
    "step-free",
    "stairs",
    "crutches",
    "roll-in",
    "accessible",
)

COMPANY_ALIASES = {
    "ani technologies (ola)": "Ola",
    "ola": "Ola",
    "atlassian": "Atlassian",
    "brightlane ai": "Brightlane AI",
    "browserstack": "BrowserStack",
    "bundl technologies (swiggy)": "Swiggy",
    "swiggy": "Swiggy",
    "cred": "CRED",
    "dreamplug (cred)": "CRED",
    "codebuddy labs": "Codebuddy Labs",
    "freshworks": "Freshworks",
    "freshworks inc.": "Freshworks",
    "goa university": "Goa University",
    "groww": "Groww",
    "hasura": "Hasura",
    "infosys": "Infosys",
    "infosys limited": "Infosys",
    "infosys ltd": "Infosys",
    "juspay": "Juspay",
    "meesho": "Meesho",
    "northstar analytics": "Northstar Analytics",
    "persistent": "Persistent Systems",
    "persistent systems": "Persistent Systems",
    "persistent systems ltd": "Persistent Systems",
    "phonepe": "PhonePe",
    "phonepe pvt ltd": "PhonePe",
    "pixelwise studio": "Pixelwise Studio",
    "postman": "Postman",
    "postman inc": "Postman",
    "quanta bits": "Quanta Bits",
    "razorpay": "Razorpay",
    "razorpay software pvt ltd": "Razorpay",
    "student - bits goa": "BITS Goa",
    "student - nit goa": "NIT Goa",
    "tcs": "TCS",
    "tata consultancy services": "TCS",
    "tata consultancy services ltd": "TCS",
    "thoughtworks": "Thoughtworks",
    "thoughtworks india": "Thoughtworks",
    "tidepool software": "Tidepool Software",
    "wipro": "Wipro",
    "wipro ltd": "Wipro",
    "zerodha": "Zerodha",
    "zerodha broking": "Zerodha",
    "zoho": "Zoho",
    "zoho corp": "Zoho",
}
INDEPENDENT_AFFILIATIONS = {
    "",
    "freelance",
    "independent consultant",
    "self-employed",
}


def load_hotels(path: Path) -> HotelConfig:
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)

    window = data["contract_window"]
    hotels = tuple(
        Hotel(
            hotel_id=h["hotel_id"],
            name=h["name"],
            is_venue=bool(h.get("is_venue", False)),
            distance_to_venue_min=int(h.get("distance_to_venue_min", 0)),
            rooms=tuple(
                Room(room_no=r["room_no"], accessible=bool(r.get("accessible", False)))
                for r in h["rooms"]
            ),
        )
        for h in data["hotels"]
    )
    overflow = data["overflow"]
    return HotelConfig(
        event=data["event"],
        first_check_in=date.fromisoformat(window["first_check_in"]),
        last_check_out=date.fromisoformat(window["last_check_out"]),
        hotels=hotels,
        overflow_hotel_id=overflow["hotel_id"],
        overflow_name=overflow["name"],
        overflow_rate_inr=int(overflow["rate_inr_per_room_night"]),
    )


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def normalize_phone_10(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    return digits[-10:] if len(digits) >= 10 else digits


def normalize_company(company: str) -> str | None:
    cleaned = normalize_whitespace(company).lower()
    if cleaned in INDEPENDENT_AFFILIATIONS:
        return None
    if cleaned in COMPANY_ALIASES:
        return COMPANY_ALIASES[cleaned]
    return normalize_whitespace(company)


def parse_submitted_at(raw: str) -> datetime:
    return datetime.strptime(raw.strip(), "%Y-%m-%d %H:%M")


def parse_date_flexible(raw: str, default_year: int = 2027) -> date | None:
    text = normalize_whitespace(raw)
    if not text:
        return None
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", text, flags=re.IGNORECASE)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            pass
    has_year = bool(re.search(r"\b20\d{2}\b", cleaned))
    with_year = cleaned if has_year else f"{cleaned} {default_year}"
    for fmt in ("%d %B %Y", "%d %b %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(with_year, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Unparseable date string: {raw!r}")


def is_test_registration(row: dict[str, str]) -> bool:
    name = normalize_whitespace(row["full_name"]).lower()
    email = row["email"].strip().lower()
    company = normalize_whitespace(row["company"]).lower()
    phone = normalize_phone_10(row["phone"])
    if name in TEST_NAMES or email in TEST_EMAILS or email.startswith("qa+"):
        return True
    if company in TEST_COMPANIES or phone in TEST_PHONES:
        return True
    return False


def _pick_display_name(group: list[dict[str, str]]) -> str:
    """Prefer the fullest, properly-cased name across a person's submissions."""
    candidates = [normalize_whitespace(r["full_name"]) for r in group if r["full_name"].strip()]
    best = max(
        candidates,
        key=lambda n: (
            not n.endswith("."),
            n != n.lower() and n != n.upper(),
            len(n),
        ),
    )
    return best


def _notes_exclude_reason(notes: str) -> str | None:
    low = notes.strip().lower()
    if not low:
        return None
    if any(
        phrase in low
        for phrase in (
            "please cancel",
            "pls cancel",
            "cancel -",
            "won't be able to attend",
            "can't make it",
        )
    ):
        return f"Cancellation requested in notes: '{notes.strip()}'"
    if "parents' place" in low or "parents place" in low:
        return (
            f"Self-arranged accommodation indicated in notes ('{notes.strip()}'); "
            "excluded from hotel block (ops: confirm no backup room needed)"
        )
    return None


def _needs_accommodation(raw: str) -> bool:
    val = normalize_whitespace(raw).lower()
    if val in YES_ACCOMMODATION_VALUES:
        return True
    if val in NO_ACCOMMODATION_VALUES or val.startswith("no"):
        return False
    raise ValueError(f"Unrecognized accommodation_needed value: {raw!r}")


def _needs_accessible_room(raw: str) -> bool:
    low = raw.strip().lower()
    return any(kw in low for kw in ACCESSIBILITY_KEYWORDS)


def clean_registrations(
    csv_path: Path, config: HotelConfig
) -> tuple[list[Guest], list[ExceptionRecord]]:
    """Read registrations CSV, clean/deduplicate rows, and return active guests + exceptions."""
    with csv_path.open(encoding="utf-8", newline="") as fh:
        raw_rows = list(csv.DictReader(fh))

    exceptions: list[ExceptionRecord] = []
    valid_rows: list[dict[str, str]] = []
    for row in raw_rows:
        if is_test_registration(row):
            exceptions.append(
                ExceptionRecord(
                    reg_id=row["reg_id"].strip(),
                    action="EXCLUDED",
                    reason=(
                        f"Test/dummy submission ({normalize_whitespace(row['full_name'])}, "
                        f"{row['email'].strip()})"
                    ),
                )
            )
            continue
        valid_rows.append(row)

    # Deduplicate using Union-Find across normalized email and (normalized_name, 10-digit phone).
    n = len(valid_rows)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_email: dict[str, list[int]] = defaultdict(list)
    by_name_phone: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx, row in enumerate(valid_rows):
        email = row["email"].strip().lower()
        name = normalize_whitespace(row["full_name"]).lower()
        phone = normalize_phone_10(row["phone"])
        if email:
            by_email[email].append(idx)
        if name and phone:
            by_name_phone[(name, phone)].append(idx)

    for indices in list(by_email.values()) + list(by_name_phone.values()):
        for idx in indices[1:]:
            union(indices[0], idx)

    groups: dict[int, list[dict[str, str]]] = defaultdict(list)
    for idx in range(n):
        groups[find(idx)].append(valid_rows[idx])

    guests: list[Guest] = []
    default_year = config.first_check_in.year

    for group in groups.values():
        group.sort(key=lambda r: (parse_submitted_at(r["submitted_at"]), r["reg_id"]))
        latest = group[-1]
        latest_id = latest["reg_id"].strip()

        for old in group[:-1]:
            exceptions.append(
                ExceptionRecord(
                    reg_id=old["reg_id"].strip(),
                    action="DEDUPLICATED",
                    reason=f"Duplicate submission superseded by {latest_id} ({latest['submitted_at'].strip()})",
                )
            )

        status_raw = latest["status"].strip()
        if "cancel" in status_raw.lower():
            exceptions.append(
                ExceptionRecord(
                    reg_id=latest_id,
                    action="EXCLUDED",
                    reason=f"Registration status is '{status_raw}'",
                )
            )
            continue

        note_reason = _notes_exclude_reason(latest["notes"])
        if note_reason:
            exceptions.append(
                ExceptionRecord(reg_id=latest_id, action="EXCLUDED", reason=note_reason)
            )
            continue

        if not _needs_accommodation(latest["accommodation_needed"]):
            exceptions.append(
                ExceptionRecord(
                    reg_id=latest_id,
                    action="EXCLUDED",
                    reason=f"No accommodation needed ('{latest['accommodation_needed'].strip()}')",
                )
            )
            continue

        try:
            ci = parse_date_flexible(latest["check_in"], default_year)
            co = parse_date_flexible(latest["check_out"], default_year)
        except ValueError as exc:
            exceptions.append(
                ExceptionRecord(reg_id=latest_id, action="EXCLUDED", reason=str(exc))
            )
            continue

        if ci is None or co is None:
            exceptions.append(
                ExceptionRecord(
                    reg_id=latest_id,
                    action="EXCLUDED",
                    reason="Accommodation requested but check-in or check-out date is missing",
                )
            )
            continue

        if ci > co:
            exceptions.append(
                ExceptionRecord(
                    reg_id=latest_id,
                    action="CORRECTED",
                    reason=f"Swapped reversed check-in/check-out dates ({ci} -> {co} became {co} -> {ci})",
                )
            )
            ci, co = co, ci

        clamped_ci = max(ci, config.first_check_in)
        clamped_co = min(co, config.last_check_out)
        if clamped_ci >= clamped_co:
            exceptions.append(
                ExceptionRecord(
                    reg_id=latest_id,
                    action="EXCLUDED",
                    reason=(
                        f"Stay {ci}..{co} has zero nights inside contract window "
                        f"{config.first_check_in}..{config.last_check_out}"
                    ),
                )
            )
            continue

        if clamped_ci != ci or clamped_co != co:
            exceptions.append(
                ExceptionRecord(
                    reg_id=latest_id,
                    action="ADJUSTED",
                    reason=(
                        f"Clamped stay {ci}..{co} to contract window {clamped_ci}..{clamped_co} "
                        "(extra nights are attendee's own arrangement)"
                    ),
                )
            )

        ticket = normalize_whitespace(latest["ticket_type"])
        all_emails = frozenset(
            r["email"].strip().lower() for r in group if r["email"].strip()
        )
        guests.append(
            Guest(
                reg_id=latest_id,
                submitted_at=parse_submitted_at(latest["submitted_at"]),
                name=_pick_display_name(group),
                primary_email=latest["email"].strip().lower(),
                all_emails=all_emails,
                phone_10=normalize_phone_10(latest["phone"]),
                company=normalize_company(latest["company"]),
                ticket_type=ticket,
                is_speaker="speaker" in ticket.lower(),
                needs_accessible=_needs_accessible_room(latest["accessibility_needs"]),
                check_in=clamped_ci,
                check_out=clamped_co,
                roommate_request_raw=normalize_whitespace(latest["roommate_request"]),
            )
        )

    guests.sort(key=lambda g: g.reg_id)
    return guests, exceptions

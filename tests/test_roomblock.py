"""Unit and integration tests for RoomBlock."""

from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path

from roomblock.cleaning import (
    is_test_registration,
    normalize_company,
    parse_date_flexible,
)
from solve import solve

REPO_DIR = Path(__file__).resolve().parent.parent


class CleaningTests(unittest.TestCase):
    def test_date_parsing_formats(self) -> None:
        self.assertEqual(parse_date_flexible("2027-02-04"), date(2027, 2, 4))
        self.assertEqual(parse_date_flexible("04/02/2027"), date(2027, 2, 4))
        self.assertEqual(parse_date_flexible("04-02-2027"), date(2027, 2, 4))
        self.assertEqual(parse_date_flexible("4th Feb"), date(2027, 2, 4))
        self.assertEqual(parse_date_flexible("Feb 4"), date(2027, 2, 4))
        self.assertEqual(parse_date_flexible("4 February"), date(2027, 2, 4))
        self.assertEqual(parse_date_flexible("7 Feb 2027"), date(2027, 2, 7))
        self.assertIsNone(parse_date_flexible("   "))

    def test_test_detection_avoids_false_positive(self) -> None:
        real_row = {
            "full_name": "Priya Testani",
            "email": "priya.testani@thoughtworks.com",
            "company": "Thoughtworks",
            "phone": "9278237929",
        }
        fake_row = {
            "full_name": "Registration Test - IGNORE",
            "email": "ops@konkansummit.in",
            "company": "Konkan Summit",
            "phone": "9999999999",
        }
        self.assertFalse(is_test_registration(real_row))
        self.assertTrue(is_test_registration(fake_row))

    def test_company_normalization(self) -> None:
        self.assertEqual(normalize_company("Bundl Technologies (Swiggy)"), "Swiggy")
        self.assertEqual(normalize_company("Infosys Limited"), "Infosys")
        self.assertEqual(normalize_company("Dreamplug (CRED)"), "CRED")
        self.assertIsNone(normalize_company("Independent consultant"))
        self.assertIsNone(normalize_company("Freelance"))


class IntegrationTests(unittest.TestCase):
    def test_real_dataset_end_to_end_and_determinism(self) -> None:
        reg_path = REPO_DIR / "registrations.csv"
        hotels_path = REPO_DIR / "hotels.json"

        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            out1, out2 = Path(d1), Path(d2)
            res1, _ = solve(reg_path, hotels_path, out1)
            res2, _ = solve(reg_path, hotels_path, out2)

            self.assertEqual(len(res1.rooming_rows), 263)
            self.assertEqual(res1.overflow_room_nights, 0)
            self.assertEqual(res1.overflow_cost_inr, 0)

            # Byte-for-byte determinism check.
            self.assertEqual(
                (out1 / "rooming_list.csv").read_text(encoding="utf-8"),
                (out2 / "rooming_list.csv").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out1 / "exceptions.csv").read_text(encoding="utf-8"),
                (out2 / "exceptions.csv").read_text(encoding="utf-8"),
            )

            # Verify Priya Testani was kept and parents' place / test rows excluded.
            with (out1 / "rooming_list.csv").open(encoding="utf-8") as fh:
                housed = {r["reg_id"]: r for r in csv.DictReader(fh)}
            self.assertIn("KTS-1148", housed)
            self.assertNotIn("KTS-1160", housed)
            self.assertNotIn("KTS-1305", housed)
            self.assertNotIn("KTS-1022", housed)
            self.assertNotIn("KTS-1111", housed)

            # Swapped dates corrected for KTS-1204 (Varun Nair) -> 2027-02-04..2027-02-07.
            self.assertEqual(housed["KTS-1204"]["check_in"], "2027-02-04")
            self.assertEqual(housed["KTS-1204"]["check_out"], "2027-02-07")

            # Speaker Kriti Chopra (KTS-1070) must be solo in CB, separate from Rhea Bose (KTS-1010).
            self.assertEqual(housed["KTS-1070"]["hotel_id"], "CB")
            self.assertNotEqual(housed["KTS-1070"]["room_no"], housed["KTS-1010"]["room_no"])

    def test_synthetic_overflow_and_disambiguation(self) -> None:
        hotels_json = """{
            "event": "Test Event",
            "contract_window": {"first_check_in": "2027-02-03", "last_check_out": "2027-02-07"},
            "hotels": [
                {
                    "hotel_id": "CB",
                    "name": "Venue",
                    "is_venue": true,
                    "distance_to_venue_min": 0,
                    "rooms": [
                        {"room_no": "CB-101", "accessible": true},
                        {"room_no": "CB-102", "accessible": false}
                    ]
                }
            ],
            "overflow": {
                "hotel_id": "OVERFLOW",
                "name": "City Stay",
                "distance_to_venue_min": 20,
                "rate_inr_per_room_night": 9500
            }
        }"""
        reg_csv = "\n".join(
            [
                "reg_id,submitted_at,full_name,email,phone,company,ticket_type,accommodation_needed,check_in,check_out,roommate_request,accessibility_needs,notes,status",
                "T-1,2026-11-01 10:00,Asha Rao,asha@x.com,9111111111,Acme,Speaker,Yes,2027-02-04,2027-02-06,,None,,Confirmed",
                "T-2,2026-11-01 10:05,Bina Rao,bina@x.com,9222222222,Acme,Delegate,Yes,2027-02-04,2027-02-06,,Wheelchair user,,Confirmed",
                "T-3,2026-11-01 10:10,Chitra Sen,chitra@x.com,9333333333,Acme,Delegate,Yes,2027-02-04,2027-02-06,Dev K,Nut allergy,,Confirmed",
                "T-4,2026-11-01 10:15,Dev Kumar,dev@x.com,9444444444,Acme,Delegate,Yes,2027-02-04,2027-02-06,chitra@x.com,NA,,Confirmed",
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            reg_p = tdir / "reg.csv"
            hot_p = tdir / "hotels.json"
            out_p = tdir / "out"
            reg_p.write_text(reg_csv, encoding="utf-8")
            hot_p.write_text(hotels_json, encoding="utf-8")

            res, _ = solve(reg_p, hot_p, out_p)
            # CB has 1 accessible (Bina) + 1 standard (Asha Speaker), so mutual pair (Chitra+Dev)
            # shares 1 overflow room for 2 nights -> 2 overflow room-nights = INR 19,000.
            self.assertEqual(res.overflow_room_nights, 2)
            self.assertEqual(res.overflow_cost_inr, 19000)
            by_id = {r.reg_id: r for r in res.rooming_rows}
            self.assertEqual(by_id["T-1"].room_no, "CB-102")
            self.assertEqual(by_id["T-2"].room_no, "CB-101")
            self.assertEqual(by_id["T-3"].hotel_id, "OVERFLOW")
            self.assertEqual(by_id["T-3"].room_no, by_id["T-4"].room_no)


if __name__ == "__main__":
    unittest.main()

"""Tool logic on the bundled EPD snapshot and demo takeoff (no VIKTOR, no LLM)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from epd_agent.materials import read_takeoff
from epd_agent.session import MatchingSession, ToolError, epd_index

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "takeoff.bhom.json"


def new_session() -> MatchingSession:
    return MatchingSession.from_materials("t", "demo", read_takeoff(SAMPLE))


def first(session: MatchingSession, material: str, queries: list[str], text: str) -> str:
    result = session.search_epds(material, queries)
    return next(c["catalog_id"] for c in result["candidates"] if text in c["name"])


class Snapshot(unittest.TestCase):
    def test_snapshot_loads_every_epd(self) -> None:
        self.assertEqual(len(epd_index().records), 2273)

    def test_demo_takeoff(self) -> None:
        session = new_session()
        self.assertEqual(len(session.materials), 16)
        self.assertIn("Steel open-web joist", session.materials)


class Tools(unittest.TestCase):
    def test_search_merges_queries_and_lists_only_convertible_units(self) -> None:
        session = new_session()
        result = session.search_epds("Steel open-web joist", ["open web steel joist", "SJI joist"])
        ids = [c["catalog_id"] for c in result["candidates"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(c["quantity_type"] in ("Mass", "Volume") for c in result["candidates"]))
        joist = next(c for c in result["candidates"] if c["name"] == "Open Web Steel Joists - SJI")
        self.assertEqual(len(joist["found_by"]), 2)
        self.assertLess(len(json.dumps(result)), 8000)

    def test_propose_computes_carbon_from_revit_density(self) -> None:
        session = new_session()
        cid = first(session, "Concrete C32/40 in-situ", ["In-Situ Concrete 32/40 MPa"], "32/40")
        saved = session.propose_epd("Concrete C32/40 in-situ", cid, "exact class", "high")["saved"]
        m = session.materials["Concrete C32/40 in-situ"]
        self.assertAlmostEqual(saved["kg_co2e"], m["volume_m3"] * m["density_kg_m3"] * saved["a1toa3"], delta=1)
        self.assertEqual(saved["density_source"], "Revit")
        self.assertEqual(session.status()["proposed"], 1)

    def test_update_proposal_patches_density_without_new_search(self) -> None:
        session = new_session()
        name = "Concrete C32/40 in-situ"
        cid = first(session, name, ["In-Situ Concrete 32/40 MPa"], "32/40")
        session.propose_epd(name, cid, "exact class", "high")
        before = dict(session.proposals[name])
        record = session.update_proposal(name, density_kg_m3=2500, reason="engineer value")
        after = session.proposals[name]
        self.assertEqual(after["catalog_id"], before["catalog_id"])
        self.assertEqual((after["density_kg_m3"], after["density_source"]), (2500.0, "engineer"))
        self.assertIn("engineer value", after["reason"])
        self.assertEqual(record["material"], name)
        with self.assertRaises(ToolError):
            session.update_proposal("Steel open-web joist", density_kg_m3=7850)  # no proposal yet
        with self.assertRaises(ToolError):
            session.update_proposal(name)  # nothing to change

    def test_engineer_lists_candidates_and_chooses_one(self) -> None:
        session = new_session()
        name = "Clay brick masonry"
        listed = session.search_epds(name, ["clay brick", "fired brick masonry"])["candidates"]
        self.assertTrue(listed)
        pick = listed[-1]["catalog_id"]
        record = session.choose_epd(name, pick, "the engineer prefers this dataset")
        self.assertEqual(session.proposals[name]["catalog_id"], pick)
        self.assertTrue(session.proposals[name]["reason"].startswith("Engineer's choice:"))
        self.assertEqual(record["status"], "matched")
        with self.assertRaises(ToolError):  # only ids from a search
            session.choose_epd(name, epd_index().records[0].catalog_id, "x")
        with self.assertRaises(ToolError):  # the engineer's reason is required
            session.choose_epd(name, pick, " ")

    def test_rejects_unseen_ids_bad_names_and_confidence(self) -> None:
        session = new_session()
        some_id = epd_index().records[0].catalog_id
        with self.assertRaises(ToolError):
            session.propose_epd("Steel", some_id, "x", "high")
        with self.assertRaises(ToolError):
            session.search_epds("Not a material", ["steel"])
        with self.assertRaises(ToolError):
            session.search_epds("Steel", ["a"] * 7)
        cid = first(session, "Steel", ["steel section"], "ection")
        with self.assertRaises(ToolError):
            session.propose_epd("Steel", cid, "x", "certain")

    def test_source_filter(self) -> None:
        session = new_session()
        result = session.search_epds("Glulam GL28h", ["glulam"], source="ICE")
        self.assertTrue(result["candidates"])
        self.assertTrue(all(c["dataset"].startswith("ICE/") for c in result["candidates"]))
        with self.assertRaises(ToolError):
            session.search_epds("Glulam GL28h", ["glulam"], source="Nope")

    def test_round_trip(self) -> None:
        session = new_session()
        session.search_epds("Steel", ["steel section"])
        again = MatchingSession.from_dict(json.loads(json.dumps(session.to_dict())))
        self.assertEqual(again.seen, session.seen)
        self.assertEqual(again.search_calls, 1)


if __name__ == "__main__":
    unittest.main()


class Spread(unittest.TestCase):
    QUARTZ_CLT = "1194f6fa-8000-47df-8570-e605ae611f8c"  # -1.15 kgCO2e/kg
    BOVERKET_CLT = "b0bf12e1-d7e2-4132-ab81-5bba742546a0"  # -0.32 kgCO2e/kg

    def searched(self) -> MatchingSession:
        session = new_session()
        session.seen["CLT panel"] = [self.QUARTZ_CLT, self.BOVERKET_CLT]
        return session

    def test_wide_shortlist_lowers_high_confidence(self) -> None:
        session = self.searched()
        out = session.propose_epd("CLT panel", self.QUARTZ_CLT, "CLT", "high", alternatives=[self.BOVERKET_CLT])
        self.assertEqual(out["saved"]["confidence"], "medium")
        self.assertGreater(out["saved"]["spread_pct"], 30)
        self.assertIn("note", out)

    def test_no_alternatives_keeps_confidence(self) -> None:
        session = self.searched()
        out = session.propose_epd("CLT panel", self.QUARTZ_CLT, "CLT", "high", alternatives=[])
        self.assertEqual(out["saved"]["confidence"], "high")
        self.assertIsNone(out["saved"]["spread_pct"])

    def test_alternatives_must_have_been_searched(self) -> None:
        session = self.searched()
        with self.assertRaises(ToolError):
            session.propose_epd("CLT panel", self.QUARTZ_CLT, "CLT", "high", alternatives=["made-up"])

    def test_adopt_keeps_alternatives(self) -> None:
        session = self.searched()
        session.propose_epd("CLT panel", self.QUARTZ_CLT, "CLT", "medium", alternatives=[self.BOVERKET_CLT])
        fresh = new_session()
        fresh.adopt(session)
        self.assertEqual(fresh.proposals["CLT panel"]["alternatives"], [self.BOVERKET_CLT])


class SpecificCodes(unittest.TestCase):
    def test_coded_variant_needs_confirmation(self) -> None:
        session = new_session()
        pav = first(session, "Concrete, Cast-in-Place gray", ["In-Situ Concrete PAV1"], "PAV1")
        with self.assertRaises(ToolError):
            session.propose_epd("Concrete, Cast-in-Place gray", pav, "in-situ", "medium", alternatives=[])
        out = session.propose_epd("Concrete, Cast-in-Place gray", pav, "PAV1 = paving mix", "low",
                                  alternatives=[], specific_ok=True)
        self.assertEqual(out["saved"]["epd_name"], "In-Situ Concrete - PAV1")

    def test_codes_in_the_revit_data_are_fine(self) -> None:
        session = new_session()
        cid = first(session, "Concrete C28/35 in-situ", ["In-Situ Concrete 28/35 MPa"], "28/35")
        session.propose_epd("Concrete C28/35 in-situ", cid, "class match", "high", alternatives=[])
        screed = first(session, "Cement floor screed", ["floor screed cement"], "17%")
        session.propose_epd("Cement floor screed", screed, "Revit comment says < 17 % cement", "high", alternatives=[])


class Groups(unittest.TestCase):
    def test_demo_splits_by_category(self) -> None:
        session = new_session()
        pieces = dict(session.groups(list(session.materials)))
        self.assertEqual(set(pieces), {"Concrete", "Steel", "Wood", "Other"})
        self.assertIn("Cement floor screed", pieces["Concrete"])  # Generic class, concrete structural type
        self.assertEqual(sorted(pieces["Other"]), ["Clay brick masonry", "Gypsum plasterboard", "Stone wool insulation"])
        self.assertEqual(sum(len(v) for v in pieces.values()), 16)

    def test_large_categories_are_chunked(self) -> None:
        session = new_session()
        pieces = session.groups(list(session.materials), max_size=2)
        self.assertTrue(all(len(members) <= 2 for _, members in pieces))
        self.assertIn("Concrete 1", dict(pieces))


class Records(unittest.TestCase):
    def test_status_and_record_per_material(self) -> None:
        session = new_session()
        cid = first(session, "Concrete C28/35 in-situ", ["In-Situ Concrete 28/35 MPa"], "28/35")
        session.failures["Steel"] = "LLM request failed"
        session.propose_epd("Concrete C28/35 in-situ", cid, "class match", "high", alternatives=[])
        self.assertEqual(session.status_of("Concrete C28/35 in-situ"), "matched")
        self.assertEqual(session.status_of("Steel"), "failed")
        self.assertEqual(session.status_of("CLT panel"), "pending")
        record = session.record("Concrete C28/35 in-situ")
        self.assertEqual(record["status"], "matched")
        self.assertEqual(record["category"], "Concrete")
        self.assertEqual(session.status()["failed"], {"Steel": "LLM request failed"})
        json.dumps(record)  # storable

    def test_old_saved_sessions_still_load(self) -> None:
        data = new_session().to_dict()
        data.pop("failures")
        data["retired_field"] = 1
        self.assertEqual(MatchingSession.from_dict(data).failures, {})


class Summary(unittest.TestCase):
    def test_confidence_summary_counts_for_the_agent(self) -> None:
        session = new_session()
        cid = first(session, "Concrete C28/35 in-situ", ["In-Situ Concrete 28/35 MPa"], "28/35")
        session.propose_epd("Concrete C28/35 in-situ", cid, "class match", "high", alternatives=[])
        cid = first(session, "Concrete C32/40 in-situ", ["In-Situ Concrete 32/40 MPa"], "32/40")
        session.propose_epd("Concrete C32/40 in-situ", cid, "class match", "medium", alternatives=[])
        session.failures["Steel"] = "LLM request failed"
        s = session.confidence_summary()
        self.assertEqual((s["matched"], s["of"]), (2, 16))
        self.assertEqual(s["counts"], {"high": 1, "medium": 1, "low": 0})
        self.assertEqual(s["medium"], ["Concrete C32/40 in-situ"])
        self.assertEqual(s["failed"], ["Steel"])
        self.assertEqual(len(s["pending"]), 13)

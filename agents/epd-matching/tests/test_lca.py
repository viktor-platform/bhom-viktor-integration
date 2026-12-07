"""LCA inputs and result queries (no VIKTOR, no worker)."""

from __future__ import annotations

import unittest

from epd_agent.lca import build_template_materials, proposals_fingerprint, query_results, read_results
from epd_agent.session import ToolError
from tests.test_session import first, new_session


def proposed_session():
    s = new_session()
    s.propose_epd("Concrete C32/40 in-situ", first(s, "Concrete C32/40 in-situ", ["In-Situ Concrete 32/40"], "32/40"),
                  "class", "high")
    s.propose_epd("CLT panel", first(s, "CLT panel", ["cross laminated timber CLT"], "CLT"), "clt", "low")
    return s


def fake_result(session, values):
    return {"takeoff_id": session.takeoff_id, "proposals_fingerprint": proposals_fingerprint(session), "result": {
        "status": "completed", "project": {"project_name": "t"},
        "summary": {"total_kgco2e": sum(v for _, v in values), "total_tco2e": sum(v for _, v in values) / 1000},
        "records": [{"material": m, "environmental_product_declaration": "E", "metric": "ClimateChangeTotal",
                     "module": "A1toA3", "value": v, "unit": "kgCO2e"} for m, v in values],
        "unmatched_materials": ["Steel"], "warnings": []}}


class Templates(unittest.TestCase):
    def test_one_template_per_proposal_with_full_epd(self) -> None:
        templates = build_template_materials(proposed_session())
        self.assertEqual([t["Name"] for t in templates], ["Concrete C32/40 in-situ", "CLT panel"])
        epd = templates[0]["Properties"][0]
        self.assertTrue(epd["_t"].endswith("EnvironmentalProductDeclaration"))
        self.assertIn("EnvironmentalMetrics", epd)
        self.assertGreater(templates[0]["Density"], 0)

    def test_needs_a_proposal(self) -> None:
        with self.assertRaises(ToolError):
            build_template_materials(new_session())


class Results(unittest.TestCase):
    def test_read_sums_records_per_material_and_tracks_staleness(self) -> None:
        s = proposed_session()
        saved = fake_result(s, [("Concrete C32/40 in-situ", 100.0), ("Concrete C32/40 in-situ", 50.0), ("CLT panel", -30.0)])
        out = read_results(saved, s)
        concrete = out["materials"][0]
        self.assertEqual((concrete["material"], concrete["kgco2e"], concrete["takeoff_items"]), ("Concrete C32/40 in-situ", 150.0, 2))
        self.assertTrue(out["materials"][1]["biogenic"])
        self.assertTrue(out["up_to_date"])
        s.proposals.pop("CLT panel")
        self.assertFalse(read_results(saved, s)["up_to_date"])

    def test_query_groups_and_filters(self) -> None:
        s = proposed_session()
        saved = fake_result(s, [("Concrete C32/40 in-situ", 100.0), ("CLT panel", -30.0)])
        by_conf = query_results(saved, s, "confidence")
        self.assertEqual({g["confidence"] for g in by_conf["groups"]}, {"high", "low"})
        self.assertEqual(query_results(saved, s, contains="clt")["matched_total_kgco2e"], -30.0)
        self.assertEqual(len(query_results(saved, s, biogenic_only=True)["groups"]), 1)
        with self.assertRaises(ToolError):
            query_results(saved, s, "colour")


class Adopt(unittest.TestCase):
    def test_keeps_proposals_for_materials_still_in_the_takeoff(self) -> None:
        old = proposed_session()
        fresh = new_session()
        fresh.materials["Concrete C32/40 in-situ"]["volume_m3"] *= 2
        del fresh.materials["CLT panel"]
        self.assertEqual(fresh.adopt(old), ["Concrete C32/40 in-situ"])
        self.assertAlmostEqual(fresh.proposals["Concrete C32/40 in-situ"]["kg_co2e"],
                               2 * old.proposals["Concrete C32/40 in-situ"]["kg_co2e"], delta=1)


if __name__ == "__main__":
    unittest.main()


class Charts(unittest.TestCase):
    def matched(self):
        from epd_agent.session import MatchingSession
        from epd_agent.materials import read_takeoff
        from pathlib import Path
        session = MatchingSession.from_materials(
            "t", "demo", read_takeoff(Path(__file__).resolve().parent.parent / "samples" / "takeoff.bhom.json"))
        for material, query, text in [("Concrete C28/35 in-situ", "In-Situ Concrete 28/35 MPa", "28/35"),
                                      ("Structural steel S355", "Steel section", "Steel, section"),
                                      ("CLT panel", "Cross laminated timber CLT", "CLT")]:
            hits = session.search_epds(material, [query])["candidates"]
            cid = next(c["catalog_id"] for c in hits if text in c["name"])
            session.propose_epd(material, cid, "test", "high", alternatives=[], specific_ok=True)
        return session

    def test_estimate_bar_includes_biogenic_credit(self) -> None:
        from epd_agent import charts
        data = charts.chart_data(self.matched(), None, {"kind": "bar", "group_by": "category"})
        self.assertEqual(data["values_from"], "per-material estimate")
        labels = {g["label"]: g["kgco2e"] for g in data["groups"]}
        self.assertLess(labels["Wood"], 0)
        fig = charts.figure(data)
        self.assertEqual(fig["data"][0]["type"], "bar")
        self.assertEqual(len(fig["data"][0]["y"]), 3)

    def test_pie_leaves_credits_out_of_the_slices(self) -> None:
        from epd_agent import charts
        fig = charts.figure(charts.chart_data(self.matched(), None, {"kind": "pie"}))
        self.assertTrue(all(v > 0 for v in fig["data"][0]["values"]))
        self.assertIn("Biogenic credit", fig["layout"]["title"]["text"])

    def test_top_n_groups_the_rest(self) -> None:
        from epd_agent import charts
        data = charts.chart_data(self.matched(), None, {"top_n": 1})
        self.assertEqual(len(data["groups"]), 2)
        self.assertTrue(data["groups"][-1]["label"].startswith("Other"))

    def test_lca_metric_needs_a_result(self) -> None:
        from epd_agent import charts
        with self.assertRaises(ToolError):
            charts.chart_data(self.matched(), None, {"metric": "lca"})

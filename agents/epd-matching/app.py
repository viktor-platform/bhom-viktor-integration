import viktor as vkt

from epd_agent import charts, lca, storage
from epd_agent.session import ToolError
from epd_agent.agent import stream_agent

HEADERS = [
    "Revit material",
    "Volume (m³)",
    "EPD",
    "Source",
    "Unit",
    "A1-A3 (kgCO2e/unit)",
    "Density (kg/m³)",
    "Estimate (kgCO2e)",
    "BHoM LCA (kgCO2e)",
    "Confidence",
    "Reason",
]
CONFIDENCE_COLOR = {
    "high": vkt.Color(198, 239, 206),
    "medium": vkt.Color(255, 235, 156),
    "low": vkt.Color(255, 199, 206),
}
GREEN = vkt.Color(0, 110, 60)
GREY = vkt.Color(130, 130, 130)


class Parametrization(vkt.Parametrization):
    title = vkt.Text(
        "# Revit LCA Agent\n\n"
        "Pulls the open Revit model through BHoM, matches every Revit material to a BHoM EPD for your approval, "
        "runs the BHoM LCA (A1-A3) and answers questions about the results. "
        "Runs on the VIKTOR built-in LLM; Revit and the LCA run on the BHoM worker."
    )
    takeoff = vkt.FileField(
        "BHoM takeoff (optional)",
        file_types=[".json"],
        description="A BHoM GeneralMaterialTakeoff JSON. When empty, the agent uses the last Revit pull.",
    )
    chat = vkt.Chat(
        "Agent",
        method="chat_with_agent",
        first_message="Try: *Pull the Revit model, propose an EPD for every material and run the LCA*, "
        "or *Which materials contribute most?*",
        placeholder="Pull the Revit model, match the materials and run the LCA",
        flex=100,
    )
    reset = vkt.ActionButton("Clear proposals and LCA", method="clear_proposals", flex=40)


class Controller(vkt.Controller):
    label = "Revit LCA"
    parametrization = Parametrization

    def chat_with_agent(self, params, **kwargs) -> vkt.ChatResult | None:
        conversation = params.chat
        if not conversation:
            return None
        session = storage.load_session(params)
        storage.save_session(session)
        stream = stream_agent(conversation.get_messages(), session, params,
                              session_id=f"entity-{kwargs.get('entity_id', 'local')}")
        return vkt.ChatResult(conversation, stream)

    def clear_proposals(self, params, **kwargs) -> None:
        storage.clear_all()

    @vkt.TableView("EPD proposals and LCA", duration_guess=1, update_label="Refresh")
    def proposals_table(self, params, **kwargs) -> vkt.TableResult:
        session = storage.load_session(params)
        if not session.materials:
            return vkt.TableResult([[session.takeoff_name] + [""] * (len(HEADERS) - 1)], column_headers=HEADERS)
        saved = storage.load_lca(session)
        lca_totals = lca.material_totals(saved["result"]) if saved else {}
        stale = bool(saved) and saved["proposals_fingerprint"] != lca.proposals_fingerprint(session)
        rows, estimate = [], 0.0
        for name, material in session.materials.items():
            p = session.proposals.get(name)
            lca_value = lca_totals.get(name)
            lca_cell = vkt.TableCell(round(lca_value), text_color=GREY if stale else None) if lca_value is not None else ""
            if p is None:
                failure = session.failures.get(name)
                state = vkt.TableCell("Failed", background_color=CONFIDENCE_COLOR["low"]) if failure else "Pending"
                rows.append([name, round(material["volume_m3"], 2), state, "", "", "", "", "", lca_cell, "",
                             failure or ""])
                continue
            estimate += p["kg_co2e"]
            density = p["density_kg_m3"]
            rows.append([
                name,
                round(material["volume_m3"], 2),
                p["epd_name"],
                p["dataset"].removesuffix(".json"),
                "kg" if p["quantity_type"] == "Mass" else "m³",
                p["a1toa3"],
                f"{density:,.0f} ({p['density_source']})" if density else "",
                vkt.TableCell(round(p["kg_co2e"]), text_color=GREEN if p["biogenic"] else None),
                lca_cell,
                vkt.TableCell(p["confidence"] + (f" · spread {p['spread_pct']}%" if p.get("spread_pct") else ""),
                              background_color=CONFIDENCE_COLOR[p["confidence"]]),
                p["reason"],
            ])
        if saved:
            summary = saved["result"].get("summary", {})
            lca_note = "LCA out of date: proposals changed" if stale else "BHoM LCA up to date"
            intensity = summary.get("carbon_intensity_kgco2e_m2")
            if intensity:
                lca_note += f" · {intensity:,.1f} kgCO2e/m²"
            lca_total = vkt.TableCell(round(float(summary.get("total_kgco2e") or 0)), text_style="bold")
        else:
            lca_note, lca_total = "LCA not run", ""
        rows.append([
            vkt.TableCell("Total", text_style="bold"),
            round(sum(m["volume_m3"] for m in session.materials.values()), 2),
            f"{len(session.proposals)}/{len(session.materials)} proposed",
            "", "", "", "",
            vkt.TableCell(round(estimate), text_style="bold"),
            lca_total,
            "",
            f"{session.takeoff_name} · {session.search_calls} searches · {lca_note}",
        ])
        return vkt.TableResult(rows, column_headers=HEADERS)

    @vkt.PlotlyView("Chart", duration_guess=1, update_label="Refresh")
    def chart(self, params, **kwargs) -> vkt.PlotlyResult:
        session = storage.load_session(params)
        spec = storage.load_chart_spec() or {"kind": "bar"}
        try:
            figure = charts.figure(charts.chart_data(session, storage.load_lca(session), spec))
        except ToolError as error:
            figure = {"data": [], "layout": {
                "xaxis": {"visible": False}, "yaxis": {"visible": False},
                "annotations": [{"text": f"{error}<br>Ask the agent for a chart once materials are matched.",
                                 "showarrow": False, "font": {"size": 14}}]}}
        return vkt.PlotlyResult(figure)

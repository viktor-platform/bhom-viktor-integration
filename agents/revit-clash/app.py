import json
from pathlib import Path
from typing import Any

import viktor as vkt
from agents.items import TResponseInputItem
from dotenv import load_dotenv

from agent import report
from agent.runner import workflow_agent_runtime
from agent.types import AgentContext

load_dotenv()

CLASH_3D_TEMPLATE = Path(__file__).parent / "views" / "clash_3d.html"


class Parametrization(vkt.Parametrization):
    title = vkt.Text("""# Revit Clash Agent
Ask for clash or clearance checks on the model open in Revit, for example
*"Check the ductwork against pipes and cable trays, 10 mm tolerance, ignore placeholders"*.
The agent reads the model through pyRevit and confirms clashes with an exact solid check. It only changes the model
when you ask for Revit views of clashes ("make a view of the top clash"); one Undo in Revit removes them.""")
    chat = vkt.Chat("", method="call_llm", flex=100)


class Controller(vkt.Controller):
    parametrization = Parametrization

    def call_llm(self, params: Any, entity_id: int | None = None, workspace_id: int | None = None,
                 **kwargs: Any) -> Any:
        if not params.chat:
            return None
        chat_history: list[TResponseInputItem] = [
            {"role": message["role"], "content": message["content"]}
            for message in params.chat.get_messages()
        ]
        stream = workflow_agent_runtime.stream(
            chat_history,
            context=AgentContext(entity_id=entity_id, workspace_id=workspace_id),
            show_tool_progress=True,
        )
        return vkt.ChatResult(params.chat, stream)

    @vkt.WebView("Clash 3D", width=100)
    def clash_3d(self, params: Any, **kwargs: Any) -> vkt.WebResult:
        data = report.load_geometry() if params.chat else {"model": "", "clashes": []}
        payload = json.dumps(data, allow_nan=False, ensure_ascii=False).replace("<", "\\u003c")
        return vkt.WebResult(html=CLASH_3D_TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload))

    @vkt.TableView("Clash results", width=100)
    def clash_table(self, params: Any, **kwargs: Any) -> vkt.TableResult:
        if not params.chat:
            report.clear()
        data = report.load()
        rows = report.rows(data)
        if not rows:
            return vkt.TableResult([["No clash check yet: ask the agent in the chat.", "", "", "", "", "", ""]],
                                   column_headers=["Status", "Volume (cm3)", "Box depth (mm)", "Element A",
                                                   "A", "Element B", "B"])
        colours = {"intersects": vkt.Color(229, 57, 53), "clear": vkt.Color(67, 160, 71),
                   "indeterminate": vkt.Color(251, 140, 0)}
        table = []
        for r in rows:
            status = vkt.TableCell(r["status"], background_color=colours[r["status"]]) \
                if r["status"] in colours else r["status"]
            table.append([status, r["volume_cm3"] if r["volume_cm3"] is not None else "", r["depth_mm"],
                          r["a"], r["a_label"], r["b"], r["b_label"]])
        return vkt.TableResult(table, column_headers=["Status", "Volume (cm3)", "Box depth (mm)", "Element A",
                                                      "A: category | family | type", "Element B",
                                                      "B: category | family | type"])

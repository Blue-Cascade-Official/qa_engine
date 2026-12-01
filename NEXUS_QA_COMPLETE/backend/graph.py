# LangGraph-backed stage graph. Human approvals are enforced by API gates in app.py.
from typing import TypedDict
try:
    from langgraph.graph import StateGraph, END
    class FlowState(TypedDict, total=False):
        stage: str
        history: list
    def _advance(state):
        return {"history": state.get("history",[])+[state.get("stage","unknown")]}
    builder=StateGraph(FlowState)
    builder.add_node("record_stage",_advance)
    builder.set_entry_point("record_stage")
    builder.add_edge("record_stage",END)
    workflow_graph=builder.compile()
except Exception:
    workflow_graph=None

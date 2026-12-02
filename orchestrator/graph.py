from typing import TypedDict, Any
from langgraph.graph import StateGraph, END
from langgraph.types import interrupt
from orchestrator.routing import route_after_analysis, route_after_approval, route_after_retest
class QAState(TypedDict, total=False):
    repository_url: str
    findings: list
    fixes: list
    approvals: dict
    attempt: int
    status: str
    report: dict

def approval_gate(state: QAState):
    decision=interrupt({"type":"human_approval","fixes":state.get("fixes",[])})
    return {"approvals":decision.get("approvals",{}),"status":"approved"}

def build_node(state):
    return {"attempt":state.get("attempt",0)+1,"status":"built"}
def route_after_retest(state):
    return "plan" if state.get("status")=="regression" and state.get("attempt",0)<3 else "finish"
def create_graph(checkpointer=None):
    g=StateGraph(QAState)
    # Domain nodes are injected by services; these graph nodes enforce approval and routing.
    g.add_node("analysis",lambda s:s)
    g.add_node("plan",lambda s:s)
    g.add_node("approval",approval_gate)
    g.add_node("build",build_node)
    g.add_node("retest",lambda s:s)
    g.add_node("security",lambda s:s)
    g.add_node("finish",lambda s:{"status":"completed"})
    g.set_entry_point("analysis")
    g.add_conditional_edges("analysis",route_after_analysis,{"plan":"plan","finish":"finish"})
    g.add_edge("plan","approval")
    g.add_conditional_edges("approval",route_after_approval,{"build":"build","finish":"finish"})
    g.add_edge("build","retest")
    g.add_conditional_edges("retest",route_after_retest,{"plan":"plan","finish":"security"})
    g.add_edge("security","finish"); g.add_edge("finish",END)
    return g.compile(checkpointer=checkpointer)

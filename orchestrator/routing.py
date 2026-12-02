def route_after_analysis(state):
    return "plan" if state.get("findings") else "finish"
def route_after_approval(state):
    return "build" if any(state.get("approvals",{}).values()) else "finish"
def route_after_retest(state):
    return "plan" if state.get("status")=="regression" and state.get("attempt",0)<3 else "finish"

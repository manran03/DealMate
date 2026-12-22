"""The research agent, as a LangGraph state graph: plan -> act -> plan ... -> finish.

The model picks each next action; code runs the tools and checks the conclusion. Nothing here sends anything.
The model call is dealmate.llm.ask, so the agent works with any OpenAI-compatible proxy and needs no native tool calling.
"""
import hashlib
import importlib.util
import json
import logging
from typing import TypedDict

from .. import config, deals, graph, llm
from . import prompts
from .schemas import Action
from .tools import NotFound, Toolbox

log = logging.getLogger(__name__)
MAX_STEPS = 8
UNAVAILABLE = "The AI model did not answer, so the agent could not run. The standard analysis on this page is unchanged."
SUBJECT = {"client": "an existing client", "prospect": "a new company that is not a client yet"}


class State(TypedDict, total=False):
    steps: list[dict]
    action: dict | None
    final: dict | None
    stopped: str | None


def available() -> bool:
    return llm.configured() and importlib.util.find_spec("langgraph") is not None


def _same(a: dict, b: dict) -> bool:
    key = lambda x: (x["action"], json.dumps(x["args"], sort_keys=True, default=str))  # noqa: E731
    return key(a) == key(b)


def build(box: Toolbox):
    from langgraph.graph import END, START, StateGraph  # imported here so the app still starts without langgraph

    system = prompts.system(SUBJECT[box.kind], box.descriptions())

    def plan(state: State) -> State:
        steps = state.get("steps", [])
        left = MAX_STEPS - len(steps)
        try:
            action = llm.ask(system, prompts.data(box.name, prompts.GOALS[box.kind], max(left, 0), steps), Action)
        except llm.LLMUnavailable:
            return {"stopped": "unavailable", "action": None}
        if action.action == "finish":
            return {"final": action.args, "action": None}
        if left <= 0:
            return {"stopped": "step limit", "action": None}
        return {"action": action.model_dump()}

    def act(state: State) -> State:
        steps, action = state.get("steps", []), state["action"]
        if any(_same(s, action) for s in steps):
            result = "You already did this. Use the earlier result or choose a different action."
        else:
            result = box.call(action["action"], action["args"])
        return {"steps": [*steps, {**action, "result": result[:2500]}], "action": None}

    def finish(state: State) -> State:
        return {"final": box.conclude(state["final"]), "stopped": "finished"}

    def route(state: State) -> str:
        if state.get("stopped"):
            return END
        return "finish" if state.get("final") is not None else "act"

    flow = StateGraph(State)
    flow.add_node("plan", plan)
    flow.add_node("act", act)
    flow.add_node("finish", finish)
    flow.add_edge(START, "plan")
    flow.add_conditional_edges("plan", route, {"act": "act", "finish": "finish", END: END})
    flow.add_edge("act", "plan")
    flow.add_edge("finish", END)
    return flow.compile()


def _file(uid: str, kind: str, target: str):
    return config.VAR / "agent" / f"{hashlib.sha256(f'{uid}:{kind}:{target}'.encode()).hexdigest()[:32]}.json"


def last_run(uid: str, kind: str, target: str) -> dict | None:
    """The user's most recent run on this account or lead, so the trace is still there after a reload."""
    path = _file(uid, kind, target)
    return json.loads(path.read_text("utf-8")) if path.exists() else None


def run(user: dict, kind: str, target: str) -> dict:
    """Raises NotFound if the user may not see the target. Otherwise returns a result that is safe to show."""
    box = Toolbox(user, kind, target)
    if not available():
        return {"ok": False, "error": "The research agent needs the AI model and the langgraph package. The standard analysis on this page is unchanged."}
    state = build(box).invoke({"steps": []}, {"recursion_limit": 40})
    if state.get("stopped") == "unavailable" and not state.get("steps"):
        return {"ok": False, "error": UNAVAILABLE}
    steps = [{"action": s["action"], "reason": s.get("reason", ""), "args_text": json.dumps(s["args"], ensure_ascii=False), "result": s["result"]}
             for s in state.get("steps", [])]
    result = {"ok": True, "at": deals.now(), "company": box.name, "steps": steps, "drafts": box.drafts, "stopped": state.get("stopped") or "error"}
    if state.get("stopped") == "finished":
        result |= state["final"]
    else:
        reason = "ran out of steps" if state.get("stopped") == "step limit" else "lost the AI model part-way"
        result |= {"summary": f"The agent {reason} before it reached a conclusion. What it did is listed below.", "next_step": "",
                   "quotes": [], "dropped": 0, "offering": None}
    note = f"Agent: researched in {len(steps)} steps" + (f" and saved a draft for {', '.join(box.drafts)}" if box.drafts else "")
    graph.log_activity(user["id"], target, note, result["at"])
    path = _file(user["id"], kind, target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False), "utf-8")
    return result

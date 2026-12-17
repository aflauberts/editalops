"""Montagem do grafo LangGraph."""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from editalops.graph import nodes
from editalops.graph.state import AnalysisState


def build_graph(checkpointer=None):
    g = StateGraph(AnalysisState)
    g.add_node("triage", nodes.triage)
    g.add_node("discard", nodes.discard)
    g.add_node("planner", nodes.planner)
    g.add_node("worker", nodes.worker)
    g.add_node("reducer", nodes.reducer)
    g.add_node("replanner", nodes.replanner)
    g.add_node("finalizer", nodes.finalizer)

    g.add_edge(START, "triage")
    g.add_conditional_edges("triage", nodes.route_after_triage, ["planner", "discard"])  # gate de custo
    g.add_edge("discard", END)
    g.add_conditional_edges("planner", nodes.fan_out_plan, ["worker"])   # fan-out (Map)
    g.add_edge("worker", "reducer")                                     # fan-in (Reduce)
    g.add_edge("reducer", "replanner")
    g.add_conditional_edges("replanner", nodes.route_after_replan, ["worker", "finalizer"])
    g.add_edge("finalizer", END)
    return g.compile(checkpointer=checkpointer)


def get_checkpointer():
    """Checkpoints no mesmo Postgres → execução durável (retomável após falha)."""
    from langgraph.checkpoint.postgres import PostgresSaver

    from editalops.db import get_pool

    saver = PostgresSaver(get_pool())
    saver.setup()
    return saver

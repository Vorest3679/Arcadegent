"""Regression guards for production usage accounting and missing-usage evidence."""

from app.agent.context.turn_recorder import merge_usage_totals, record_model_call
from app.agent.llm.provider_adapter import ModelResponse
from app.agent.runtime.session_state import AgentSessionState, state_from_dict, state_to_dict


def test_model_and_worker_usage_count_each_request_once_and_keep_missing_evidence():
    parent = AgentSessionState(session_id="parent")
    worker = AgentSessionState(session_id="worker")
    response = ModelResponse(
        status="completed",
        usage={
            "input_tokens": 100,
            "output_tokens": 30,
            "total_tokens": 130,
            "cached_input_tokens": 60,
            "reasoning_tokens": 20,
        },
    )
    record_model_call(state=parent, response=response, agent_name="main_agent", step=1)
    record_model_call(
        state=worker,
        response=response,
        agent_name="search_worker",
        step=1,
        worker_run_id="worker-1",
    )
    record_model_call(
        state=worker,
        response=ModelResponse(error={"type": "timeout"}),
        agent_name="search_worker",
        step=2,
        worker_run_id="worker-1",
    )
    merge_usage_totals(parent_memory=parent.working_memory, worker_memory=worker.working_memory)
    assert parent.working_memory["usage_totals"] == {
        "calls": 3,
        "input_tokens": 200,
        "output_tokens": 60,
        "cached_input_tokens": 120,
        "reasoning_tokens": 40,
        "usage_missing": 1,
    }
    missing = worker.turns[-1].payload["model"]
    assert missing["usage"] == {} and missing["raw_usage"] is None
    assert missing["error"] == {"type": "timeout"}
    restored = state_from_dict(state_to_dict(worker))
    assert restored.turns[-1].payload == worker.turns[-1].payload
    assert restored.turns[-1].worker_run_id == "worker-1"

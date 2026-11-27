"""Independent solves for the question types one solve gets wrong: true/false statements and computed numbers."""

from __future__ import annotations

import asyncio
import itertools
import json
from collections import Counter

import httpx
import pytest

from app.infrastructure.ai_solver import AiProviderError, AiSolver, SolveRequest
from tests.ai_fakes import ai_settings

TF_OPTIONS = tuple(zip("abcd", ("p", "q", "r", "s"), strict=True))


def _solver(replies: list[dict]) -> tuple[AiSolver, list[str]]:
    """Answers the n-th call with the n-th reply (the last one repeats); records every prompt."""
    cycle = itertools.chain(replies, itertools.repeat(replies[-1]))
    prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        prompts.append(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        reply = next(cycle)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(reply)}]}}]})

    return AiSolver(ai_settings(), transport=httpx.MockTransport(handler)), prompts


def _tf(answer: dict) -> dict:
    return {"answer": answer, "solution_steps": "x"}


ALL_TRUE = {"a": True, "b": True, "c": True, "d": True}
ONE_FALSE = {"a": True, "b": True, "c": True, "d": False}


def _solve(solver: AiSolver, item_type: str = "CLUSTER_TRUE_FALSE", **kw):
    options = TF_OPTIONS if item_type == "CLUSTER_TRUE_FALSE" else ()
    return asyncio.run(solver.solve(SolveRequest(stem_text="Cho hàm số.", item_type=item_type, options=options, **kw)))


def test_true_false_solves_that_agree_are_a_consensus() -> None:
    solver, prompts = _solver([_tf(ALL_TRUE)])
    result = _solve(solver)
    # two solves that agree hold a majority of three: the third could not change the key and is not made
    assert len(prompts) == 2 and result.key_confidence == "AI_CONSENSUS"
    assert result.answer_schema == {"statements": ALL_TRUE} and result.key_votes == ("ĐĐĐĐ",) * 2


def test_solves_that_split_pick_the_majority_and_ask_a_teacher_to_confirm() -> None:
    solver, _ = _solver([_tf(ALL_TRUE), _tf(ONE_FALSE), _tf(ONE_FALSE)])
    result = _solve(solver)
    assert result.answer_schema == {"statements": ONE_FALSE}
    assert result.key_confidence == "AI_MAJORITY" and result.needs_review
    assert any(w.startswith("AI_SOLVES_DISAGREE") for w in result.warnings)


def test_three_different_answers_are_a_split_that_needs_review() -> None:
    solver, _ = _solver([_tf(ALL_TRUE), _tf(ONE_FALSE), _tf({"a": False, "b": True, "c": True, "d": True})])
    result = _solve(solver)
    assert result.key_confidence == "AI_SPLIT" and result.needs_review and result.answer_schema is not None


def test_true_false_and_numeric_keys_always_go_to_a_teacher_even_when_the_solves_agree() -> None:
    solver, _ = _solver([_tf(ALL_TRUE)])
    assert _solve(solver).needs_review  # consensus was wrong on 4 of 9 wrong keys of a real paper
    solver, _ = _solver([{"answer": "0.97"}])
    assert _solve(solver, "SHORT_NUMERIC").needs_review


def test_a_computed_number_is_rounded_to_fit_the_four_answer_boxes() -> None:
    from app.infrastructure.ai_solver import fit_to_answer_boxes

    assert [fit_to_answer_boxes(x) for x in ("421.97", "0.97", "317.1428571", "4.9999", "12345", "1/3")] == [
        "422", "0.97", "317", "5", None, "1/3",
    ]  # fmt: skip


def test_a_multiple_choice_key_needs_no_review_when_the_solves_agree_and_a_printed_key_is_solved_once() -> None:
    solver, prompts = _solver([{"answer": "B", "solution_steps": "x"}])
    options = tuple(zip("ABCD", ("1", "2", "3", "4"), strict=True))
    single = asyncio.run(solver.solve(SolveRequest(stem_text="Chọn.", item_type="SINGLE_CHOICE", options=options)))
    assert len(prompts) == 2 and single.key_confidence == "AI_CONSENSUS" and not single.needs_review
    solver, prompts = _solver([_tf(ALL_TRUE)])
    printed = _solve(solver, existing_answer="ĐĐĐĐ")
    assert len(prompts) == 1 and printed.key_confidence == "FILE" and printed.answer_source == "EXISTING"


def test_numbers_are_compared_as_numbers_not_as_text() -> None:
    solver, prompts = _solver([{"answer": "0.97"}, {"answer": "0,970"}, {"answer": "1.34"}])
    result = _solve(solver, "SHORT_NUMERIC")
    assert result.answer_schema == {"value": "0.97"} and result.key_confidence == "AI_CONSENSUS"
    assert len(prompts) == 2  # "0,970" is the same number: no third solve
    solver, prompts = _solver([{"answer": "0.97"}, {"answer": "1.34"}, {"answer": "0,970"}])
    result = _solve(solver, "SHORT_NUMERIC")
    assert result.answer_schema == {"value": "0.97"} and result.key_confidence == "AI_MAJORITY" and len(prompts) == 3


# --- key rotation, cooldown, shared connection pool, concurrency from the key count ---------------------------------

KEYS3 = "k-one,k-two,k-three"
_OK_JSON = {"candidates": [{"content": {"parts": [{"text": json.dumps({"answer": "A"})}]}}]}


def _keyed_solver(status_for_key: dict[str, list[int]] | None = None, *, keys: str = KEYS3):
    """Answers 200 unless `status_for_key[key]` scripts other statuses for that key (the last one repeats)."""
    hits: list[str] = []
    scripts = {k: list(v) for k, v in (status_for_key or {}).items()}

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.url.params["key"]
        hits.append(key)
        script = scripts.get(key)
        status = (script.pop(0) if len(script) > 1 else script[0]) if script else 200
        return httpx.Response(status, json=_OK_JSON if status == 200 else {"error": status})

    settings = ai_settings(gemini_api_key="", gemini_api_keys=keys)
    return AiSolver(settings, transport=httpx.MockTransport(handler)), hits


def _no_pause(monkeypatch) -> list[float]:
    import app.infrastructure.ai_solver as mod

    pauses: list[float] = []

    async def record(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(mod, "_pause", record)
    return pauses


def test_parallel_calls_spread_over_every_key_instead_of_piling_on_the_first() -> None:
    solver, hits = _keyed_solver()

    async def go() -> None:
        async with solver.session():
            await asyncio.gather(*(solver.ask_json("p") for _ in range(9)))

    asyncio.run(go())
    assert Counter(hits) == {"k-one": 3, "k-two": 3, "k-three": 3}


def test_a_429_moves_to_the_next_key_at_once_and_the_limited_key_is_skipped_afterwards(monkeypatch) -> None:
    pauses = _no_pause(monkeypatch)
    solver, hits = _keyed_solver({"k-one": [429]})

    async def go() -> list[str]:
        return [(await solver.ask_json("p"))[1] for _ in range(6)]

    providers = asyncio.run(go())
    assert providers == ["gemini:gemini-fake"] * 6
    assert hits[:2] == ["k-one", "k-two"]  # straight to the next key ...
    assert pauses == []  # ... with no wait, as another key was free
    assert hits.count("k-one") == 1  # cooling down: the next calls go to the free keys only
    assert set(hits[2:]) == {"k-two", "k-three"}


def test_every_key_busy_still_gets_its_answer_after_a_short_wait(monkeypatch) -> None:
    pauses = _no_pause(monkeypatch)
    # a single key: 429 then fine on the retry, as before the rotation
    solver, hits = _keyed_solver({"only": [429, 200]}, keys="only")
    assert asyncio.run(solver.ask_json("p"))[1] == "gemini:gemini-fake"
    assert hits == ["only", "only"] and pauses == [1.5]
    # two keys both limited: each tried once without waiting, then ONE short pause and each busy key once more
    solver, hits = _keyed_solver({"a": [429], "b": [429, 200]}, keys="a,b")
    assert asyncio.run(solver.ask_json("p"))[1] == "gemini:gemini-fake"
    assert hits == ["a", "b", "a", "b"] and pauses == [1.5, 1.5]
    assert asyncio.run(solver.ask_json("p"))[1] == "gemini:gemini-fake"  # "b" answered: it is free again
    assert hits[4:] == ["b"] and len(pauses) == 2  # and "a", still cooling, is not tried before it
    # every key cooling down and still limited: a short wait first, the call fails as it did before the rotation
    solver, hits = _keyed_solver({"a": [429], "b": [429]}, keys="a,b")
    with pytest.raises(AiProviderError):
        asyncio.run(solver.ask_json("p"))
    del pauses[:]
    with pytest.raises(AiProviderError):
        asyncio.run(solver.ask_json("p"))
    assert pauses == [1.5, 1.5] and len(hits) == 8


def test_the_session_shares_one_client_and_survives_a_new_event_loop() -> None:
    created: list[httpx.AsyncClient] = []
    real_init = httpx.AsyncClient.__init__

    def counting_init(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        created.append(self)
        real_init(self, *args, **kwargs)

    solver, hits = _keyed_solver()

    async def go() -> None:
        async with solver.session():
            await asyncio.gather(*(solver.ask_json("p") for _ in range(4)))
            async with solver.session():  # nested: still the same client
                await solver.ask_json("p")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(httpx.AsyncClient, "__init__", counting_init)
        asyncio.run(go())
        assert len(created) == 1 and created[0].is_closed and solver._client is None
        asyncio.run(go())  # a second asyncio.run: a fresh client on the new loop
        assert len(created) == 2 and created[1].is_closed
    assert len(hits) == 10


def test_concurrency_follows_the_number_of_keys_with_safe_bounds() -> None:
    from app.infrastructure.ai_solver import inflight_concurrency, read_concurrency, solve_concurrency

    nine = ai_settings(gemini_api_key="", gemini_api_keys=",".join(f"g{i}" for i in range(9)))
    one = ai_settings()
    groq_only = ai_settings(gemini_api_key="", groq_api_keys="q1,q2,q3,q4")
    assert (solve_concurrency(nine), read_concurrency(nine), inflight_concurrency(nine)) == (16, 4, 16)
    assert (solve_concurrency(one), read_concurrency(one), inflight_concurrency(one)) == (4, 2, 8)
    assert (solve_concurrency(groq_only), inflight_concurrency(groq_only)) == (8, 8)
    tuned = nine.model_copy(
        update={"ai_solve_concurrency": 6, "ai_read_concurrency": 3, "ai_max_inflight_requests": 10}
    )
    assert (solve_concurrency(tuned), read_concurrency(tuned), inflight_concurrency(tuned)) == (6, 3, 10)


def test_dead_auth_keys_are_marked_for_session_and_skipped(monkeypatch) -> None:
    _no_pause(monkeypatch)
    solver, hits = _keyed_solver({"k-dead": [401], "k-forb": [403], "k-good": [200]}, keys="k-dead,k-forb,k-good")

    async def go() -> list[str]:
        return [(await solver.ask_json("p"))[1] for _ in range(5)]

    providers = asyncio.run(go())
    assert providers == ["gemini:gemini-fake"] * 5
    assert hits.count("k-dead") == 1
    assert hits.count("k-forb") == 1
    assert hits.count("k-good") == 5


def test_global_inflight_gate_caps_simultaneous_provider_requests() -> None:
    from app.infrastructure.ai_solver import AiSolver

    settings = ai_settings(gemini_api_key="g1", gemini_models="gemini-fake", ai_max_inflight_requests=3)
    active = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.02)
            body = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
            return httpx.Response(200, json=body)
        finally:
            active -= 1

    solver = AiSolver(settings=settings, transport=httpx.MockTransport(handler))

    async def go() -> None:
        async with solver.session():
            await asyncio.gather(*(solver.ask_json("p") for _ in range(12)))

    asyncio.run(go())
    assert 1 <= peak <= 3
    asyncio.run(go())  # fresh event loop gets a fresh Semaphore without RuntimeError
    assert 1 <= peak <= 3


def test_text_prefers_free_text_providers_while_vision_prefers_gemini_with_fallback(monkeypatch) -> None:
    from app.config import Settings
    from app.infrastructure.ai_solver import AiSolver

    _no_pause(monkeypatch)
    seen: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body.get("model", "") if isinstance(body, dict) else ""
        seen.append((request.url.host, model, request.headers.get("api-key")))
        if request.url.host == "api.groq.com":
            return httpx.Response(429, json={"error": {"message": "rpm"}})
        if request.url.host == "az.example":
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"via": "azure"}'}}]})
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(429, json={"error": {"message": "quota"}})
        if request.url.host == "openrouter.ai":
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"via": "or-vision"}'}}]})
        return httpx.Response(500)

    settings = Settings(
        _env_file=None,
        gemini_api_key="g1",
        gemini_models="gemini-3-flash-preview",
        groq_api_key="q1",
        groq_model="m-groq-1,m-groq-2",
        openrouter_api_key="or1",
        openrouter_model="or-text",
        openrouter_vision_models="or-vis",
        openrouter_min_interval=0.0,
        ai_providers="azure",
        ai_text_providers_first=True,
        azure_api_key="az-secret",
        azure_base_url="https://az.example/v1",
        azure_models="gpt-az",
    )
    solver = AiSolver(settings=settings, transport=httpx.MockTransport(handler))
    res_text, prov_text = asyncio.run(solver.ask_json("text prompt"))
    assert res_text == {"via": "azure"} and prov_text == "azure:gpt-az"
    assert seen == [
        ("api.groq.com", "m-groq-1", None),
        ("api.groq.com", "m-groq-2", None),
        ("az.example", "gpt-az", "az-secret"),
    ]

    seen.clear()
    res_vis, prov_vis = asyncio.run(solver.ask_json("image prompt", images=(b"png",)))
    assert res_vis == {"via": "or-vision"} and prov_vis == "openrouter:or-vis"
    assert [host for host, _, _ in seen] == [
        "generativelanguage.googleapis.com",
        "generativelanguage.googleapis.com",
        "openrouter.ai",
    ]


def test_daily_quota_429_cools_keys_without_busy_retry_pause(monkeypatch) -> None:
    from app.infrastructure.ai_solver import AiProviderError, AiSolver

    pauses = _no_pause(monkeypatch)
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.params.get("key", ""))
        return httpx.Response(
            429,
            json={
                "error": {
                    "message": (
                        "Quota exceeded for metric: generate_content_free_tier_requests, "
                        "limit: 500. Please retry in 6h0m0s."
                    )
                }
            },
        )

    solver = AiSolver(
        ai_settings(gemini_api_key="", gemini_api_keys="d1,d2", gemini_models="m-daily"),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AiProviderError):
        asyncio.run(solver.ask_json("p"))
    assert hits == ["d1", "d2"] and pauses == []
    with pytest.raises(AiProviderError, match="daily quota cooling"):
        asyncio.run(solver.ask_json("p"))
    assert hits == ["d1", "d2"] and pauses == []


def test_gemini_vision_applies_extract_thinking_and_falls_back_on_timeout(monkeypatch) -> None:
    from app.infrastructure.ai_solver import AiSolver

    _no_pause(monkeypatch)
    seen: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model_path = request.url.path.split("/models/")[-1].split(":")[0]
        seen.append((model_path, body["generationConfig"]))
        if model_path == "m-slow":
            raise httpx.ReadTimeout("slow thinking", request=request)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})

    solver = AiSolver(
        ai_settings(gemini_models="m-slow,m-fast", gemini_extract_thinking="0"),
        transport=httpx.MockTransport(handler),
    )
    res, prov = asyncio.run(solver.ask_json("ocr", images=(b"png",)))
    assert res == {"ok": True} and prov == "gemini:m-fast"
    assert seen[0] == (
        "m-slow",
        {"temperature": 0.1, "responseMimeType": "application/json", "thinkingConfig": {"thinkingBudget": 0}},
    )
    assert seen[1][0] == "m-fast"

    seen.clear()
    asyncio.run(solver.ask_json("text only"))
    assert "thinkingConfig" not in seen[0][1]

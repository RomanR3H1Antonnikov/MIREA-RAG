import pytest

from src.domain.entities import Answer
from src.infrastructure.eval.llm_judge import LLMJudge
from src.infrastructure.eval.pipeline import EvalCase, evaluate_dataset


class FakeJudgeLLM:
    async def generate(self, prompt: str) -> str:
        return '{"score": 5, "reason": "совпадает"}'


async def _answer_fn(question: str) -> Answer:
    return Answer(text=f"ответ на: {question}", needs_human_fallback=False)


async def _fallback_answer_fn(question: str) -> Answer:
    return Answer(text="передано техподдержке", needs_human_fallback=True)


async def _failing_answer_fn(question: str) -> Answer:
    raise RuntimeError("OpenRouter не ответил после 3 попыток")


class FailingJudgeLLM:
    async def generate(self, prompt: str) -> str:
        raise RuntimeError("judge недоступен")


@pytest.mark.asyncio
async def test_upstream_failure_is_preserved_even_when_use_case_returns_fallback():
    async def failing_upstream(question):
        return Answer(text='Сервис временно недоступен.', needs_human_fallback=True,
            error='upstream_generation_failed')
    results = await evaluate_dataset([EvalCase('вопрос', 'ответ')], failing_upstream, LLMJudge(FakeJudgeLLM()))
    assert results[0].error == 'upstream_generation_failed'


@pytest.mark.asyncio
async def test_evaluates_each_case_and_preserves_order():
    cases = [EvalCase(question=f"вопрос {i}", ideal_answer=f"ответ на: вопрос {i}") for i in range(3)]
    judge = LLMJudge(FakeJudgeLLM())

    results = await evaluate_dataset(cases, _answer_fn, judge, concurrency=2)

    assert len(results) == 3
    assert [r.question for r in results] == [c.question for c in cases]
    assert all(r.model_answer == f"ответ на: {r.question}" for r in results)
    assert all(r.judge_score == 5 for r in results)


@pytest.mark.asyncio
async def test_result_carries_human_fallback_flag():
    cases = [EvalCase(question="q", ideal_answer="a")]
    judge = LLMJudge(FakeJudgeLLM())

    results = await evaluate_dataset(cases, _fallback_answer_fn, judge)

    assert results[0].needs_human_fallback is True


@pytest.mark.asyncio
async def test_latency_is_measured():
    cases = [EvalCase(question="q", ideal_answer="a")]
    judge = LLMJudge(FakeJudgeLLM())

    results = await evaluate_dataset(cases, _fallback_answer_fn, judge)

    assert results[0].latency_ms >= 0


@pytest.mark.asyncio
async def test_one_case_failing_does_not_lose_other_results():
    """Реальный баг: исчерпанные ретраи LLM на одном кейсе роняли весь
    asyncio.gather и терялись уже посчитанные результаты остальных."""
    cases = [
        EvalCase(question="упадёт", ideal_answer="a"),
        EvalCase(question="сработает", ideal_answer="ответ на: сработает"),
    ]
    judge = LLMJudge(FakeJudgeLLM())

    async def mixed_answer_fn(question: str) -> Answer:
        if question == "упадёт":
            return await _failing_answer_fn(question)
        return await _answer_fn(question)

    results = await evaluate_dataset(cases, mixed_answer_fn, judge)

    assert len(results) == 2
    failed, succeeded = results
    assert failed.error is not None
    assert failed.needs_human_fallback is True
    assert failed.judge_score is None
    assert succeeded.error is None
    assert succeeded.judge_score == 5


@pytest.mark.asyncio
async def test_on_result_callback_fires_once_per_case_with_final_total():
    cases = [EvalCase(question=f"вопрос {i}", ideal_answer=f"ответ на: вопрос {i}") for i in range(3)]
    judge = LLMJudge(FakeJudgeLLM())
    seen: list[tuple[int, int]] = []

    await evaluate_dataset(cases, _answer_fn, judge, on_result=lambda completed, total, result: seen.append((completed, total)))

    assert len(seen) == 3
    assert seen[-1] == (3, 3)
    assert [c for c, _ in seen] == [1, 2, 3]  # concurrency=1 по умолчанию -> строго по порядку


@pytest.mark.asyncio
async def test_judge_failure_keeps_answer_and_latency():
    cases = [EvalCase(question="q", ideal_answer="ответ на: q")]
    judge = LLMJudge(FailingJudgeLLM())

    results = await evaluate_dataset(cases, _answer_fn, judge)

    assert results[0].error is None
    assert results[0].judge_score is None
    assert results[0].model_answer == "ответ на: q"
    assert results[0].latency_ms is not None

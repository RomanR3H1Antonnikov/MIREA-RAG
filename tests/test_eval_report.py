from src.infrastructure.eval.pipeline import EvalResult
from src.infrastructure.eval.report import summarize, format_summary


def result(score, **kwargs):
    return EvalResult(question="q", ideal_answer="a", model_answer="m", judge_score=score,
        judge_reason=None, latency_ms=kwargs.pop("latency_ms", 100),
        needs_human_fallback=kwargs.pop("needs_human_fallback", False), **kwargs)


def test_success_rate_and_denominators_are_visible():
    summary = summarize([result(5), result(4), result(3), result(2), result(None)])
    assert summary.cases_total == 5
    assert summary.cases_scored == 4
    assert summary.success_rate_ge_4 == 50
    assert summary.success_rate_ge_4_all == 40
    assert 'success_rate_ge_4_all=40.0%' in format_summary(summary)


def test_metric_means_exclude_missing_values():
    summary = summarize([result(5, faithfulness=1, answer_relevance=.6, context_recall=.8),
                         result(3, faithfulness=.5, answer_relevance=None, context_recall=.4)])
    assert summary.faithfulness_mean == .75
    assert summary.answer_relevance_mean == .6
    assert abs(summary.context_recall_mean - .6) < 1e-9


def test_empty_and_errored_cases_remain_reportable():
    assert summarize([]).human_fallback_rate == 0
    summary = summarize([result(None, latency_ms=None, needs_human_fallback=True, error="timeout"), result(5)])
    assert summary.cases_errored == 1
    assert summary.latency_ms.count == 1
    assert summary.human_fallback_rate == 50
    assert "cases_total=2" in format_summary(summary)

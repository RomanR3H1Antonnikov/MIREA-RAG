"""Прогоняет эталонный набор question,answer через реальный
AnswerQuestionUseCase. Методика оценки адаптирована из chernenko-s/mirea-rag.

По умолчанию — development/regression набор curated_15.csv.
Исторические curated-наборы использовались для настройки и не являются независимыми.

Использование (при поднятом Postgres и заполненной .env):
    python -m scripts.run_eval
    python -m scripts.run_eval --csv path/to/other.csv --limit 10 --concurrency 2
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from src.application.use_cases import AnswerQuestionUseCase
from src.domain.entities import Answer, Query
from src.infrastructure.embeddings.qwen_local_embedder import QwenLocalEmbedder
from src.infrastructure.eval.dataset import load_eval_cases_from_csv
from src.infrastructure.eval.llm_judge import LLMJudge
from src.infrastructure.eval.pipeline import evaluate_dataset
from src.infrastructure.eval.report import format_summary, summarize
from src.infrastructure.eval.provenance import evaluation_metadata, knowledge_snapshot
from src.infrastructure.llm.runtime import RuntimeSettings, build_llm
from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
from src.infrastructure.storage.postgres.session import get_session
from src.infrastructure.storage.postgres.vector_repository import PostgresVectorRepository

_DEFAULT_CSV = "data/eval/curated_15.csv"


async def run(csv_path: str, limit: int | None, concurrency: int, output_path: str | None,
              allow_prototype: bool = False, dataset_role: str = "development") -> None:
    if output_path and (Path(output_path).exists() or Path(output_path + '.meta.json').exists()):
        raise ValueError("Файл результатов уже существует. Выберите новый путь, чтобы не потерять прежний прогон.")
    cases = load_eval_cases_from_csv(csv_path)
    if limit is not None:
        cases = cases[:limit]
    print(f"Кейсов в наборе: {len(cases)}")

    embedder = QwenLocalEmbedder()
    settings = RuntimeSettings()
    if settings.mode == "prototype" and not allow_prototype:
        raise ValueError("Внешний API может быть платным: нужен явный --allow-prototype")
    before = await knowledge_snapshot(get_session)
    llm = build_llm(settings)
    judge_client = build_llm(settings)
    if llm is None or judge_client is None:
        raise ValueError("Настройте локальную LLM; внешний API допустим только в явном NEUROGUIDE_MODE=prototype")
    judge = LLMJudge(judge_client)
    metadata = evaluation_metadata(csv_path, settings, llm, embedder, dataset_role)
    metadata.update({"case_limit": limit, "concurrency": concurrency, "knowledge_before": before})

    async def answer_fn(question: str) -> Answer:
        # Параллельным запросам нужны независимые AsyncSession.
        async with get_session() as fts_session, get_session() as vector_session:
            use_case = AnswerQuestionUseCase(
                fulltext_store=PostgresFullTextRepository(fts_session),
                vector_store=PostgresVectorRepository(vector_session),
                embedder=embedder,
                llm=llm,
            )
            return await use_case.execute(Query(text=question))

    def on_result(completed: int, total: int, result) -> None:
        status = "ERROR" if result.error else ("fallback" if result.needs_human_fallback else "ok")
        judge_part = f"judge={result.judge_score}" if result.judge_score is not None else "judge=?"
        f_part = f"F={result.faithfulness:.2f}" if result.faithfulness is not None else "F=?"
        ar_part = f"AR={result.answer_relevance:.2f}" if result.answer_relevance is not None else "AR=?"
        cr_part = f"CR={result.context_recall:.2f}" if result.context_recall is not None else "CR=?"
        print(f"[{completed}/{total}] {status} {judge_part} {f_part} {ar_part} {cr_part} :: {result.question[:55]}")

    try:
        results = await evaluate_dataset(cases, answer_fn, judge, concurrency=concurrency, on_result=on_result)
    finally:
        await llm.aclose()
        await judge_client.aclose()

    print()
    print(format_summary(summarize(results)))

    if output_path is not None:
        metadata['knowledge_after'] = await knowledge_snapshot(get_session)
        metadata['knowledge_changed_during_eval'] = before['sha256'] != metadata['knowledge_after']['sha256']
        if metadata['knowledge_changed_during_eval']:
            print("WARNING: корпус изменился во время eval; прогон не является оценкой фиксированной версии базы.")
        # Полные результаты по каждому кейсу (не только сводка) — для
        # детального разбора ошибок (например, какие именно 8 вопросов
        # ушли в фолбек) без повторного дорогого прогона.
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "x", encoding="utf-8") as f:
            json.dump([asdict(r) for r in results], f, ensure_ascii=False, indent=2)
        Path(output_path + '.meta.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f"\nПолные результаты сохранены в {output_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", default=_DEFAULT_CSV, help="Путь к CSV (question,answer)")
    parser.add_argument("--limit", type=int, default=None, help="Ограничить число кейсов")
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="Параллельных кейсов (платный OpenAI выдержит больше, чем free-тир OpenRouter, но лимиты аккаунта неизвестны — по умолчанию осторожно)",
    )
    parser.add_argument("--output", default=None, help="Путь для сохранения полных результатов в JSON")
    parser.add_argument("--allow-prototype", action="store_true", help="Явно разрешить внешний API для публичного/синтетического eval")
    parser.add_argument("--dataset-role", choices=["development", "candidate_holdout"], default="development",
                        help="Объявленная роль набора; сама по себе не доказывает независимость")
    args = parser.parse_args()

    if args.limit is not None and args.limit < 1 or not 1 <= args.concurrency <= 8:
        parser.error("limit должен быть положительным; concurrency — от 1 до 8")
    asyncio.run(run(args.csv, args.limit, args.concurrency, args.output, args.allow_prototype, args.dataset_role))

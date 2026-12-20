import asyncio

from aiogram import Bot, Dispatcher

from src.domain.ports import LLMPort
from src.infrastructure.embeddings.qwen_local_embedder import QwenLocalEmbedder
from src.presentation.telegram_bot.config import BotSettings
from src.presentation.telegram_bot.handlers import router


def _try_build_llm() -> LLMPort | None:
    from src.infrastructure.llm.runtime import RuntimeSettings, build_llm
    return build_llm(RuntimeSettings())


async def main() -> None:
    settings = BotSettings()
    bot = Bot(token=settings.telegram_bot_token)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)

    # Embedder и llm — по одному на всё время жизни бота: модель
    # эмбеддингов грузится один раз, а LLM-клиент просто держит HTTP-сессию.
    # AnswerQuestionUseCase с БД-сессией строится заново на каждое
    # сообщение (см. handlers.py) — AsyncSession не рассчитан на
    # конкурентное использование из разных апдейтов.
    embedder = QwenLocalEmbedder()
    llm = _try_build_llm()

    try:
        await dispatcher.start_polling(bot, embedder=embedder, llm=llm)
    finally:
        if llm is not None:
            await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main())

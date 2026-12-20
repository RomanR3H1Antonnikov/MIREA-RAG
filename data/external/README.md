# Импорт вопросов и ответов

Файлы qa_delta_v1.csv … qa_delta_v7.csv содержат дополнения к справочнику. Загрузчик объединяет ответы с одинаковым source_url в один документ.

Формат CSV заимствован из [проекта Вячеслава Черненко](https://github.com/chernenko-s/mirea-rag). Сторонние наборы qa_pairs.csv и test.csv в поставку не входят.

**Формат:** `question,answer,source_url,topic,is_generated` —
см. `src/infrastructure/ingestion/qa_csv_source.py` для загрузки этого
формата в пайплайн (группировка по `source_url` в псевдо-документы).

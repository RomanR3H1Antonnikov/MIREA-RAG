"""Isolated synthetic web demo: real OpenRouter, PostgreSQL FTS, no embedding download."""
import asyncio
import argparse
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--primary-sources', action='store_true', help='Dated primary-source preview on port 8002')
    group.add_argument('--regulations', action='store_true', help='Expanded official regulation corpus on port 8002')
    args = parser.parse_args()
    port = 8002 if args.primary_sources or args.regulations else 8001
    model_id = 'deepseek/deepseek-v4-flash' if args.regulations else ('mistralai/mistral-small-3.2-24b-instruct' if args.primary_sources else 'qwen/qwen3.5-9b')
    upstream_limit = 40 if args.regulations else 20
    from dotenv import dotenv_values
    from scripts.run_preview import prepare_config
    config = prepare_config(ROOT / '.local')
    key = dotenv_values(ROOT / '.local/openrouter.env').get('OPENROUTER_API_KEY')
    if not key:
        raise SystemExit('Set the key in .local/openrouter.env')
    env = {**os.environ, 'PREVIEW_DB_PASSWORD': config['database_password']}
    subprocess.run(['docker', 'compose', '--project-name', 'neuroguide-preview', '-f',
                    'deploy/compose.preview.yml', 'up', '-d', '--wait'], env=env, check=True)
    import httpx
    from src.domain.errors import GenerationLimitReached
    # No API request can select another model or exceed the token price ceilings.
    class LimitedTransport(httpx.AsyncBaseTransport):
        def __init__(self):
            self.inner = httpx.AsyncHTTPTransport()
            self.remaining = upstream_limit

        async def handle_async_request(self, request):
            if self.remaining <= 0:
                raise GenerationLimitReached('Demo request limit reached; restart explicitly for another session')
            payload = json.loads(request.content)
            if len(request.content) > 100000:
                raise RuntimeError('Demo input limit exceeded')
            self.remaining -= 1
            payload.update(model=model_id, max_tokens=1600, temperature=0,
                reasoning={'enabled': False}, provider={'allow_fallbacks': False,
                'max_price': {'prompt': 0.1, 'completion': 0.25}})
            return await self.inner.handle_async_request(httpx.Request(request.method, request.url,
                headers={k:v for k,v in request.headers.items() if k.lower() != 'content-length'},
                content=json.dumps(payload).encode(), extensions=request.extensions))

        async def aclose(self):
            await self.inner.aclose()

    # Never seed or alter the ordinary preview database.
    with httpx.Client(timeout=20) as c:
        r = c.get('https://openrouter.ai/api/v1/models'); r.raise_for_status()
        model = next(m for m in r.json()['data'] if m['id'] == model_id)
        if float(model['pricing']['prompt']) > 0.0000001 or float(model['pricing']['completion']) > 0.00000025:
            raise SystemExit('Model exceeds demo price ceilings')
    db = 'neuroguide_regulation_preview' if args.regulations else ('neuroguide_primary_preview' if args.primary_sources else 'neuroguide_openrouter_demo')
    check = subprocess.run(['docker', 'exec', 'neuroguide-preview-postgres-1', 'psql', '-U',
        'neuroguide_preview', '-d', 'postgres', '-tAc', "SELECT 1 FROM pg_database WHERE datname='"+db+"'"],
        capture_output=True, text=True, check=True)
    if check.stdout.strip() != '1':
        subprocess.run(['docker','exec','neuroguide-preview-postgres-1','createdb','-U','neuroguide_preview',db],check=True)
    os.environ.update(DATABASE_URL='postgresql+asyncpg://neuroguide_preview:'+config['database_password']+
        '@127.0.0.1:55438/'+db, EMBEDDING_DIM='1024', NEUROGUIDE_MODE='prototype',
        NEUROGUIDE_PROTOTYPE_PROVIDER='openrouter', OPENROUTER_API_KEY=key,
        OPENROUTER_MODEL=model_id, NEUROGUIDE_SECURE_COOKIES='false',
        NEUROGUIDE_PROTOTYPE_RERANK='true' if args.regulations else 'false',
        NEUROGUIDE_ADMIN_TOKEN=config['admin_token'], NEUROGUIDE_EDITOR_TOKEN=config['editor_token'])
    subprocess.run([sys.executable,'-m','alembic','upgrade','head'],check=True)

    async def seed():
        from sqlalchemy import text
        from src.infrastructure.storage.postgres.session import get_session
        if args.regulations:
            from src.infrastructure.ingestion.regulation_pack import load_regulation_documents, publish_new_regulations
            from src.infrastructure.storage.postgres.product_repository import ProductRepository
            repository = ProductRepository()
            result = await publish_new_regulations(repository,
                load_regulation_documents(ROOT / 'data/verified/regulation_release_manifest_2026-11-30.json'))
            print('Corpus import:', result, flush=True)
            from src.infrastructure.storage.postgres.session import engine
            await engine.dispose()
            return
        body = ('УЧЕБНЫЙ ПРИМЕР, НЕ ПРАВИЛО МИРЭА. Учебная выплата: заявление могут подать студенты первого курса. '
            'Студенты второго и последующих курсов по этому положению заявление не подают. '
            'Заявление принимают в учебном офисе до 10 декабря 2026 года. Размер выплаты не указан.')
        sources = [{'id':'openrouter-demo-rule','url':'https://example.invalid/demo-rule','text':body}]
        if args.primary_sources:
            from src.infrastructure.eval.source_pack import load_source_pack
            sources = load_source_pack(ROOT / 'data/verified/primary_excerpt_corpus_2026-11-30.json')
        async with get_session() as s:
            for source in sources:
                values = {'id':source['id'],'cid':source['id']+'-chunk','url':source['url'],'body':source['text']}
                await s.execute(text("INSERT INTO documents(id,source_url,doc_type,raw_text) VALUES(:id,:url,'plain_text',:body) ON CONFLICT(id) DO NOTHING"), values)
                await s.execute(text("INSERT INTO chunks(id,document_id,position,chunking_strategy,text) VALUES(:cid,:id,0,'manual',:body) ON CONFLICT(id) DO NOTHING"),values)
        from src.infrastructure.storage.postgres.session import engine
        await engine.dispose()
    asyncio.run(seed())
    from src.presentation.web_api.app import create_app
    from src.infrastructure.llm.openrouter_llm import OpenRouterLLMClient
    app = create_app()
    from starlette.responses import Response
    @app.middleware('http')
    async def demo_notice(request, call_next):
        response = await call_next(request)
        if 'text/html' in response.headers.get('content-type', ''):
            body = b''.join([part async for part in response.body_iterator])
            notice = ('<aside class="notice" role="note">Тестовый стенд OpenRouter: только вымышленные данные. '
                'В базе одно учебное положение, не правило МИРЭА. Поиск только полнотекстовый. '
                'Пример вопроса: «Учебная выплата».</aside>').encode('utf-8')
            if args.primary_sources:
                notice = ('<aside class="notice" role="note">Проверка на первоисточниках: 3 сообщения МИРЭА за '
                    '2024–2025 годы и общая информация СФР. Архивные сообщения не подтверждают правила на 2026 год. '
                    'Внешняя модель Mistral, только публичные вопросы и вымышленные профили. Поиск FTS, без эмбеддера.</aside>').encode('utf-8')
            if args.regulations:
                notice = ('<aside class="notice" role="note">Нормативная база МИРЭА: правила приёма 2026/27, '
                    'стипендии, внутренний распорядок, оплата и рассрочка. Показаны найденные опубликованные редакции '
                    'и сообщения 2026 года; даты и область применения нужно учитывать. '
                    'Сверка источников 30.11.2026. Внешняя модель DeepSeek: только публичные вопросы '
                    'и вымышленные профили. FTS с доранжированием, без локального эмбеддера.</aside>').encode('utf-8')
            body = body.replace(b'<body>', b'<body>'+notice, 1)
            return Response(body, status_code=response.status_code,
                headers={k:v for k,v in response.headers.items() if k.lower() not in {'content-length','etag'}},
                background=response.background)
        return response
    @asynccontextmanager
    async def demo_lifespan(app):
        app.state.embedder = None  # Explicit FTS-only demo, production Qwen/RRF unchanged.
        app.state.llm = OpenRouterLLMClient(client=httpx.AsyncClient(transport=LimitedTransport(), timeout=35), retries=1)
        try:
            yield
        finally:
            await app.state.llm.aclose()
    app.router.lifespan_context = demo_lifespan
    print(f'OpenRouter preview: http://127.0.0.1:{port}/ ; FTS, {upstream_limit} upstream calls per launch.',flush=True)
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=port,access_log=False)


if __name__ == '__main__':
    main()

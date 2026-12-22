"""Deterministic retrieval regression benchmark; synthetic sources, real PostgreSQL."""
import asyncio,json,os,subprocess,sys,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.db_access import PG_EXEC
SOURCES={
 'grant':'УЧЕБНЫЙ ПРИМЕР. Учебная выплата. Заявление на учебную выплату принимают от студентов первого курса до 10 декабря в учебном офисе. Размер выплаты не указан.',
 'dorm':'УЧЕБНЫЙ ПРИМЕР. Общежитие предоставляется иногородним студентам. Заявление на общежитие подают в жилищную комиссию.',
 'pay':'УЧЕБНЫЙ ПРИМЕР. Оплата обучения. Рассрочка оплаты обучения оформляется по заявлению в отдел платных услуг.',
 'library':'УЧЕБНЫЙ ПРИМЕР. Книги библиотеки возвращают до конца семестра. Продление книги доступно в кабинете библиотеки.',
 'certificate':'УЧЕБНЫЙ ПРИМЕР. Справка об обучении выдаётся учебным офисом. Заказ справки доступен в личном кабинете.',
 'transfer':'УЧЕБНЫЙ ПРИМЕР. Перевод на другое направление доступен при наличии вакантных мест и после аттестации.',
 'leave':'УЧЕБНЫЙ ПРИМЕР. Академический отпуск оформляют по медицинским основаниям. Заявление подают в учебный офис.',
 'sports':'УЧЕБНЫЙ ПРИМЕР. Спортивные секции. Запись на плавание проходит в спортивном центре.'}
CASES=[
 ('Учебная выплата','grant'),('Учебная выплата: могу ли я подать заявление?','grant'),
 ('Подскажите пожалуйста, как оформить учебную выплату?','grant'),('Какие сроки подачи заявления на учебную выплату?','grant'),
 ('Общежитие','dorm'),('Хочу получить общежитие, куда обращаться?','dorm'),
 ('Подскажите, где подают заявление на общежитие?','dorm'),
 ('Оплата обучения','pay'),('Как мне оформить рассрочку оплаты обучения?','pay'),
 ('Подскажите, кто оформляет рассрочку оплаты обучения?','pay'),
 ('Книги библиотеки','library'),('Как мне продлить книги библиотеки?','library'),
 ('Справка об обучении','certificate'),('Как мне заказать справку об обучении?','certificate'),
 ('Перевод на другое направление','transfer'),('Хочу перевод на другое направление, что нужно?','transfer'),
 ('Академический отпуск','leave'),('Как мне оформить академический отпуск?','leave'),
 ('Спортивные секции плавание','sports'),('Хочу записаться в спортивные секции на плавание','sports'),
 ('Марсианская экспедиция',None),('Курс криптовалют сегодня',None),('Погода завтра',None),('Билеты на самолёт',None)]
async def evaluate(url,output):
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from sqlalchemy import text,select,func
 from src.infrastructure.storage.postgres.models import Base,DocumentModel,ChunkModel
 from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
 engine=create_async_engine(url)
 try:
  async with engine.begin() as c:
   await c.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
   import src.infrastructure.storage.postgres.product_models
   await c.run_sync(Base.metadata.create_all)
  sessions=async_sessionmaker(engine,expire_on_commit=False)
  async with sessions.begin() as s:
   for k,v in SOURCES.items():
    s.add(DocumentModel(id=k,source_url='https://example.invalid/'+k,doc_type='plain_text',raw_text=v))
   await s.flush()
   for k,v in SOURCES.items():s.add(ChunkModel(id=k+'-chunk',document_id=k,position=0,chunking_strategy='manual',text=v))
  rows=[]
  async with sessions() as s:
   repo=PostgresFullTextRepository(s)
   for q,target in CASES:
    strict=(await s.scalars(select(ChunkModel).where(ChunkModel.text_search.op('@@')(func.plainto_tsquery('russian',q))).order_by(func.ts_rank(ChunkModel.text_search,func.plainto_tsquery('russian',q)).desc()).limit(5))).all()
    actual=await repo.search(q,5)
    rows.append({'question':q,'expected':target,'strict':[c.document_id for c in strict],'current':[c.document_id for c in actual]})
  metrics={}
  for mode in ['strict','current']:
   positive=[r for r in rows if r['expected']];negative=[r for r in rows if not r['expected']]
   metrics[mode]={'positive_cases':len(positive),'top1_hits':sum(bool(r[mode]) and r[mode][0]==r['expected'] for r in positive),'recall_at_5_hits':sum(r['expected'] in r[mode] for r in positive),'negative_cases':len(negative),'negative_rejections':sum(not r[mode] for r in negative)}
  result={'scope':'Synthetic development retrieval set; no LLM, no embeddings; not independent evaluation or factual answer accuracy','fixture_sha256':hashlib.sha256(json.dumps([SOURCES,CASES],ensure_ascii=False).encode()).hexdigest(),'metrics':metrics,'cases':rows}
  Path(output).parent.mkdir(parents=True,exist_ok=True);Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(metrics))
 finally:await engine.dispose()
def main():
 import uuid
 config=json.loads(Path('.local/preview.json').read_text());db='neuroguide_test_retrieval_'+uuid.uuid4().hex[:8]
 command=['docker','exec','neuroguide-preview-postgres-1',*PG_EXEC]
 subprocess.run(command+['createdb','-U','neuroguide_preview',db],check=True)
 try:
  url='postgresql+asyncpg://neuroguide_preview:'+config['database_password']+'@127.0.0.1:55438/'+db
  os.environ['DATABASE_URL']=url;os.environ['EMBEDDING_DIM']='1024'
  asyncio.run(evaluate(url,sys.argv[1] if len(sys.argv)>1 else '.local/retrieval-benchmark.json'))
 finally:subprocess.run(command+['dropdb','-U','neuroguide_preview',db],check=True)
if __name__=='__main__':main()

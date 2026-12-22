"""Frozen public-source validation via real PostgreSQL FTS and bounded OpenRouter."""
import asyncio,hashlib,json,os,subprocess,sys,time,uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.db_access import PG_EXEC
import httpx
from dotenv import dotenv_values
CORPUS=Path('data/verified/primary_excerpt_corpus_2026-11-30.json')
CASES=Path('data/eval/primary_validation_50_2026-11-30.json')
OUT=Path('data/eval/primary_validation_run_2026-11-30.json')
class BudgetClient:
 def __init__(self,key):self.key=key;self.http=httpx.AsyncClient(timeout=45);self.gate=asyncio.Semaphore(2);self.requests=[];self.reserved=0.;self.model='qwen/qwen3.5-9b';self._model=self.model
 async def generate(self,prompt):
  async with self.gate:
   bound=(len(prompt.encode())+2000)*.1/1e6+900*.2/1e6
   if len(self.requests)>=400 or self.reserved+bound>.5 or len(prompt.encode())>60000:raise RuntimeError('Evaluation budget/input ceiling')
   self.reserved+=bound;entry={'started':len(self.requests)+1};self.requests.append(entry);t=time.monotonic()
   try:
    r=await self.http.post('https://openrouter.ai/api/v1/chat/completions',headers={'Authorization':'Bearer '+self.key},json={'model':self.model,'messages':[{'role':'user','content':prompt}],'max_tokens':900,'temperature':0,'reasoning':{'enabled':False},'provider':{'allow_fallbacks':False,'max_price':{'prompt':.1,'completion':.2}}})
    entry['status']=r.status_code
    if r.status_code!=200:raise RuntimeError('Upstream HTTP '+str(r.status_code))
    d=r.json();entry['usage']=d.get('usage',{});entry['provider']=d.get('provider');entry['finish_reason']=d['choices'][0].get('finish_reason')
    return d['choices'][0]['message'].get('content') or ''
   finally:entry['seconds']=round(time.monotonic()-t,3)
 async def aclose(self):await self.http.aclose()
async def run(url):
 from dataclasses import asdict
 from sqlalchemy import text
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from src.infrastructure.storage.postgres.models import Base,DocumentModel,ChunkModel
 import src.infrastructure.storage.postgres.product_models
 from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
 from src.application.use_cases import AnswerQuestionUseCase
 from src.domain.entities import Query
 from src.infrastructure.eval.pipeline import EvalCase,evaluate_dataset
 from src.infrastructure.eval.llm_judge import LLMJudge
 from src.infrastructure.eval.report import summarize
 from src.infrastructure.eval.source_pack import load_source_pack
 corpus=load_source_pack(CORPUS);pack=json.loads(CASES.read_text(encoding='utf-8'))
 engine=create_async_engine(url);sessions=async_sessionmaker(engine,expire_on_commit=False)
 llm=BudgetClient(dotenv_values('.local/openrouter.env')['OPENROUTER_API_KEY'])
 metadata={'corpus_sha256':hashlib.sha256(CORPUS.read_bytes()).hexdigest(),'dataset_sha256':hashlib.sha256(CASES.read_bytes()).hexdigest(),'dataset_role':pack['dataset_role'],'source_count':len(corpus),'retrieval':'PostgreSQL FTS with query expansion and RRF; no embeddings','model':llm.model,'judge_model':llm.model,'judge_limitation':'Same model as generation; correlated automated assessment, not independent human evaluation','maximum_reserved_usd':.5,'code_hashes':{p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in ['src/application/use_cases.py','src/infrastructure/llm/prompt_templates.py','src/infrastructure/storage/postgres/fulltext_repository.py']}}
 try:
  catalog=await llm.http.get('https://openrouter.ai/api/v1/models');catalog.raise_for_status();m=next(x for x in catalog.json()['data'] if x['id']==llm.model)
  if float(m['pricing']['prompt'])>1e-7 or float(m['pricing']['completion'])>2e-7:raise RuntimeError('Price changed')
  async with engine.begin() as db:
   await db.execute(text('CREATE EXTENSION IF NOT EXISTS vector'));await db.run_sync(Base.metadata.create_all)
  async with sessions.begin() as db:
   for s in corpus:db.add(DocumentModel(id=s['id'],source_url=s['url'],doc_type='plain_text',raw_text=s['text']))
   await db.flush()
   for s in corpus:db.add(ChunkModel(id=s['id']+'-chunk',document_id=s['id'],position=0,chunking_strategy='source_excerpt',text=s['text']))
  retrieved={}
  async def answer(q):
   async with sessions() as db:
    use=AnswerQuestionUseCase(fulltext_store=PostgresFullTextRepository(db),llm=llm)
    result=await use.execute(Query(q));retrieved[q]=[c.document_id for c in result.sources];return result
  partial=[]
  def done(n,total,result):
   partial.append(asdict(result));OUT.with_suffix('.partial.json').write_text(json.dumps({'metadata':metadata,'completed':partial,'requests':llm.requests},ensure_ascii=False,indent=2),encoding='utf-8')
   print(f'{n}/{total} judge={result.judge_score} fallback={result.needs_human_fallback} error={bool(result.error)}',flush=True)
  results=await evaluate_dataset([EvalCase(x['question'],x['ideal_answer']) for x in pack['cases']],answer,LLMJudge(llm),concurrency=2,on_result=done)
  enriched=[]
  for case,result in zip(pack['cases'],results):
   row={**case,**asdict(result),'retrieved_source_ids':retrieved.get(case['question'],[])};enriched.append(row)
  metrics={}
  for category in sorted({r['category'] for r in enriched}):
   group=[r for r in enriched if r['category']==category];scored=[r for r in group if r['judge_score'] is not None]
   metrics[category]={'total':len(group),'judge_scored':len(scored),'judge_ge4':sum(r['judge_score']>=4 for r in scored),'fallbacks':sum(r['needs_human_fallback'] for r in group),'answer_errors':sum(bool(r['error']) for r in group)}
  positive=[r for r in enriched if r['expected_source_ids']]
  metrics['retrieval']={'answerable':len(positive),'source_hit_at_5':sum(bool(set(r['expected_source_ids'])&set(r['retrieved_source_ids'])) for r in positive)}
  metadata.update(reserved_upper_usd=llm.reserved,reported_usage_cost_usd=sum(r.get('usage',{}).get('cost',0) or 0 for r in llm.requests),upstream_requests=len(llm.requests))
  OUT.write_text(json.dumps({'metadata':metadata,'metrics':metrics,'results':enriched,'requests':llm.requests},ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'metrics':metrics,'cost_usd':metadata['reported_usage_cost_usd'],'requests':len(llm.requests)}),flush=True)
 finally:await llm.aclose();await engine.dispose()
def main():
 if OUT.exists():raise SystemExit('Results already exist; refusing overwrite')
 c=json.loads(Path('.local/preview.json').read_text());db='neuroguide_test_primary_'+uuid.uuid4().hex[:8];base=['docker','exec','neuroguide-preview-postgres-1',*PG_EXEC]
 subprocess.run(base+['createdb','-U','neuroguide_preview',db],check=True)
 try:
  url='postgresql+asyncpg://neuroguide_preview:'+c['database_password']+'@127.0.0.1:55438/'+db;os.environ.update(DATABASE_URL=url,EMBEDDING_DIM='1024');asyncio.run(run(url))
 finally:subprocess.run(base+['dropdb','-U','neuroguide_preview',db],check=True)
if __name__=='__main__':main()

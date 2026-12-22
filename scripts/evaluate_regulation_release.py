"""Evaluate a frozen expanded regulation corpus using distinct generator/judge models."""
import asyncio,contextvars,hashlib,json,os,subprocess,sys,time,uuid
from contextlib import asynccontextmanager
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.db_access import PG_EXEC
import httpx
from dotenv import dotenv_values
from src.domain.errors import GenerationBillingUnavailable, GenerationLimitReached
MANIFEST=Path('data/verified/regulation_manifest_2026-11-30.json')
DATASET=Path('data/eval/regulations_validation_60_2026-11-30.json')
OUT=Path('data/eval/regulations_release_run_2026-11-30.json')
CONCURRENCY=2
UPSTREAM_CONCURRENCY=2
GENERATOR="mistralai/mistral-small-3.2-24b-instruct"
JUDGE="deepseek/deepseek-v4-flash"
RERANK=False
BUDGET_LIMIT=.5
ALLOW_SUPPLEMENT=False
CASE=contextvars.ContextVar('case',default='setup')
class Budget:
 def __init__(self,max_usd=.5):self.reserved=0.;self.limit=max_usd;self.billing_blocked=False;self.requests=[];self.gate=asyncio.Semaphore(UPSTREAM_CONCURRENCY)
class Client:
 def __init__(self,key,model,budget):self.key=key;self._model=model;self.budget=budget;self.http=httpx.AsyncClient(timeout=50)
 async def generate(self,prompt):
  async with self.budget.gate:
   if self.budget.billing_blocked:raise GenerationBillingUnavailable('Provider billing unavailable')
   for attempt in range(2):
    bound=(len(prompt.encode())+2000)*.1/1e6+1100*.25/1e6
    if self.budget.reserved+bound>self.budget.limit or len(self.budget.requests)>=450 or len(prompt.encode())>60000:raise GenerationLimitReached('Evaluation budget or input limit')
    self.budget.reserved+=bound;row={'case':CASE.get(),'model':self._model,'attempt':attempt+1};self.budget.requests.append(row);t=time.monotonic()
    try:
     r=await self.http.post('https://openrouter.ai/api/v1/chat/completions',headers={'Authorization':'Bearer '+self.key},json={'model':self._model,'messages':[{'role':'user','content':prompt}],'temperature':0,'max_tokens':1100,'reasoning':{'enabled':False},'provider':{'max_price':{'prompt':.1,'completion':.25},'allow_fallbacks':False}})
     row['status']=r.status_code
     if r.status_code==402:
      self.budget.billing_blocked=True;raise GenerationBillingUnavailable('Provider billing unavailable')
     if r.status_code==429 and attempt==0:
      await asyncio.sleep(min(20,max(2,float(r.headers.get('retry-after','3')))));continue
     if r.status_code!=200:raise RuntimeError('Upstream HTTP '+str(r.status_code))
     d=r.json();row['usage']=d.get('usage',{});row['provider']=d.get('provider');row['finish_reason']=d['choices'][0].get('finish_reason')
     actual = row['usage'].get('cost')
     if isinstance(actual,(int,float)) and 0<=actual<=bound:
      self.budget.reserved -= bound-actual  # Release the unused reservation only after billed usage is known.
     if row['finish_reason']=='length':raise RuntimeError('Truncated output')
     return d['choices'][0]['message'].get('content') or ''
    except httpx.HTTPError as e:row['error_type']=type(e).__name__;raise RuntimeError('Transport failure') from None
    finally:row['seconds']=round(time.monotonic()-t,3)
   raise RuntimeError('Upstream retry exhausted')
 async def aclose(self):await self.http.aclose()
async def run(url):
 from dataclasses import asdict
 from sqlalchemy import text,select,func
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from src.infrastructure.storage.postgres.models import Base,ChunkModel
 import src.infrastructure.storage.postgres.product_models
 from src.infrastructure.storage.postgres.product_repository import ProductRepository
 from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
 from src.infrastructure.ingestion.regulation_pack import load_regulation_documents
 from src.application.use_cases import AnswerQuestionUseCase
 from src.domain.entities import Query
 from src.infrastructure.eval.llm_judge import LLMJudge
 from src.infrastructure.eval.pipeline import EvalCase,evaluate_dataset
 pack=json.loads(DATASET.read_text(encoding='utf-8'));sources=load_regulation_documents(MANIFEST)
 actual_manifest_sha=hashlib.sha256(MANIFEST.read_bytes()).hexdigest()
 if pack['manifest_sha256']!=actual_manifest_sha:
  supplied=json.loads(MANIFEST.read_text(encoding='utf-8'))
  if not ALLOW_SUPPLEMENT or hashlib.sha256(Path(supplied.get('base_evaluated_manifest','')).read_bytes()).hexdigest()!=pack['manifest_sha256']:
   raise ValueError('Corpus differs from frozen dataset; explicit verified supplement required')
 engine=create_async_engine(url);maker=async_sessionmaker(engine,expire_on_commit=False)
 @asynccontextmanager
 async def sessions():
  async with maker.begin() as session:yield session
 budget=Budget(BUDGET_LIMIT);key=dotenv_values('.local/openrouter.env')['OPENROUTER_API_KEY']
 generator=Client(key,GENERATOR,budget);reviewer=Client(key,JUDGE,budget)
 metadata={'dataset_role':pack['dataset_role'],'dataset_sha256':hashlib.sha256(DATASET.read_bytes()).hexdigest(),'manifest_sha256':actual_manifest_sha,'dataset_frozen_manifest_sha256':pack['manifest_sha256'],'corpus_supplemented_after_freeze':actual_manifest_sha!=pack['manifest_sha256'],'generator':generator._model,'judge':reviewer._model,'optional_reranker':RERANK,'retrieval':'PostgreSQL FTS + Query Expansion + RRF; no vector/embedder','maximum_reserved_usd':BUDGET_LIMIT,'concurrency':CONCURRENCY,'upstream_concurrency':UPSTREAM_CONCURRENCY,'code_sha256':{p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in ['src/application/use_cases.py','src/infrastructure/llm/prompt_templates.py','src/infrastructure/storage/postgres/fulltext_repository.py','src/infrastructure/ingestion/regulation_pack.py','src/infrastructure/eval/llm_judge.py','src/infrastructure/eval/pipeline.py']}}
 try:
  catalog=(await generator.http.get('https://openrouter.ai/api/v1/models')).json()['data']
  for client in [generator,reviewer]:
   model=next(m for m in catalog if m['id']==client._model)
   if float(model['pricing']['prompt'])>1e-7 or float(model['pricing']['completion'])>2.5e-7:raise RuntimeError('Price ceiling exceeded')
  async with engine.begin() as s:
   await s.execute(text('CREATE EXTENSION IF NOT EXISTS vector'));await s.run_sync(Base.metadata.create_all)
  repo=ProductRepository(sessions=sessions);source_ids={}
  for s in sources:
   row=await repo.save_source({'url':s['url'],'title':s['title'][:240],'topic':'Документы университета','content':s['content']},'source-text-review')
   await repo.publish(row['id'],row['revision'],'source-text-review',None);source_ids[s['id']]=row['id']
  async with sessions() as s:metadata['indexed_chunks']=await s.scalar(select(func.count()).select_from(ChunkModel))
  metadata['documents']=len(sources);retrieved={};contexts={};partial=[];case_ids={c['question']:c['id'] for c in pack['cases']}
  class TrackedJudge(LLMJudge):
   async def judge(self,**kwargs):
    CASE.set(case_ids[kwargs['question']]);return await super().judge(**kwargs)
   async def judge_ragas(self,**kwargs):
    CASE.set(case_ids[kwargs['question']]);return await super().judge_ragas(**kwargs)
  async def answer(question):
   CASE.set(case_ids[question])
   async with sessions() as db:
    from src.infrastructure.llm.prompt_templates import build_context
    a=await AnswerQuestionUseCase(fulltext_store=PostgresFullTextRepository(db),llm=generator,reranker=generator if RERANK else None).execute(Query(question));retrieved[question]=[c.document_id for c in a.sources];contexts[question]=build_context(a.sources);return a
  def done(n,total,result):
   partial.append(asdict(result));OUT.with_suffix('.partial.json').write_text(json.dumps({'metadata':metadata,'completed':partial,'requests':budget.requests},ensure_ascii=False,indent=2),encoding='utf-8');print(f'{n}/{total} grade={result.judge_score} fallback={result.needs_human_fallback} error={result.error}',flush=True)
  results=await evaluate_dataset([EvalCase(c['question'],c['ideal_answer']) for c in pack['cases']],answer,TrackedJudge(reviewer),concurrency=CONCURRENCY,on_result=done)
  rows=[{**c,**asdict(r),'retrieved_source_ids':retrieved.get(c['question'],[]),'provided_context':contexts.get(c['question'],''),'expected_source_ids':[source_ids[s] for s in c['expected_manifest_ids']]} for c,r in zip(pack['cases'],results)]
  metrics={}
  for category in ['answerable','insufficient_or_private']:
   group=[r for r in rows if r['category']==category];valid=[r for r in group if r['judge_score'] is not None]
   metrics[category]={'total':len(group),'scored':len(valid),'judge_ge4':sum(r['judge_score']>=4 for r in valid),'fallbacks':sum(r['needs_human_fallback'] for r in group),'answer_errors':sum(bool(r['error']) for r in group)}
   for key in ['faithfulness','answer_relevance','context_recall']:
    values=[r[key] for r in group if r[key] is not None];metrics[category][key]={'mean':sum(values)/len(values) if values else None,'scored':len(values)}
  positives=[r for r in rows if r['expected_source_ids']];metrics['retrieval']={'answerable':len(positives),'source_hits_at_5':sum(bool(set(r['expected_source_ids'])&set(r['retrieved_source_ids'])) for r in positives)}
  metadata.update(billing_blocked=budget.billing_blocked,reserved_upper_usd=budget.reserved,reported_cost_usd=sum(r.get('usage',{}).get('cost',0) or 0 for r in budget.requests),upstream_requests=len(budget.requests))
  OUT.write_text(json.dumps({'metadata':metadata,'metrics':metrics,'results':rows,'requests':budget.requests},ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'metrics':metrics,'cost_usd':metadata['reported_cost_usd']}),flush=True)
 finally:await generator.aclose();await reviewer.aclose();await engine.dispose()
def main():
 global OUT, CONCURRENCY, UPSTREAM_CONCURRENCY, GENERATOR, JUDGE, RERANK, MANIFEST, ALLOW_SUPPLEMENT, BUDGET_LIMIT
 import argparse
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--output',default=str(OUT))
 parser.add_argument('--concurrency',type=int,default=2,choices=range(1,5))
 parser.add_argument('--generator',default=GENERATOR)
 parser.add_argument('--judge',default=JUDGE)
 parser.add_argument('--rerank',action='store_true')
 parser.add_argument('--manifest',default=str(MANIFEST))
 parser.add_argument('--allow-supplement',action='store_true')
 parser.add_argument('--max-budget-usd',type=float,default=.5)
 args=parser.parse_args()
 if not .01<=args.max_budget_usd<=1:parser.error('Budget must be between 0.01 and 1 USD')
 MANIFEST=Path(args.manifest);ALLOW_SUPPLEMENT=args.allow_supplement;BUDGET_LIMIT=args.max_budget_usd
 GENERATOR=args.generator;JUDGE=args.judge;RERANK=args.rerank
 OUT=Path(args.output);CONCURRENCY=args.concurrency;UPSTREAM_CONCURRENCY=min(4,CONCURRENCY+1)
 if OUT.exists():raise SystemExit('Refusing overwrite')
 c=json.loads(Path('.local/preview.json').read_text());db='neuroguide_test_regulations_'+uuid.uuid4().hex[:8];cmd=['docker','exec','neuroguide-preview-postgres-1',*PG_EXEC];subprocess.run(cmd+['createdb','-U','neuroguide_preview',db],check=True)
 try:
  url='postgresql+asyncpg://neuroguide_preview:'+c['database_password']+'@127.0.0.1:55438/'+db;os.environ.update(DATABASE_URL=url,EMBEDDING_DIM='1024');asyncio.run(run(url))
 finally:subprocess.run(cmd+['dropdb','-U','neuroguide_preview',db],check=True)
if __name__=='__main__':main()

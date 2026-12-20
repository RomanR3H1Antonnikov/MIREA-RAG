"""Check frozen official sources for changes; never overwrite snapshots or publish automatically."""
import argparse,asyncio,hashlib,json
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
import httpx
from bs4 import BeautifulSoup
from src.infrastructure.ingestion.regulation_pack import load_regulation_documents
async def run(manifest,output):
 sources=load_regulation_documents(manifest);semaphore=asyncio.Semaphore(2);rows=[]
 async with httpx.AsyncClient(timeout=25,follow_redirects=False) as client:
  async def check(source):
   async with semaphore:
    url=source['url'];parts=urlsplit(url)
    if parts.hostname=='t.me':url='https://t.me/s'+parts.path
    row={'id':source['id'],'url':source['url'],'checked_at_utc':datetime.now(timezone.utc).isoformat()}
    try:
     response=await client.get(url);row['http_status']=response.status_code
     if response.status_code!=200:row['state']='unavailable_or_redirect_requires_review'
     elif 'pdf_sha256' in source:
      row['observed_sha256']=hashlib.sha256(response.content).hexdigest();row['state']='unchanged' if row['observed_sha256']==source['pdf_sha256'] else 'changed_requires_review'
     elif parts.hostname=='t.me':
      soup=BeautifulSoup(response.text,'html.parser');post=parts.path.strip('/');node=soup.select_one('.tgme_widget_message[data-post="'+post+'"] .tgme_widget_message_text')
      if node is None:row['state']='message_not_found'
      else:
       text=node.get_text(' ',strip=True)
       for delimiter in ['Где узнать ещё больше','Следите за новостями РТУ МИРЭА:','✅ Подписывайтесь','🏦 Подписывайтесь']:text=text.split(delimiter)[0].strip()
       stored=json.loads(Path(source['file']).read_text(encoding='utf-8'))['pages'][0]['text'];row['state']='unchanged' if text==stored else 'changed_requires_review'
     else:row['state']='manual_content_review_required'
    except httpx.HTTPError as e:row.update(state='unavailable',error_type=type(e).__name__)
    rows.append(row);print(source['id'],row['state'],flush=True)
  await asyncio.gather(*(check(s) for s in sources))
 Path(output).write_text(json.dumps({'policy':'Check only. Snapshots, publications and expiry are not modified. Access failure is not evidence that a rule was revoked.','sources':rows},ensure_ascii=False,indent=2),encoding='utf-8')
def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--manifest',default='data/verified/regulation_release_manifest_2026-11-30.json');parser.add_argument('--output',required=True);args=parser.parse_args()
 if Path(args.output).exists():raise SystemExit('Refusing overwrite')
 asyncio.run(run(args.manifest,args.output))
if __name__=='__main__':main()

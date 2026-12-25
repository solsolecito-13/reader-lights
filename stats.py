"""One public AO3 work, one check per workflow. No logins or access-control bypasses."""
import json, os, re, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.robotparser import RobotFileParser
import requests
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parent
OUT=ROOT/'public'/'stats.json'
URL='https://archiveofourown.org/works/97388566'
AGENT='ReaderLightsStats/1.0'
PUBLIC='https://solsolecito-13.github.io/reader-lights/stats.json'

def notion(method,path,body=None):
    token=os.environ['NOTION_TOKEN']
    r=requests.request(method,'https://api.notion.com/v1/'+path,headers={'Authorization':'Bearer '+token,'Notion-Version':'2025-09-03','Content-Type':'application/json'},json=body,timeout=25)
    if not r.ok: raise RuntimeError('Notion API HTTP '+str(r.status_code))
    return r.json()

def get_rows(ds):
    rows=[]; cursor=None
    while True:
        q={'page_size':100,'sorts':[{'property':'Date','direction':'ascending'}]}
        if cursor:q['start_cursor']=cursor
        res=notion('POST','data_sources/'+ds+'/query',q)
        for page in res['results']:
            p=page['properties']; date=p['Date']['date']; h=p['Hits']['number']; k=p['Kudos']['number']
            if date and h is not None and k is not None:
                rows.append({'date':date['start'][:10],'hits':int(h),'kudos':int(k),'id':page['id']})
        if not res.get('has_more'):return rows
        cursor=res.get('next_cursor')
        if not cursor:raise RuntimeError('Incomplete pagination')

def collect():
    headers={'User-Agent':AGENT}
    robots=requests.get('https://archiveofourown.org/robots.txt',headers=headers,timeout=20,allow_redirects=False)
    if robots.status_code!=200:raise RuntimeError('AO3 robots.txt unavailable; no request made to work')
    rp=RobotFileParser();rp.parse(robots.text.splitlines())
    if not rp.can_fetch(AGENT,URL):raise RuntimeError('AO3 robots.txt disallows automated access')
    r=requests.get(URL,headers=headers,timeout=30,allow_redirects=False)
    if r.status_code!=200:raise RuntimeError('AO3 HTTP '+str(r.status_code)+'; no retry')
    doc=BeautifulSoup(r.text,'html.parser')
    stats=doc.select_one('dl.stats')
    if not stats:raise RuntimeError('Public work statistics not present')
    out={}
    for key in ('hits','kudos','bookmarks','chapters'):
        item=stats.select_one('dd.'+key)
        if not item:raise RuntimeError('Missing public statistic: '+key)
        val=item.get_text(strip=True).split('/')[0].replace(',','').replace(' ','')
        if not re.fullmatch(r'\d+',val):raise RuntimeError('Invalid public statistic: '+key)
        out[key]=int(val)
    return out

def save(ds,rows,new):
    today=datetime.now(ZoneInfo('America/Bogota')).date().isoformat()
    same=[r for r in rows if r['date']==today]
    if len(same)>1:raise RuntimeError('Duplicate date; no write made')
    props={'Name':{'title':[{'text':{'content':today}}]},'Date':{'date':{'start':today}}}
    for name in ('Hits','Kudos','Bookmarks','Chapters'):props[name]={'number':new[name.lower()]}
    if same:notion('PATCH','pages/'+same[0]['id'],{'properties':props})
    else:notion('POST','pages',{'parent':{'type':'data_source_id','data_source_id':ds},'properties':props})

def publish(rows,status):
    merged={}
    for r in rows:
        date=r.get('date','')
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}',date) and type(r.get('hits')) is int and type(r.get('kudos')) is int:
            merged[date]={'date':date,'hits':r['hits'],'kudos':r['kudos']}
    OUT.write_text(json.dumps({'rows':[merged[k] for k in sorted(merged)],'status':status},ensure_ascii=False),encoding='utf-8')

def main():
    baseline=json.loads(OUT.read_text())['rows']
    # Preserve the last successful deployment even if the database is unavailable.
    try:
        p=requests.get(PUBLIC,timeout=15)
        if p.ok:baseline+=p.json()['rows']
    except (requests.RequestException,ValueError,KeyError):pass
    ds=os.environ.get('AO3_STATS_DATA_SOURCE_ID')
    if not ds:
        publish(baseline,'Recorded snapshots; statistics connection pending')
        print('Statistics data source secret not configured. No AO3 request.')
        return
    try:rows=get_rows(ds)
    except (RuntimeError,requests.RequestException,KeyError,ValueError) as e:
        publish(baseline,'Last recorded snapshots; Notion connection unavailable')
        print('Could not read statistics database; verify its connection.')
        return
    try:
        new=collect()
        save(ds,rows,new)
        rows=get_rows(ds)
        status='Automatically recorded from public AO3 statistics'
    except (RuntimeError,requests.RequestException,KeyError,ValueError) as e:
        # Only controlled error messages; never log credentials or response bodies.
        print('No new observation recorded:',str(e) if isinstance(e,RuntimeError) else type(e).__name__)
        status='Last recorded snapshots; no verified new observation'
    publish(baseline+rows,status)
if __name__=='__main__':main()

"""Render only consented, approximate locations. Never save raw submissions."""
import argparse, json, math, os, re, unicodedata
from collections import defaultdict
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter
ROOT=Path(__file__).resolve().parent
AUTHOR=(4.711,-74.0721)
COUNTRY='Country'; CITY='City or nearest major city'; CONSENT='Consent to appear on the map'

def norm(s):
    return ' '.join(re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKD',str(s)).encode('ascii','ignore').decode().lower()).split())

def coords(lat,lon):
    return 42+(lon+180)/360*916,139+(85-lat)/145*(916*145/360)

def read_notion():
    import requests
    token=os.environ.get('NOTION_TOKEN'); ds=os.environ.get('NOTION_DATA_SOURCE_ID')
    if not token or not ds:
        raise RuntimeError('Notion credentials missing; keeping previous map.')
    url='https://api.notion.com/v1/data_sources/'+ds+'/query'
    headers={'Authorization':'Bearer '+token,'Notion-Version':'2025-09-03','Content-Type':'application/json'}
    cursor=None; results=[]
    while True:
        query={'page_size':100,'filter':{'property':CONSENT,'checkbox':{'equals':True}}}
        if cursor: query['start_cursor']=cursor
        r=requests.post(url,headers=headers,json=query,timeout=30)
        if not r.ok: raise RuntimeError(f'Notion query failed ({r.status_code}); keeping previous map.')
        response=r.json()
        for page in response['results']:
            props=page['properties']
            def read(name,kind): return ''.join(t.get('plain_text','') for t in props[name][kind])[:160]
            if props[CONSENT]['checkbox']:
                results.append({'country':read(COUNTRY,'title'),'city':read(CITY,'rich_text'),'consent':True})
        if not response.get('has_more'): return results
        cursor=response.get('next_cursor')
        if not cursor: raise RuntimeError('Unexpected pagination response')

def aggregate(rows, out=None):
    import pycountry, geonamescache
    anchors=json.loads((ROOT/'country_anchors.json').read_text())
    gc=geonamescache.GeonamesCache(min_city_population=15000)
    names={}
    for c in pycountry.countries:
        for field in ('name','official_name','common_name','alpha_2','alpha_3'):
            v=getattr(c,field,None)
            if v: names[norm(v)]=c.alpha_2
    for alias,code in {'usa':'US','us':'US','united states of america':'US','estados unidos':'US','uk':'GB','great britain':'GB','united kingdom':'GB','england':'GB','scotland':'GB','wales':'GB','south korea':'KR','north korea':'KP','russia':'RU','czech republic':'CZ','vietnam':'VN','brasil':'BR','espana':'ES','mexico':'MX','deutschland':'DE','francia':'FR','italia':'IT','reino unido':'GB'}.items(): names[norm(alias)]=code
    cities=defaultdict(dict)
    for c in gc.get_cities().values():
        if int(c.get('population') or 0)<100000: continue
        for n in [c['name'],*c.get('alternatenames',[])]:
            key=norm(n)
            if key: cities[(c['countrycode'],key)][c['geonameid']]=c
    if out is not None:
        out.mkdir(parents=True,exist_ok=True)
        catalog={}
        for (code,key),matches in cities.items():
            if len(matches)!=1: continue
            c=next(iter(matches.values()))
            lat,lon=float(c['latitude']),float(c['longitude'])
            if -60<=lat<=85 and -180<=lon<=180:
                x,y=coords(lat,lon)
                catalog.setdefault(code,{})[key]=[round(x,1),round(y,1)]
        fallback={}
        for code,a in anchors.items():
            x,y=coords(a['lat'],a['lon'])
            fallback[code]=[round(x,1),round(y,1)]
        (out/'location-catalog.json').write_text(json.dumps({'cities':catalog,'countries':fallback},ensure_ascii=True,separators=(',',':')),encoding='utf-8')
    points={}
    counts=defaultdict(int)
    for row in rows:
        if row.get('consent') is not True: continue
        code=names.get(norm(row.get('country','')))
        if not code: continue
        city=norm(row.get('city',''))
        matches=cities.get((code,city),{}) if city else {}
        if len(matches)==1:
            c=next(iter(matches.values())); key=('city',code,c['geonameid'])
            points[key]=(float(c['latitude']),float(c['longitude']),'city')
            counts[key]+=1
        elif code in anchors:
            a=anchors[code]; key=('country',code); points[key]=(a['lat'],a['lon'],'country')
            counts[key]+=1
    return [(*point,counts[key]) for key,point in points.items()]

def render(points,out):
    base=Image.open(ROOT/'base.png').convert('RGB')
    out.mkdir(parents=True,exist_ok=True)
    lights=[(*p,'pink') for p in points]+[(*AUTHOR,'city',1,'gold')]
    # Public overlay: approximate locations with aggregated response counts.
    base.save(out/'map-base.png',optimize=True)
    marks=[]
    for lat,lon,kind,count,color in lights:
        if -60<=lat<=85 and -180<=lon<=180:
            x,y=coords(lat,lon)
            marks.append({'x':round(x,1),'y':round(y,1),'kind':kind,'color':color,'count':count})
    (out/'lights.json').write_text(json.dumps({'width':base.width,'height':base.height,'lights':marks}),encoding='utf-8')
    frames=[]; N=32
    for frame in range(N):
        im=base.copy().convert('RGBA'); country_layer=Image.new('RGBA',im.size); city_layer=Image.new('RGBA',im.size)
        cores=[]
        for i,(lat,lon,kind,count,color) in enumerate(lights):
            if not (-60<=lat<=85 and -180<=lon<=180): continue
            x,y=coords(lat,lon); rgb=(241,193,116) if color=='gold' else (234,143,183)
            pulse=.12+.88*(.5+.5*math.sin(2*math.pi*frame/N*(1+i%3)+i*2.39996))**1.7
            strength=min(1.85,1+.23*math.log2(max(1,count)))
            r=(27 if kind=='country' else 15*strength)*(0.65+0.35*pulse)
            if color=='gold': r=21*(0.65+0.35*pulse)
            # National halos indicate approximate geography; count affects intensity only.
            if kind=='country':
                alpha=min(135,int((32+25*math.log2(max(1,count)))*pulse))
                target=country_layer
            else:
                alpha=min(255,int(220*pulse*strength)); target=city_layer
            spot=Image.new('RGBA',im.size)
            ImageDraw.Draw(spot).ellipse((x-r,y-r,x+r,y+r),fill=(*rgb,alpha))
            target.alpha_composite(spot)
            if kind!='country': cores.append((x,y,color,pulse,strength))
        im=Image.alpha_composite(im,country_layer.filter(ImageFilter.GaussianBlur(8)))
        im=Image.alpha_composite(im,city_layer.filter(ImageFilter.GaussianBlur(8)))
        draw=ImageDraw.Draw(im)
        for x,y,color,pulse,strength in cores:
            rgb=(255,221,156) if color=='gold' else (247,184,208)
            r=(3.3 if color=='gold' else 2.4)*(.45+.55*pulse)*strength
            bg=im.getpixel((round(x),round(y)))[:3]
            rgb=tuple(round(b+(c-b)*(.25+.75*pulse)) for b,c in zip(bg,rgb))
            draw.ellipse((x-r,y-r,x+r,y+r),fill=(*rgb,255))
            if color=='gold':
                draw.line((x-5,y,x+5,y),fill=(*rgb,255),width=1); draw.line((x,y-5,x,y+5),fill=(*rgb,255),width=1)
        frames.append(im.convert('RGB'))
    frames[0].save(out/'reader-map.png',optimize=True)
    frames[0].save(out/'reader-map.gif',save_all=True,append_images=frames[1:],duration=150,loop=0,optimize=False,disposal=2)

def main():
    p=argparse.ArgumentParser(); g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--notion',action='store_true');g.add_argument('--preview',action='store_true');g.add_argument('--local-json',type=Path)
    p.add_argument('--out',type=Path,default=ROOT/'public'); a=p.parse_args()
    points=aggregate([] if a.preview else read_notion() if a.notion else json.loads(a.local_json.read_text()),a.out)
    render(points,a.out)
if __name__=='__main__': main()

import json, urllib.request, datetime, pathlib
p=pathlib.Path('data.json')
data=json.loads(p.read_text()) if p.exists() else {'snapshots':[{'time':'2026-12-20T14:54:00+01:00','cents':110745495,'count':14204,'source':'manual'}]}
url='https://api.betterplace.org/de/api_v4/fundraising_events/58100.json'
with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'SpendenRadar/0.4','Accept':'application/json'}),timeout=30) as r:
    obj=json.load(r)
a,c=obj['donated_amount_in_cents'],obj['donations_count']
if type(a) is not int or type(c) is not int or min(a,c)<0: raise ValueError('Invalid API values')
data['snapshots'].append({'time':datetime.datetime.now(datetime.timezone.utc).isoformat(),'cents':a,'count':c,'source':'betterplace API'})
data['closed_at']=obj.get('closed_at')
p.write_text(json.dumps(data,indent=2)+'\n')

import urllib.parse
from zoneinfo import ZoneInfo
def visible_series():
    url='https://api.betterplace.org/de/api_v4/fundraising_events/58100/opinions.json?per_page=100'
    seen=set()
    days={}
    minutes={}
    cutoff=datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(days=3)
    for page in range(1000):
        with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'SpendenRadar/0.4','Accept':'application/json'}),timeout=30) as resp:
            obj=json.load(resp)
        rows=obj['data']
        before=len(seen)
        for row in rows:
            ident=row['id']
            if ident in seen: continue
            seen.add(ident)
            t=datetime.datetime.fromisoformat(row['created_at'].replace('Z','+00:00'))
            day=t.astimezone(ZoneInfo('Europe/Berlin')).date().isoformat()
            amount=row.get('donated_amount_in_cents')
            if amount is not None and type(amount) is not int: raise ValueError('Invalid donation amount')
            d=days.setdefault(day,[0,0,0])
            d[0]+=amount or 0
            d[1]+=1
            d[2]+=amount is not None
            if t>=cutoff:
                minute=t.astimezone(datetime.timezone.utc).replace(second=0,microsecond=0).isoformat()
                m=minutes.setdefault(minute,[0,0,0])
                m[0]+=amount or 0
                m[1]+=1
                m[2]+=amount is not None
        if rows and len(seen)==before: raise ValueError('Pagination stalled: no new records')
        links=obj.get('links',[])
        nxt=next((x.get('href') for x in links if x.get('rel')=='next'),None) if isinstance(links,list) else links.get('next')
        if isinstance(nxt,dict): nxt=nxt.get('href')
        if not nxt and len(rows)==100:
            nxt='https://api.betterplace.org/de/api_v4/fundraising_events/58100/opinions.json?per_page=100&page='+str(page+2)
        if not nxt:
            if len(seen)<max(14039, c-100): raise ValueError('Incomplete donation archive: '+str(len(seen)))
            break
        url=urllib.parse.urljoin(url,nxt)
        if urllib.parse.urlparse(url).hostname!='api.betterplace.org': raise ValueError('Unexpected pagination host')
    else: raise ValueError('Pagination limit')
    total=0
    points=[]
    for day,values in sorted(days.items()):
        total+=values[0]
        points.append({'day':day,'cents':total,'count':values[1],'known':values[2]})
    return {'as_of':datetime.datetime.now(datetime.timezone.utc).isoformat(),'records':len(seen),'points':points,'minutes':[[k,*v] for k,v in sorted(minutes.items())],'minute_coverage_start':cutoff.isoformat()}
try:
    data['visible_2026']=visible_series()
    data.pop('visible_error',None)
except Exception as exc:
    data['visible_error']=str(exc)
    print('Visible series not refreshed:',exc)
p.write_text(json.dumps(data,indent=2)+'\n')

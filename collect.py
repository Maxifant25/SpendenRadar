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

"""Produce a daily/weekly dollar funding dashboard from official data."""
from funding_view import summary
import zipfile
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import math
import os
from collections import defaultdict
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.request import Request, urlopen

STORAGE=Path(os.getenv("DB_PATH","state/monitor.sqlite")).parent
ET=ZoneInfo("America/New_York")
SERIES="SOFR SOFR99 IORB TGCRRATE EFFR RRPONTSYD RPONTTLD WRBWFRBL WDTGAL WALCL".split()
def download(url):
    req=Request(url,headers={"User-Agent":"Volscope/1.0"})
    with urlopen(req,timeout=12) as response: return response.read(4_000_000)
def fred_history(names, start, end):
    url="https://fred.stlouisfed.org/graph/fredgraph.csv?id="+",".join(names)
    # The undated export can be cached by FRED. Trim to our lookback after reading.
    if shutil.which('curl'):
        raw=subprocess.run(['curl','--fail','--silent','--show-error','--location',
            '--max-time','55','--max-filesize','8000000',url],
            capture_output=True,check=True,timeout=60).stdout
    else:
        raw=download(url)
    if raw.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files=[archive.read(i) for i in archive.infolist()
                   if i.filename.lower().endswith('.csv') and i.file_size<8_000_000]
    else:
        files=[raw]
    result={}
    for content in files:
        reader=csv.DictReader(io.StringIO(content.decode('utf-8-sig')))
        if not reader.fieldnames:continue
        datecol=reader.fieldnames[0]
        keys=set(names).intersection(reader.fieldnames)
        for row in reader:
            d=row[datecol]
            if not d or not start<=d<=end:continue
            for name in keys:
                val=row.get(name)
                if val not in (None,'','.'):
                    n=float(val)
                    if math.isfinite(n):result.setdefault(name,{})[d]=n
    return result

def update_fred(db,start,end,errors):
    handled=(OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile,subprocess.SubprocessError)
    try: rows=fred_history(SERIES,start,end)
    except handled: rows={}
    def one(name):
        try:return name,fred_history([name],start,end).get(name,{})
        except handled:return name,{}
    missing=[name for name in SERIES if not rows.get(name)]
    if missing:
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows.update(dict(pool.map(one,missing)))
    for name in SERIES:
        if rows.get(name):db.setdefault(name,{}).update(rows[name])
        else:errors.append(name)

def data():
    path=STORAGE/'funding.json'
    db=json.loads(path.read_text()) if path.exists() else {}
    now=datetime.now(ET)
    start=(now.date()-timedelta(days=295)).isoformat()
    end=now.date().isoformat()
    errors=[]
    update_fred(db,start,end,errors)
    try:
        url="https://markets.newyorkfed.org/api/rp/repo/all/results/last/100.json"
        records=json.loads(download(url))['repo']['operations']
        pairs=defaultdict(dict)
        for op in records:
            time=op.get('releaseTime')
            if op.get('auctionStatus')=='Results' and op.get('operationType')=='Repo' and op.get('term')=='Overnight' and op.get('operationMethod')=='Full Allotment' and time in ('08:15','13:30'):
                pairs[op['operationDate']][time]=float(op['totalAmtAccepted'])
        pairs={d:sum(v.values()) for d,v in pairs.items() if len(v)==2 and d<=end}
        # Confirm NY Fed amount units against FRED's daily aggregate before displaying them.
        overlap=[(v,db.get('RPONTTLD',{}).get(d)) for d,v in pairs.items() if v>0]
        scales=[s for s in (1,1000,1000000,1000000000) if any(f is not None and f>0 and abs(v/s-f)<0.00051 for v,f in overlap)]
        if len(scales)==1:
            db.setdefault('SRF',{}).update({d:v/scales[0] for d,v in pairs.items()})
        else:
            db.setdefault('SRF',{}).update({d:0 for d,v in pairs.items() if v==0})
        if not pairs or (len(scales)!=1 and any(pairs.values())):errors.append('SRF 金额核验')
    except (KeyError,ValueError,TypeError,OSError): errors.append('SRF')
    for k,v in db.items(): db[k]={d:n for d,n in v.items() if start<=d<=end}
    if not any(db.values()):raise RuntimeError('No funding data available')
    atomic(path,json.dumps(db))
    return db,errors,now
def atomic(path,content):
    tmp=path.with_suffix('.part');tmp.write_text(content);tmp.replace(path)
def join(db,keys,calc):
    series=[db.get(k,{}) for k in keys]
    return {d:calc(*[v[d] for v in series]) for d in sorted(set.intersection(*(set(v) for v in series)))}
def graph(title,series,unit,source,kind,n):
    rows=sorted(series.items())[-n:]
    if not rows:return '<article><h3>'+title+'</h3><p>等待对应数据</p></article>'
    last=rows[-1]; values=[v for d,v in rows];lo=min(values);hi=max(values)
    if kind=='bar' or unit=='bp':lo=min(lo,0);hi=max(hi,0)
    pad=(hi-lo)*.12 or 1
    lo-=pad;hi+=pad
    times=[date.fromisoformat(d).toordinal() for d,v in rows];span=max(1,times[-1]-times[0])
    x=lambda i:52+392*(times[i]-times[0])/span
    y=lambda v:12+103*(hi-v)/(hi-lo)
    def label(v):return f'{v:,.3f}'.rstrip('0').rstrip('.') if v else '0'
    traces=''
    for i,(d,v) in enumerate(rows):
        tip='<title>'+d+' · '+label(v)+' '+unit+'</title>'
        if kind=='bar':
            traces+=f'<path d="M{x(i):.1f},{y(0):.1f} V{y(v):.1f}" stroke-width="3">{tip}</path>'
        else:
            traces+=f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="2">{tip}</circle>'
    if kind!='bar':traces='<polyline fill="none" points="'+' '.join(f'{x(i):.1f},{y(v):.1f}' for i,v in enumerate(values))+'"/>'+traces
    axis=''
    for val in sorted(set((min(values),max(values),0) if lo<0<hi else (min(values),max(values)))):
        axis+=f'<line x1="52" x2="446" y1="{y(val):.1f}" y2="{y(val):.1f}"/><text x="48" y="{y(val)+4:.1f}" text-anchor="end">{label(val)}</text>'
    chart=f'<svg viewBox="0 0 460 142" aria-label="{title}走势图"><g class="grid">{axis}</g><g class="series">{traces}</g><text x="52" y="138">{rows[0][0]}</text><text x="446" y="138" text-anchor="end">{last[0]}</text></svg>'
    table=''.join('<tr><td>'+d+'</td><td>'+label(v)+'</td></tr>' for d,v in reversed(rows))
    return f'<article><h3>{title}</h3><strong>{label(last[1])} <small>{unit}</small></strong><p>数据日 {last[0]} · {source}</p>{chart}<details><summary>查看逐期数值</summary><table>{table}</table></details></article>'
def build(db,errors,now):
    def spread(a,b):return join(db,[a,b],lambda x,y:round((x-y)*100,4))
    def panel(t,s):return '<h2>'+t+'</h2><div class="cards">'+''.join(s)+'</div>'
    price=panel('融资价格 · 日度',[graph(t,spread(a,b),'bp',a+' / '+b,'line',60) for t,a,b in [
      ('担保融资利差','SOFR','IORB'),('回购尾部溢价','SOFR99','SOFR'),('三方回购利差','TGCRRATE','IORB'),('无担保融资利差','EFFR','IORB')]])
    usage=panel('联储工具用量 · 日度',[graph('常备回购成交额（两场合计）',db.get('SRF',{}),'十亿美元','纽约联储操作结果','bar',60),graph('隔夜逆回购（ON RRP）',db.get('RRPONTSYD',{}),'十亿美元','纽约联储 / FRED','line',60)])
    net=join(db,['WALCL','WDTGAL','RRPONTSYD'],lambda a,t,r:(a-t)/1000-r)
    stocks=panel('资产负债表 · 周三余额',[graph(t,join(db,[k],lambda x:x/1000),'十亿美元',k,'line',26) for t,k in [('准备金余额','WRBWFRBL'),('财政部一般账户（TGA）','WDTGAL'),('联储总资产','WALCL')]]+[graph('净流动性（经验估算）',net,'十亿美元','同日总资产 − TGA − ON RRP','line',26)])
    css='*{box-sizing:border-box}body{font:16px/1.5 system-ui,sans-serif;color:#16273a;background:#f2f5f8;margin:0}main{max-width:1320px;margin:auto;padding:20px}a{color:#14547c}h1{margin:14px 0 2px}h2{margin:24px 0 8px}p,small,summary{color:#516577}p{font-size:14px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(270px,100%),1fr));gap:10px}article{padding:16px;background:#fff;border:1px solid #dae1e7;border-radius:10px;min-width:0}h3{font-size:16px;margin:0}strong{font-size:26px}small{font-size:13px}svg{width:100%;display:block}.grid line{stroke:#d8e1e7}svg text{font:11px system-ui;fill:#516577}.series{stroke:#167186;fill:#167186;stroke-width:1.6}details{font-size:13px}table{width:100%;font-variant-numeric:tabular-nums}td:last-child{text-align:right}'
    css += '.reading{border:1px solid #dae1e7;border-left:5px solid;background:#fff;border-radius:10px;padding:16px 20px;margin:18px 0 24px}.reading h2{margin:0 0 12px}.reading p{margin:4px 0 12px;font-size:15px}.reading details{margin:0}'
    rates=max(db.get('SOFR',{}),default=''); ops=max(db.get('RRPONTSYD',{}),default='')
    timing=('利率观察日 '+rates+'；'+ops+' 的 SOFR 待发布或待同步。') if rates and ops and ops>rates else ''
    msg='上次采集有来源未返回：'+', '.join(errors)+'。可用项目保留原数据日期。' if errors else ''
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>美元流动性</title><style>'+css+'</style><main><a href="index.html">返回每日大屏</a><h1>美元流动性</h1><p>美东查询 '+now.strftime('%Y-%m-%d %H:%M')+' · 各图按官方观察日期展示。'+escape(timing+msg)+'</p>'+summary(db,now.date(),Path(os.getenv('DB_PATH',str(STORAGE/'monitor.sqlite'))))+price+usage+stocks+'<p>来源：<a href="https://www.newyorkfed.org/markets/reference-rates/sofr">纽约联储</a>、<a href="https://www.federalreserve.gov/releases/h41/">联储 H.4.1</a>、<a href="https://fred.stlouisfed.org/">FRED</a>。利差单位 bp，1 bp = 0.01 个百分点。价格层配对同日数据；正利差持续数日，可结合尾部溢价、常备回购用量复核；月末、季末的短期波动分开观察。周度净流动性仅作辅助观察。</p></main></html>'
if __name__=='__main__':
    db,errors,now=data();atomic(STORAGE/'liquidity.html',build(db,errors,now))
    print('Funding observations',[(k,len(v),max(v,default=None)) for k,v in db.items()],'errors',errors)

"""Explain conditions in US overnight funding markets using dated public observations."""
import json
import sqlite3
from contextlib import closing
from datetime import date
from statistics import median

RATE_KEYS = ('SOFR', 'IORB', 'TGCRRATE', 'EFFR', 'SOFR99')
TECH = {
    '中性': '隔夜融资暂未给科技股带来明显的额外压力，也缺乏资金持续转松的证据。观察 QQQ 时，还要看长期实际利率和盈利预期。',
    '偏紧': '短期美元融资压力持续。若信用利差也扩大或长期实际利率上升，依赖外部融资、利润更靠后的成长股更容易承压。',
    '边际转松': '短期融资压力有所缓解。若长期实际利率同步回落，成长股估值可能得到支持；盈利预期下修仍可能抵消这一点。',
    '局部偏紧': '部分融资指标出现压力。若其他市场利差跟随扩大，才有更强依据判断科技股面临融资逆风。',
}
def age(day, today):
    return (today - date.fromisoformat(day)).days

def classify(db, today):
    days = sorted(set.intersection(*(set(db.get(k, {})) for k in RATE_KEYS)))
    days = [d for d in days if d <= today.isoformat()][-23:]
    if len(days) < 23 or age(days[-1], today) > 5 or age(days[0], today) > 45 or age(days[-3], date.fromisoformat(days[-1])) > 6:
        return None
    def spreads(day):
        sofr, iorb, tgcr, effr, tail = [db[k][day] for k in RATE_KEYS]
        return tuple(round(100*x, 4) for x in (sofr-iorb, tgcr-iorb, effr-iorb, tail-sofr))
    rows = [spreads(d) for d in days]
    base = tuple(map(median, zip(*rows[:-3])))
    def signals(row):
        repo, tri, eff, tail = row
        confirmed = tri>=2 or tri>=base[1]+2 or eff>=0 or eff>=base[2]+2 or tail>=base[3]+3
        stressed = repo>=5 or (repo>0 and repo>=base[0]+2)
        easing = repo<=0 and repo<=base[0]-2 and (tri<=base[1]-2 or eff<=base[2]-2 or tail<=base[3]-3)
        return stressed, confirmed, easing
    recent = [signals(row) for row in rows[-3:]]
    if all(stress and other for stress, other, _ in recent):
        label = '偏紧'
    elif all(easing for _, _, easing in recent):
        label = '边际转松'
    elif recent[-1][0] or (recent[-1][1] and rows[-1][3]>=base[3]+3):
        label = '局部偏紧'
    else:
        label = '中性'
    return label, days[-1], rows[-1], base

def last_vix(path, today):
    if not path.is_file():return ''
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=1)) as conn:
            row = conn.execute('SELECT day,rows FROM daily_close WHERE day<=? ORDER BY day DESC LIMIT 1',(today.isoformat(),)).fetchone()
        if not row or age(row[0],today)>5:return ''
        value, _ = json.loads(row[1])['vix']
        note = '，标普500期权仍在为较大的波动定价。' if value>28 else '。'
        return f' 同看股市：{row[0]} 收盘 VIX {value:.2f}'+note
    except (sqlite3.Error, KeyError, TypeError, ValueError):return ''

def summary(db, today, path):
    result = classify(db, today)
    if not result:
        return '<section class="reading"><h2>美元隔夜融资 · 暂缓判断</h2><p>等待足够且日期对齐的近期利率数据。下方保留各指标最近一次公布值。</p></section>'
    label, day, (repo, tri, eff, tail), base = result
    bp = lambda n: ('+' if n>0 else '')+f'{n:g}'
    basis = (f'{day}，担保融资利差 {bp(repo)} bp，前20个观察日的中位数为 {bp(base[0])} bp。'
             f'三方回购和无担保融资利差分别为 {bp(tri)}、{bp(eff)} bp。回购尾部溢价 {tail:g} bp，基准为 {base[3]:g} bp。')
    tools = sorted((d,n) for d,n in db.get('SRF',{}).items() if d<=today.isoformat())
    if tools and age(tools[-1][0],today)<=5:
        d, n = tools[-1]
        basis += f' {d} 常备回购成交 {n*1000:g} 百万美元。' if n>=1 else f' {d} 常备回购成交 {n*100000:g} 万美元。'
    reserves=sorted((d,n) for d,n in db.get('WRBWFRBL',{}).items() if d<=today.isoformat())
    if len(reserves)>=2:
        (old,x),(new,y)=reserves[-2:]
        if age(new,today)<=12 and age(old,date.fromisoformat(new))==7:
            basis+=f' 截至 {new}，银行准备金较上周'+('增加' if y>=x else '减少')+f' {abs(y-x)/100:,.1f} 亿美元。'
    method = ('这是本看板的观察规则。比较最近3个共同数据日和此前20日的利差中位数。担保融资利差达到5 bp，或高于零且比基准高至少2 bp，记为压力。'
              '三方回购利差达到2 bp、无担保利差达到零、两者之一比基准高至少2 bp、或尾部溢价比基准高至少3 bp，均可提供交叉确认。'
              '两类信号同时连续3期出现判为偏紧；单日担保融资受压或尾部溢价跳升标为局部偏紧。'
              '担保融资利差连续3期不高于零且比基准低至少2 bp，同期三方或无担保利差低至少2 bp、或尾部低至少3 bp，判为边际转松。其余归为中性。'
              '工具用量和周度准备金供复核，月末、季末单日尖峰要结合随后几期观察。')
    color={'中性':'#35617d','偏紧':'#a43a2a','局部偏紧':'#9a5b13','边际转松':'#17705d'}[label]
    watch='接下来观察担保融资利差会不会持续走高，以及三方回购、无担保利差或尾部溢价是否一起上升。'
    if label=='偏紧':watch='接下来观察三项融资利差能否连续回落，以及常备回购用量是否减少。'
    return (f'<section class="reading" style="border-left-color:{color}"><h2>美元隔夜融资 · {label}</h2>'
            f'<h3>对美股科技股的含义</h3><p>{TECH[label]}{last_vix(path,today)}</p>'
            f'<h3>判断依据</h3><p>{basis}</p><p>{watch}</p>'
            f'<details><summary>判断规则与观察周期</summary><p>{method}</p></details></section>')

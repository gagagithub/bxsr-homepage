# -*- coding: utf-8 -*-
"""隔夜市场速递·取数(内地可直连源, akshare)。替代 Yahoo/FRED(内地被墙)。
覆盖:三大指数+DXY/中美国债/LPR/Mag7/油金/人民币/中国国债/实时新闻。输出 data.json(同schema)+内地字段。
所有调用带 signal.alarm 硬超时 + 重试(akshare 偶发 RemoteDisconnected)。"""
import os
BASE = os.path.dirname(os.path.abspath(__file__))
import socket; socket.setdefaulttimeout(20)
import signal, json, time, sys
import akshare as ak
import pandas as pd
import requests
from datetime import datetime, timezone, timedelta

OUT = f"{BASE}/data.json"

class TO(Exception): pass
signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TO()))
def retry(label, fn, tries=3, secs=20):
    last = None
    for k in range(tries):
        try:
            signal.alarm(secs); r = fn(); signal.alarm(0); return r
        except Exception as e:
            signal.alarm(0); last = e; time.sleep(1.2)
    print(f"!! {label} 失败: {type(last).__name__}: {str(last)[:80]}", file=sys.stderr)
    return None

def year(ts):  # 'YYYY-..' 或 Timestamp
    s = str(ts); return int(s[:4])

def series_metrics(dates, closes):
    """末值/前值/YTD基准(上一年最后收盘)。"""
    pairs = [(str(d)[:10], float(c)) for d, c in zip(dates, closes) if c == c and c is not None]
    if len(pairs) < 2: return None
    cur_d, cur = pairs[-1]; _, prev = pairs[-2]
    cy = int(cur_d[:4])
    prior = [c for d, c in pairs if int(d[:4]) < cy]
    base = prior[-1] if prior else pairs[0][1]
    return dict(cur=cur, prev=prev, day_pct=(cur-prev)/prev*100,
                ytd_pct=(cur-base)/base*100, cur_d=cur_d)

out = {"generated_utc": datetime.now(timezone.utc).isoformat()}

# ---- 1. 三大指数 + 美元指数(现价/日涨跌); 指数主走新浪, 此处为DXY+兜底 ----
g = retry("index_global_spot_em", lambda: ak.index_global_spot_em(), tries=4)
def gpick(name):
    if g is None: return (None, None)
    r = g[g["名称"] == name]
    return (float(r["最新价"].iloc[0]), float(r["涨跌幅"].iloc[0])) if len(r) else (None, None)
idx_now = {k: gpick(n) for k, n in {"DJI":"道琼斯","GSPC":"标普500","IXIC":"纳斯达克"}.items()}
dxy_now = gpick("美元指数")

# 东财全球行情在海外 runner 偶尔返回空响应，用同一美元指数的日线补齐。
if dxy_now[0] is None:
    def dxy_daily():
        resp = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB",
                            params={"range": "5d", "interval": "1d"}, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        resp.raise_for_status()
        chart = resp.json()["chart"]["result"][0]
        if chart["meta"]["symbol"] != "DX-Y.NYB":
            raise ValueError("美元指数代码不符")
        prices = [v for v in chart["indicators"]["quote"][0]["close"] if v is not None and v > 0]
        previous, latest = prices[-2:]
        return latest, (latest / previous - 1) * 100
    dxy_now = retry("美元指数日线", dxy_daily, tries=2) or (None, None)

# ---- 2. 指数 YTD(新浪历史) ----
SINA_IDX = {"DJI":".DJI", "GSPC":".INX", "IXIC":".IXIC"}
out["indices"] = {}
us_close_date = None
for k, sym in SINA_IDX.items():
    df = retry(f"index_us_daily_sina {sym}", lambda s=sym: ak.index_us_daily_sina(symbol=s))
    cur, day = idx_now[k]
    ytd = None
    if df is not None and len(df):
        m = series_metrics(df["date"], df["close"])
        if m:
            if k == "GSPC":
                us_close_date = m["cur_d"]
            ytd = m["ytd_pct"]
            if cur is None: cur, day = m["cur"], m["day_pct"]
    out["indices"][k] = dict(cur=cur, day_pct=day, ytd_pct=ytd)
    print(f"指数 {k}: cur={cur} day={day} ytd={ytd}")

# ---- 2b. A股三大指数(当日收盘) ----
# 2026-07-28 由「财经晨报」改「财经日报」(下午18:00发放)后新增: 下午读者最关心【今天A股收盘】,
# 原管线只有隔夜美股。源走新浪(spot 拿今日收盘+涨跌幅, daily 拿去年末基准算 YTD):
# 东财 index_global_spot_em 不含 A 股, 且东财在部分网络下会拒连, 新浪这两个接口稳定。
# ⚠只新增 out["cn_indices"], 不动 out["indices"], market-express 那条老管线不受影响。
CN_IDX = {"SH": ("sh000001", "上证指数"), "SZ": ("sz399001", "深证成指"), "CYB": ("sz399006", "创业板指")}
cn_spot = retry("index_zh_spot_sina", lambda: ak.index_zh_spot_sina())
out["cn_indices"] = {}
for k, (sym, nm) in CN_IDX.items():
    cur = day = ytd = None
    if cn_spot is not None and len(cn_spot):
        r = cn_spot[cn_spot["代码"] == sym]
        if len(r):
            cur = float(r["最新价"].iloc[0]); day = float(r["涨跌幅"].iloc[0])
    h = retry(f"index_zh_daily_sina {sym}", lambda s=sym: ak.index_zh_daily_sina(symbol=s), tries=2)
    if h is not None and len(h):
        pairs = [(str(d)[:10], float(c)) for d, c in zip(h["date"], h["close"]) if c == c and c is not None]
        if pairs:
            if cur is None:                       # spot 取不到就退回历史末值
                cur = pairs[-1][1]
                if len(pairs) >= 2:
                    day = (cur - pairs[-2][1]) / pairs[-2][1] * 100
            cy = int(pairs[-1][0][:4])
            prior = [c for d, c in pairs if int(d[:4]) < cy]
            base = prior[-1] if prior else pairs[0][1]
            if base and cur:                      # YTD 用今日 cur 对去年最后收盘, 不用历史末值(会差一天)
                ytd = (cur - base) / base * 100
    out["cn_indices"][k] = dict(cur=cur, day_pct=day, ytd_pct=ytd, name=nm)
    print(f"A股 {nm}: cur={cur} day={day} ytd={ytd}")

# ⚠2026-08-04 A股行情的时点标签必须按取数时刻说实话。起因=财经日报 cron 从北京16:05
# 提前到14:00(GitHub schedule 白天延迟越来越大), 而 A股 15:00 才收盘 —— 新浪 spot 的
# 「最新价」这时候是**盘中价**, 三个渲染端再写死"今日收盘"就是错的口径(50+读者会当收盘价看)。
# 周末/节假日 spot 返回的是最近交易日收盘价, 故周末单列。节假日检测不了(接受: 会写成"今日盘中",
# 数值仍是最近收盘价)。三个渲染端(H5/公众号正文/行情图)统一读这个字段, 口径单一来源。
_bj = datetime.now(timezone(timedelta(hours=8)))
if _bj.weekday() >= 5:
    out["cn_asof"] = "最新收盘"
elif (_bj.hour, _bj.minute) < (9, 30):
    out["cn_asof"] = "上一交易日收盘"
elif (_bj.hour, _bj.minute) >= (15, 0):
    out["cn_asof"] = "今日收盘"
else:
    out["cn_asof"] = f"今日盘中 {_bj:%H:%M}"
print(f"A股时点标签: {out['cn_asof']}")

# ---- 3. 中美国债收益率(含中国10年) ----
bd = retry("bond_zh_us_yield_em", lambda: ak.bond_zh_us_yield_em())
out["yields"] = {key: {"level": None, "bp": None} for key in ("Y1", "Y10", "Y30")}
out["cn_bond"] = {}
if bd is not None and len(bd) >= 2:
    last, prev = bd.iloc[-1], bd.iloc[-2]
    def yld(col):
        values = pd.to_numeric(bd[col], errors="coerce").dropna() if col in bd else []
        if len(values) < 2:
            return None, None
        return float(values.iloc[-1]), float(values.iloc[-1] - values.iloc[-2]) * 100
    for key, col in {"Y1":"美国国债收益率2年","Y10":"美国国债收益率10年","Y30":"美国国债收益率30年"}.items():
        lv, bp = yld(col); out["yields"][key] = dict(level=lv, bp=bp)
    cn10_lv, cn10_bp = yld("中国国债收益率10年")
    cn30_lv, _ = yld("中国国债收益率30年")
    out["cn_bond"] = dict(cn10=cn10_lv, cn10_bp=cn10_bp, cn30=cn30_lv, asof=str(last["日期"])[:10])
    print(f"美债 2/10/30: {out['yields']}")
    print(f"中国国债10年: {cn10_lv} ({cn10_bp:+.2f}bp)" if cn10_lv else "中国国债: NA")

# ---- 4. LPR ----
lpr = retry("interest_rate_lpr_em", lambda: ak.interest_rate_lpr_em())
out["lpr"] = {}
if lpr is not None:
    lpr = lpr.rename(columns={"1年期LPR": "LPR1Y", "5年期以上LPR": "LPR5Y", "日期": "TRADE_DATE"}).dropna(subset=["LPR1Y", "LPR5Y"])
if lpr is not None and len(lpr):
    r = lpr.iloc[-1]
    out["lpr"] = dict(y1=float(r["LPR1Y"]), y5=float(r["LPR5Y"]), date=str(r["TRADE_DATE"])[:10])
    print(f"LPR: {out['lpr']}")

# ---- 5. Mag7(新浪历史, 日+YTD) ----
M7 = ["AAPL","AMZN","MSFT","GOOGL","NVDA","TSLA","META"]
out["mag7"] = {}
for tk in M7:
    df = retry(f"stock_us_hist_sina {tk}", lambda t=tk: ak.stock_us_hist_sina(symbol=t), tries=2)
    m = series_metrics(df["date"], df["close"]) if df is not None and len(df) else None
    out["mag7"][tk] = dict(cur=m["cur"], day_pct=m["day_pct"], ytd_pct=m["ytd_pct"]) if m else None
    print(f"Mag7 {tk}: {'%.2f%% / YTD %.2f%%' % (m['day_pct'], m['ytd_pct']) if m else 'NA'}")

# ---- 6. 油/金 (USD计价, 新浪外盘期货 CL=NYMEX原油 / GC=COMEX黄金; YTD=年初首日收盘) ----
#    旧 futures_global_spot_em 的"原油/黄金当月连续"是东京盘日元计价(被价格区间挡掉→None→"服务器接入");
#    新浪外盘 futures_foreign_realtime_sina 才是美元计价, 内地+海外runner 均实测可达。
out["commodities"] = {}
def foreign_cmdty(sym, lo, hi):
    """sym=CL(NYMEX原油)/GC(COMEX黄金)。返回 (cur, day_pct, ytd_pct, name)。"""
    rt = retry(f"foreign_rt_{sym}", lambda: ak.futures_foreign_realtime_sina(symbol=sym))
    if rt is None or len(rt) == 0:
        return None, None, None, None
    row = rt.iloc[0]
    try:
        cur = float(row["最新价"])
    except Exception:
        return None, None, None, None
    if not (lo <= cur <= hi):          # 价格区间合理性校验(防取错/脏数据)
        return None, None, None, None
    try: day = float(row["涨跌幅"])
    except Exception: day = None
    name = str(row["名称"])
    ytd = None
    h = retry(f"foreign_hist_{sym}", lambda: ak.futures_foreign_hist_sina(symbol=sym))
    if h is not None and len(h) > 0:
        try:
            h = h.copy(); h["date"] = pd.to_datetime(h["date"])
            base = float(h[h["date"] >= pd.Timestamp(f"{datetime.now().year}-01-01")].iloc[0]["close"])
            if base > 0: ytd = (cur / base - 1) * 100
        except Exception:
            pass
    return cur, day, ytd, name
wti  = foreign_cmdty("CL", 20, 250)    # WTI ~ $86
gold = foreign_cmdty("GC", 800, 9000)  # COMEX ~ $4200
out["commodities"]["WTI"]  = dict(cur=wti[0],  day_pct=wti[1],  ytd_pct=wti[2],  src=wti[3])
out["commodities"]["GOLD"] = dict(cur=gold[0], day_pct=gold[1], ytd_pct=gold[2], src=gold[3])
print(f"油: {wti}  金: {gold}")

# ---- 7. 人民币(中行牌价, USD/CNY) + 美元指数 ----
_today = datetime.now().strftime("%Y%m%d")
_start = (datetime.now() - timedelta(days=20)).strftime("%Y%m%d")
boc = retry("fx_boc_rate_sina", lambda: ak.fx_boc_rate_sina(symbol="美元", start_date=_start, end_date=_today))
out["forex"] = {}
cny = None
if boc is not None:
    boc = boc.dropna(subset=["中行汇买价"])
if boc is not None and len(boc):
    r = boc.iloc[-1]
    cny = float(r["中行汇买价"]) / 100.0  # 牌价以"百"计, 取最新一日中行汇买价
out["forex"]["CNH"] = dict(cur=cny, day_pct=None)
out["forex"]["DXY"] = dict(cur=dxy_now[0], day_pct=dxy_now[1])
print(f"人民币(中行): {cny}  美元指数: {dxy_now}")

# ---- 8. 内地实时新闻(新浪全球财经) ----
news = retry("stock_news_global_sina", lambda: ak.stock_news_global_sina())
out["cn_news_raw"] = []
if news is not None and len(news):
    for _, r in news.head(20).iterrows():
        out["cn_news_raw"].append({"time": str(r["时间"]), "text": str(r["内容"])})
    print(f"新闻 {len(out['cn_news_raw'])} 条, 例: {out['cn_news_raw'][0]['text'][:40]}")

# ---- 9. 内地关键利率(给内地块) ----
cn_rates = []
if out["cn_bond"].get("cn10"):
    cn_rates.append(dict(lab="中国10年期国债收益率", val=f"{out['cn_bond']['cn10']:.4f}", unit="%",
                         note=f"{out['cn_bond']['cn10_bp']:+.1f}bp", cls=("down" if out['cn_bond']['cn10_bp']<0 else "up")))
if out["lpr"]:
    cn_rates.append(dict(lab="LPR  1年 / 5年以上", val=f"{out['lpr']['y1']:.2f} / {out['lpr']['y5']:.2f}", unit="%", note="月度", cls="flat"))
# 存款挂牌利率 / 分红险预定利率上限: 监管半静态, 后台维护(此处占位真实近似值)
cn_rates.append(dict(lab="大行3年期定存(挂牌)", val="1.50", unit="%", note="半静态·后台维护", cls="down"))
cn_rates.append(dict(lab="分红险预定利率上限", val="2.00", unit="%", note="监管口径·后台维护", cls="down"))
out["cn_rates_real"] = cn_rates

# 卡片的行情日期取标普日线的最后一个交易日。
out["data_date"] = us_close_date or "日期待确认"

json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=2)
print("\n已写", OUT)

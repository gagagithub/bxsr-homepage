# -*- coding: utf-8 -*-
"""读取 data.json -> 渲染 index.html (保心上人 隔夜市场速递·保险适配版)。
红涨绿跌(中国习惯)。市场解读/焦点/保险视角为基于真实数据的文案,生产环境改AI生成。
"""
import os
BASE = os.path.dirname(os.path.abspath(__file__))
import json
from datetime import datetime
from jinja2 import Template
from markupsafe import escape

D = json.load(open(f"{BASE}/data.json"))

def cls(v):       return "flat" if v is None else ("up" if v >= 0 else "down")
def ar(v):        return "·"    if v is None else ("▲" if v >= 0 else "▼")
def pct(v):       return "—"    if v is None else f"{v:+.2f}%"
def comma3(v):    return "—"    if v is None else f"{v:,.3f}"
def comma2(v):    return "—" if v is None else f"{v:,.2f}"

# ---- 指数 ----
IDX_NAME = {"DJI": "道琼斯指数", "GSPC": "标普500指数", "IXIC": "纳斯达克指数"}
indices = []
for k in ("DJI", "GSPC", "IXIC"):
    d = D["indices"][k]
    indices.append(dict(name=IDX_NAME[k], pts=comma3(d["cur"]), pct=pct(d.get("day_pct")),
                        cls=cls(d.get("day_pct")), ar=ar(d.get("day_pct")),
                        ytd=pct(d.get("ytd_pct")), ytd_cls=cls(d.get("ytd_pct"))))

# ---- 大宗 ----
COMM = {"WTI": ("WTI原油", "美元/桶 · 当月连续"), "GOLD": ("COMEX黄金", "美元/盎司 · 当月连续")}
commodities = []
for k in ("WTI", "GOLD"):
    d = D["commodities"][k]; nm, unit = COMM[k]
    commodities.append(dict(name=nm, unit=unit, price=comma2(d["cur"]), pct=pct(d.get("day_pct")),
                            cls=cls(d.get("day_pct")), ar=ar(d.get("day_pct")),
                            ytd=pct(d.get("ytd_pct")), ytd_cls=cls(d.get("ytd_pct"))))

# ---- 美债 ----
YL = {"Y1": "2年期", "Y10": "10年期", "Y30": "30年期"}   # bond_zh_us_rate 给美债2/10/30年
yields = []
for k in ("Y1", "Y10", "Y30"):
    d = D["yields"].get(k) or {}
    lvl = "—" if d.get("level") is None else f"{d['level']:.4f}"
    bp = "—" if d.get("bp") is None else f"{d['bp']:+.2f}bp"
    yields.append(dict(label=YL[k], level=lvl, bp=bp, cls=cls(d.get("bp")), ar=ar(d.get("bp"))))

# ---- 外汇 ----
def fxv(v, n): return "—" if v is None else f"{v:.{n}f}"
forex = []
cnh = D["forex"]["CNH"]; dxy = D["forex"]["DXY"]
forex.append(dict(label="人民币 (USD/CNY·中行)", value=fxv(cnh["cur"], 4),
                  chg=pct(cnh["day_pct"]), cls=cls(cnh["day_pct"]), ar=ar(cnh["day_pct"])))
forex.append(dict(label="美元指数 (DXY)", value=fxv(dxy["cur"], 2),
                  chg=pct(dxy["day_pct"]), cls=cls(dxy["day_pct"]), ar=ar(dxy["day_pct"])))

# ---- 七姐妹 ----
M7 = [("AAPL","苹果"),("AMZN","亚马逊"),("MSFT","微软"),("GOOGL","谷歌A"),
      ("NVDA","英伟达"),("TSLA","特斯拉"),("META","Meta")]
mag7 = []
for tk, cn in M7:
    d = D["mag7"].get(tk) or {}
    mag7.append(dict(tk=f"({tk})", cn=cn, pct=pct(d.get("day_pct")), cls=cls(d.get("day_pct")),
                     ytd=pct(d.get("ytd_pct")), ytd_cls=cls(d.get("ytd_pct"))))

# 文案生成失败时，仅展示本次实际取得的行情。
slogan = "保心上人 · 让天下人老有所养"
lead = "，".join(f"{row['name']} {row['pct']}" for row in indices) + "。"
focus_banner = focus_box = "行情按最近可取得的数据展示，缺失项以 — 标示。"
interpret = [dict(k=row["name"], t=f"指数 {row['pts']}，年初至今 {row['ytd']}。") for row in indices]
insure = []
cn_rates = D.get("cn_rates_real", [])
cn_news = [dict(date=item["time"], tx=escape(item["text"])) for item in D.get("cn_news_raw", [])[:3]]

# 若有 AI 文案(commentary.json) 则覆盖硬编码(全自动模式)
import os
_cj = f"{BASE}/commentary.json"
if os.path.exists(_cj):
    _c = json.load(open(_cj))
    lead = _c.get("lead", lead)
    focus_banner = _c.get("focus_banner", focus_banner)
    focus_box = _c.get("focus_box", focus_box)
    interpret = _c.get("interpret", interpret)
    insure = _c.get("insure", insure)
    print("[已套用 AI 文案 commentary.json]")

html = Template(open(f"{BASE}/template.html").read()).render(
    pub_date=os.environ.get("MX_PUB_DATE") or datetime.now().strftime("%Y-%m-%d"),
    data_date=D["data_date"], slogan=slogan,
    indices=indices, commodities=commodities, yields=yields, forex=forex,
    cn_rates=cn_rates, cn_news=cn_news,
    mag7=mag7, insure=insure, interpret=interpret,
    lead=lead, focus_banner=focus_banner, focus_box=focus_box,
)
open(f"{BASE}/index.html", "w").write(html)
print("已写 index.html")

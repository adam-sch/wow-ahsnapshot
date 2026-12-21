"""The trading plan as one self-contained web page: what to do now, the day's routine, and each
item's price over the last days against its buy limit and list price. No outside files."""

from __future__ import annotations

import json
import sqlite3

from . import umbral
from .plan import CUT, Plan, SPIKE_PEAK_HOURS, _points

DAYS_SHOWN = 4
_ORDER = {"BUY": 0, "LIST": 1, "WAIT": 2, "HOLD": 3, "SKIP": 4}


def page_data(conn: sqlite3.Connection, plan: Plan) -> dict:
    at = int(plan.at.timestamp())
    items = []
    for tp in plan.trades:
        bar_key = tp.trade.items[1].key if tp.trade.kind == "smelt" else None
        for ln in tp.lines:
            sells = ln.key == bar_key
            field = "minp" if sells else "mkt"       # the price the plan compares: see plan._smelt and _single
            items.append({
                "key": ln.key, "name": ln.name, "action": ln.action, "now": ln.now_price,
                "limit": None if sells else ln.buy_limit, "list": None if tp.trade.kind == "smelt" and not sells else ln.list_price,
                "units": ln.units, "held": ln.held, "listed": ln.listed, "cost": ln.unit_cost,
                "even": ln.unit_cost / (1 - CUT) if ln.unit_cost else None,
                "sells": sells, "kind": tp.trade.kind, "perBar": tp.trade.per_bar, "reason": ln.reason,
                "nextList": tp.next_list, "nextBuy": tp.next_buy,
                "pts": [[p["ts"], p[field]] for p in _points(conn, ln.key, at, DAYS_SHOWN) if p[field]]})
    items.sort(key=lambda i: _ORDER.get(i["action"], 9))
    buys = [i["name"] for i in items if i["action"] == "BUY"]
    lists = [i["name"] for i in items if i["action"] == "LIST"]
    title = ("Buy " + _join(buys) + " now" if buys else "Time to list " + _join(lists) if lists
             else "Nothing worth buying right now")
    return {"title": title, "at": at, "through": int(plan.data_through.timestamp()) if plan.data_through else None,
            "gold": plan.gold, "rush": [SPIKE_PEAK_HOURS[0], SPIKE_PEAK_HOURS[-1] + 1], "items": items,
            "credit": umbral.CREDIT}


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def render(conn: sqlite3.Connection, plan: Plan) -> str:
    # "<" escaped, so no text in the data can close the script element
    data = json.dumps(page_data(conn, plan), separators=(",", ":")).replace("<", "\\u003c")
    return TEMPLATE.replace("__DATA__", data)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Auction trading plan</title>
<meta name="claude:search" content="A daily auction house trading plan for a fantasy online game. It shows what to buy and list now, the price limits and amounts, a timeline of the trading day, and a price chart for each item against its buy limit. Dark green and linen look. Also: gold-making plan, price tracker, trading dashboard.">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{color-scheme:light dark;--bg:light-dark(#ecebe2,#1c2320);--card:light-dark(#f9f8f2,#262e2a);--ink:light-dark(#1f2723,#e9ece6);
--soft:light-dark(#56615a,#a5b0a8);--head:light-dark(#2f5139,#c4d8c2);--line:light-dark(#d3d3c6,#38433d);--price:light-dark(#3f8f5c,#5fa877);
--zone:light-dark(#3f8f5c26,#5fa8772e);--sell:light-dark(#8a5aa8,#b07cc6);--rush:light-dark(#1f27230f,#e9ece60f);--band:light-dark(#2f5139,#2b4735);
--thread:light-dark(#1f272309,#ffffff08)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;overflow-x:clip;background:
repeating-linear-gradient(0deg,var(--thread) 0 1px,transparent 1px 3px),repeating-linear-gradient(90deg,var(--thread) 0 1px,transparent 1px 4px),var(--bg)}
header,main,footer{padding-inline:max(16px,calc((100vw - 1160px)/2))}
header{background:var(--band);color:#f3f5ee;padding-block:28px 24px}
h1,h2{font-family:"Iowan Old Style",Palatino,"Palatino Linotype",Georgia,serif;font-weight:600;line-height:1.1;margin:0;text-wrap:balance}
h1{font-size:clamp(30px,5vw,46px)}
header p{margin:10px 0 0;color:#d3dfd0}
#day{position:relative;margin-top:26px;height:92px;font-size:14px}
#day div{position:absolute;white-space:nowrap}
#day .bar{top:34px;height:20px;border-radius:4px;background:#5d8a68}
#day .rush{background:#d9e6cf;z-index:1}
#day .mark{top:28px;width:2px;height:32px;background:#f3f5ee;z-index:2}
#day .up{top:0}#day .down{top:66px}
#day .now{top:22px;width:12px;height:44px;margin-left:-6px;z-index:3;border-radius:6px;background:#f3f5ee;border:3px solid var(--band)}
main{padding-block:22px 8px;display:grid;gap:14px}
article{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:8px 28px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px}
article.do{border:2px solid var(--price)}
h2{font-size:23px;color:var(--head)}
.do h2::after{content:attr(data-do);margin-left:10px;font:600 14px/1 system-ui,sans-serif;background:var(--price);color:light-dark(#fff,#10170f);border-radius:4px;padding:4px 8px;vertical-align:4px;white-space:nowrap}
dl{display:flex;flex-wrap:wrap;gap:6px 26px;margin:12px 0 8px}dt{font-size:14px;color:var(--soft)}dd{margin:0;font-size:25px;font-weight:600;font-variant-numeric:tabular-nums}
article p{margin:4px 0 0}.soft{color:var(--soft);font-size:15px}
figure{margin:0;position:relative}svg{display:block;width:100%;height:190px;touch-action:pan-y}
svg text{font:13px system-ui,sans-serif;fill:var(--soft)}
.tip{position:absolute;top:0;pointer-events:none;background:var(--ink);color:var(--card);font-size:14px;padding:3px 8px;border-radius:4px;white-space:nowrap;visibility:hidden}
footer{padding-block:12px 32px;color:var(--soft);font-size:15px}footer p{max-width:70ch}a{color:var(--head)}
@media(max-width:760px){article{grid-template-columns:minmax(0,1fr);padding:16px}#day{font-size:13px}}
</style></head><body>
<header><h1 id="title"></h1><p id="when"></p><div id="day" role="img" aria-label="Trading day, Pacific time: buy under the limits from 09:00 to 02:00, list Firewater and Dark Rune at 09:00, raid rush 15:00 to 19:00, smelt and list bars at 19:00."></div></header>
<main id="items"></main>
<footer><p>Prices are gold per unit. "Now" is the average of the cheapest 15% of units for things you buy, and the cheapest listing for bars. The shaded part of a chart is where the price is under the buy limit; grey columns are the raid rush. The limits come from the last 3 days and move with the market. A patch can break these patterns overnight.</p>
<p>Data by <a href="https://umbralmarket.com/forever">Umbral Market</a>. For personal use.</p></footer>
<script>{
const D=__DATA__,TZ="America/Los_Angeles",$=(t,p,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;p&&p.append(e);return e};
const g=c=>(c/1e4).toFixed(2)+" g",f=(ts,o)=>new Intl.DateTimeFormat("en-US",{timeZone:TZ,hourCycle:"h23",...o}).format(ts*1e3);
const hm=ts=>f(ts,{weekday:"short",hour:"2-digit",minute:"2-digit"}),hour=ts=>+f(ts,{hour:"2-digit"});
document.getElementById("title").textContent=D.title;
const when=document.getElementById("when"),day=document.getElementById("day"),X=h=>((h<4?h+24:h)-9)/17*100;
const tag=(c,l,w,x)=>{const e=$("div",day,c,x);e.style.left=l+"%";if(w)e.style.width=w+"%";return e};
tag("bar",0,100);tag("bar rush",X(D.rush[0]),X(D.rush[1])-X(D.rush[0]));tag("mark",0);tag("mark",X(19));
tag("up",0,0,"09:00 list Firewater, Dark Rune");tag("down",0,0,"Buy under the limit");tag("down",X(D.rush[0]),0,"Raid rush");
tag("up",X(19),0,"19:00 list bars");const end=tag("down",0,0,"02:00");end.style.left="auto";end.style.right="0";const now=tag("now",0);
const clock=()=>{const t=Date.now()/1e3,h=hour(t)+(+f(t,{minute:"2-digit"}))/60,age=D.through?(t-D.through)/3600:0;now.hidden=h>=2&&h<9;now.style.left=X(h)+"%";
when.textContent=`Plan made ${hm(D.at)} Pacific for ${D.gold} g, from prices at ${D.through?hm(D.through):"?"}.`+(age>3?` Those prices are now ${Math.round(age)} hours old: check before you buy.`:"")};
clock();setInterval(clock,6e4);
const charts=[];
for(const i of D.items){
 const act=i.action==="BUY"||i.action==="LIST",a=$("article",document.getElementById("items"),act?"do":""),l=$("div",a);
 $("h2",l,"",i.name).dataset.do=i.action==="BUY"?"Buy now":"List now";
 const dl=$("dl",l),kv=(k,v)=>{const d=$("div",dl);$("dt",d,"",k);$("dd",d,"",v)};
 if(i.now!=null)kv("Now",g(i.now));if(i.limit!=null)kv("Buy at or under",g(i.limit));if(i.list!=null)kv("List at",g(i.list));
 if(i.action==="BUY")$("p",l,"",`Up to ${i.units}, about ${Math.round(i.units*i.now/1e4)} g`+(i.kind==="smelt"&&i.perBar>1?`. Makes ${Math.floor(i.units/i.perBar)} bars.`:"."));
 else if(i.limit!=null&&i.now>i.limit)$("p",l,"",`${g(i.now-i.limit)} too dear. When it drops, buy up to ${i.units}.`);
 else if(i.action==="SKIP"||i.sells)$("p",l,"",i.reason[0].toUpperCase()+i.reason.slice(1)+".");
 if(i.held)$("p",l,"",`You hold ${i.held}`+(i.listed?`, ${i.listed} of them listed`:"")+(i.cost?`. They cost ${g(i.cost)} each; you break even at ${g(i.even)}.`:"."));
 if(i.list!=null)$("p",l,"soft","List: "+(i.nextList==="now"?"now":i.nextList));
 const fig=$("figure",a),svg=document.createElementNS("http://www.w3.org/2000/svg","svg");fig.append(svg);svg.setAttribute("role","img");
 svg.setAttribute("aria-label",`${i.name} price, last ${i.pts.length} hours`);charts.push([i,svg,$("div",fig,"tip")])}
const S=(p,t,o,x)=>{const e=document.createElementNS("http://www.w3.org/2000/svg",t);for(const k in o)e.setAttribute(k,o[k]);if(x!=null)e.textContent=x;p.append(e);return e};
const draw=([i,svg,tip])=>{
 const W=svg.clientWidth,H=190,L=44,R=W-42,T=16,B=H-24,P=i.pts;svg.replaceChildren();if(!W||P.length<2)return;
 const refs=[i.limit,i.list].filter(v=>v!=null),sorted=P.map(p=>p[1]).sort((a,b)=>a-b),cap=Math.max(sorted[Math.floor(sorted.length*.98)]*1.08,...refs.map(v=>v*1.08));
 const lo=Math.min(sorted[0],...refs)*.94,t0=P[0][0],t1=P.at(-1)[0],x=t=>L+(t-t0)/(t1-t0)*(R-L),y=v=>B-(Math.min(v,cap)-lo)/(cap-lo)*(B-T);
 for(const p of P){const h=hour(p[0]);if(i.kind==="spike"&&h===D.rush[0]){const a=x(p[0]),b=Math.min(R,x(p[0]+(D.rush[1]-D.rush[0])*3600));S(svg,"rect",{x:a,y:T,width:b-a,height:B-T,fill:"var(--rush)"})}
  if(h===0&&x(p[0])<R-30)S(svg,"text",{x:x(p[0])+4,y:H-6},f(p[0],{weekday:"short"})),S(svg,"line",{x1:x(p[0]),x2:x(p[0]),y1:T,y2:B+6,stroke:"var(--line)"})}
 for(const k of[0,.5,1]){const v=lo+(cap-lo)*k;S(svg,"text",{x:L-6,y:y(v)+4,"text-anchor":"end"},(v/1e4).toFixed(2))}
 if(i.limit!=null)S(svg,"rect",{x:L,y:y(i.limit),width:R-L,height:B-y(i.limit),fill:"var(--zone)"});
 S(svg,"path",{d:P.map((p,n)=>(n?"L":"M")+x(p[0]).toFixed(1)+" "+y(p[1]).toFixed(1)).join(""),fill:"none",stroke:"var(--price)","stroke-width":2,"stroke-linejoin":"round"});
 const near=i.list!=null&&i.limit!=null&&y(i.limit)-y(i.list)<15,ref=(v,c,s,dy)=>{
  S(svg,"line",{x1:L,x2:R,y1:y(v),y2:y(v),stroke:c,"stroke-width":1.5,"stroke-dasharray":"5 4"});
  S(svg,"text",{x:R+9,y:y(v)+4+dy,style:"font-weight:600;fill:var(--ink)"},s)};
 if(i.list!=null)ref(i.list,"var(--sell)","list",near?-7:0);if(i.limit!=null)ref(i.limit,"var(--price)","limit",near?7:0);
 S(svg,"circle",{cx:x(t1),cy:y(P.at(-1)[1]),r:4.5,fill:"var(--price)",stroke:"var(--card)","stroke-width":2});
 const c=S(svg,"line",{y1:T,y2:B,stroke:"var(--ink)",visibility:"hidden"}),off=()=>{c.setAttribute("visibility","hidden");tip.style.visibility="hidden"};
 svg.onpointermove=e=>{const m=e.clientX-svg.getBoundingClientRect().left,p=P.reduce((a,b)=>Math.abs(x(b[0])-m)<Math.abs(x(a[0])-m)?b:a),q=x(p[0]);
  c.setAttribute("x1",q);c.setAttribute("x2",q);c.setAttribute("visibility","visible");tip.textContent=`${hm(p[0])}  ${g(p[1])}`;tip.style.visibility="visible";tip.style.left=Math.max(0,Math.min(W-tip.offsetWidth,q-tip.offsetWidth/2))+"px"};
 svg.onpointerleave=off};
const ro=new ResizeObserver(es=>es.forEach(e=>draw(charts.find(c=>c[1]===e.target))));charts.forEach(c=>ro.observe(c[1]));
}</script></body></html>
"""

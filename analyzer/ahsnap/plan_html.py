"""The trading plan as one self-contained web page: what to do now, the day's routine, and each
item's price over the last days against its buy limit and list price. No outside files."""

from __future__ import annotations

import json
import sqlite3

from . import umbral
from .plan import (CUT, TRIAL, WEEKLY_BUY, WEEKLY_SELL, Plan, SPIKE_PEAK_HOURS, _next_slot, _points, break_even,
                   fee_text)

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
                "even": break_even(ln), "hours": ln.hours, "fee": fee_text(ln),
                "sells": sells, "kind": tp.trade.kind, "perBar": tp.trade.per_bar, "reason": ln.reason,
                "nextList": tp.next_list, "note": tp.trade.note if ln.action != "SKIP" else "",
                "gain": _gain(ln),
                "pts": [[p["ts"], p[field]] for p in _points(conn, ln.key, at, DAYS_SHOWN) if p[field]]})
    items.sort(key=lambda i: (_ORDER.get(i["action"], 9), (i["now"] or 1e12) / (i["limit"] or 1)))
    buys = [i["name"] for i in items if i["action"] == "BUY"]
    lists = [i["name"] for i in items if i["action"] == "LIST"]
    title = ("Buy " + _join(buys) + " now" if 0 < len(buys) < 4 else f"{len(buys)} things to buy now" if buys
             else "Time to list " + _join(lists) if lists else "Nothing worth buying right now")
    return {"title": title, "at": at, "through": int(plan.data_through.timestamp()) if plan.data_through else None,
            "gold": plan.gold, "held": round(plan.held_g), "weekend": _next_slot(plan.at, WEEKLY_BUY), "sell": _next_slot(plan.at, WEEKLY_SELL), "rush": [SPIKE_PEAK_HOURS[0], SPIKE_PEAK_HOURS[-1] + 1], "items": items,
            "trial": TRIAL, "credit": umbral.CREDIT}


def _gain(ln) -> float | None:
    """Copper gained after the cut if what the line says to buy, or what you hold, sells at the list price.
    The deposit of that listing comes back with the sale; deposits lost before it are counted."""
    if not ln.list_price:
        return None
    if ln.action == "BUY":
        return ln.units * (ln.list_price * (1 - CUT) - ln.now_price)
    return ln.held * (ln.list_price * (1 - CUT) - ln.unit_cost - ln.lost) if ln.held and ln.unit_cost else None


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
h3{font:600 22px/1.2 "Iowan Old Style",Palatino,Georgia,serif;color:var(--head);margin:18px 0 0}
.list{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden}
details{border-top:1px solid var(--line)}details:first-of-type{border-top:0}
summary,.cols{display:grid;grid-template-columns:minmax(0,4fr) minmax(0,3fr) repeat(3,minmax(0,1.3fr));gap:4px 14px;align-items:center;padding:11px 20px;font-variant-numeric:tabular-nums}
summary{cursor:pointer;min-height:44px;list-style:none}summary::-webkit-details-marker{display:none}summary:hover{background:var(--rush)}summary:focus-visible{outline:2px solid var(--price);outline-offset:-3px}
summary b{font-weight:600}summary span,.cols span{text-align:right}.cols{color:var(--soft);font-size:14px;border-bottom:1px solid var(--line)}
.away{text-align:left!important;display:flex;align-items:center;gap:8px;font-size:14px;color:var(--soft)}.away i{height:8px;border-radius:0 4px 4px 0;background:var(--price);flex:none}
details>div{padding:0 20px 14px}
footer{padding-block:12px 32px;color:var(--soft);font-size:15px}footer p{max-width:70ch}a{color:var(--head)}
@media(max-width:760px){article{grid-template-columns:minmax(0,1fr);padding:16px}#day{font-size:13px}
summary,.cols{grid-template-columns:repeat(3,minmax(0,1fr));padding-inline:16px}summary b{grid-column:1/3}.cols :nth-child(-n+2){display:none}.away{justify-content:flex-end}.away i{display:none}summary span,.cols span{text-align:left}.away{text-align:right!important}}
</style></head><body>
<header><h1 id="title"></h1><p id="when"></p><p id="trial"></p><div id="day" role="img" aria-label="Trading day, Pacific time: buy under the limits from 09:30 to midnight, list Firewater and Dark Rune between 11:00 and 15:00, raid rush 15:00 to 19:00."></div></header>
<main><div id="items" style="display:grid;gap:14px"></div><h3 id="wh">Weekend buys</h3><p id="wp" style="margin:0"></p><div id="weekend" class="list"><div class="cols"><span style="text-align:left">Item</span><span style="text-align:left">Against the limit</span><span>Now</span><span>Buy at</span><span>Up to</span></div></div><h3>Quick trades, waiting for a lower price</h3><div id="watch" class="list"><div class="cols"><span style="text-align:left">Item</span><span style="text-align:left">Above the limit</span><span>Now</span><span>Buy at</span><span>List at</span></div></div></main>
<footer><p>Prices are gold per unit. "Now" is the average of the cheapest 15% of units on the market. Tap a waiting item for its chart. The auction house keeps your deposit on what does not sell or is cancelled; every limit here leaves a margin after one failed listing. The shaded part of a chart is where the price is under the buy limit; grey columns are the raid rush. The limits come from the last 3 days and move with the market. A patch can break these patterns overnight.</p>
<p>Data by <a href="https://umbralmarket.com/forever">Umbral Market</a>. For personal use.</p></footer>
<script>{
const D=__DATA__,TZ="America/Los_Angeles",$=(t,p,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;p&&p.append(e);return e};
const g=c=>(c/1e4).toFixed(2)+" g",f=(ts,o)=>new Intl.DateTimeFormat("en-US",{timeZone:TZ,hourCycle:"h23",...o}).format(ts*1e3);
const hm=ts=>f(ts,{weekday:"short",hour:"2-digit",minute:"2-digit"}),hour=ts=>+f(ts,{hour:"2-digit"});
document.getElementById("title").textContent=D.title;
document.getElementById("trial").textContent=D.trial;const when=document.getElementById("when"),day=document.getElementById("day"),X=h=>((h<4?h+24:h)-9)/15*100;
const tag=(c,l,w,x)=>{const e=$("div",day,c,x);e.style.left=l+"%";if(w)e.style.width=w+"%";return e};
tag("bar",0,100);tag("bar rush",X(D.rush[0]),X(D.rush[1])-X(D.rush[0]));tag("mark",X(11));tag("mark",X(15));
tag("up",X(11),0,"List Firewater, Dark Rune 11:00-15:00");tag("down",0,0,"Buy under the limit");tag("down",X(D.rush[0]),0,"Raid rush");
const end=tag("down",0,0,"24:00");end.style.left="auto";end.style.right="0";const now=tag("now",0);
const clock=()=>{const t=Date.now()/1e3,h=hour(t)+(+f(t,{minute:"2-digit"}))/60,age=D.through?(t-D.through)/3600:0;now.hidden=h<9;now.style.left=X(h)+"%";
when.textContent=`Plan made ${hm(D.at)} Pacific for ${D.gold} g`+(D.held?`, ${D.held} g of it in stock`:"")+`, from prices at ${D.through?hm(D.through):"?"}.`+(age>3?` Those prices are now ${Math.round(age)} hours old: check before you buy.`:"")};
clock();setInterval(clock,6e4);
const charts=[];
const chart=(i,p)=>{const fig=$("figure",p),svg=document.createElementNS("http://www.w3.org/2000/svg","svg");fig.append(svg);svg.setAttribute("role","img");
 svg.setAttribute("aria-label",`${i.name} price, last ${i.pts.length} hours`);charts.push([i,svg,$("div",fig,"tip")])};
const watch=document.getElementById("watch"),dear=Math.max(1,...D.items.filter(i=>i.action==="WAIT"&&i.limit).map(i=>Math.min(i.now/i.limit-1,1)))||1;let waiting=0;const weekend=document.getElementById("weekend");
document.getElementById("wp").textContent=D.weekend==="now"?"Buy now, until Saturday midnight. Keep them and list from Tuesday 16:00 to Thursday 16:00.":`Raid consumables: buy from ${D.weekend}, when they are cheapest, and sell from Tuesday 16:00 to Thursday 16:00. Not before: the limits move until then.`;
for(const i of D.items){
 const act=i.action==="BUY"||i.action==="LIST";
 if(!act&&!i.held&&!i.sells){const wk=i.kind==="weekly";waiting+=!wk;const d=$("details",wk?weekend:watch),m=$("summary",d);$("b",m,"",i.name);const w=$("span",m,"away"),over=i.limit&&i.now?i.now/i.limit-1:null;
  if(over>0)$("i",w).style.width=Math.max(2,Math.min(over,1)/dear*60)+"%";w.append(over==null?"no prices yet":over>0?Math.max(1,Math.round(over*100))+"% above":wk?Math.round(-over*100)+"% under":i.reason);
  for(const v of[i.now,i.limit])$("span",m,"",v==null?"-":g(v));$("span",m,"",wk?i.units||"-":i.list==null?"-":g(i.list));const n=$("div",d);chart(i,n);if(i.note)$("p",n,"soft","Tested "+i.note+".");continue}
 const a=$("article",document.getElementById("items"),act?"do":""),l=$("div",a);
 $("h2",l,"",i.name).dataset.do=i.action==="BUY"?"Buy now":"List now";
 const dl=$("dl",l),kv=(k,v)=>{const d=$("div",dl);$("dt",d,"",k);$("dd",d,"",v)};
 if(i.now!=null)kv("Now",g(i.now));if(i.limit!=null&&i.action==="BUY")kv("Buy at or under",g(i.limit));if(i.list!=null)kv("List at",g(i.list));
 if(i.action==="BUY")$("p",l,"",`Buy up to ${i.units}, about ${Math.round(i.units*i.now/1e4)} g.`+(i.gain?` Makes about ${Math.round(i.gain/1e4)} g if it all sells.`:""));
 if(i.kind==="weekly"&&i.action!=="LIST")$("p",l,"","Keep them, then list from Tuesday 16:00 to Thursday 16:00 at the going price.");
 if(i.held)$("p",l,"",`You hold ${i.held}`+(i.listed?`, ${i.listed} of them listed`:"")+(i.cost?`. They cost ${g(i.cost)} each; you break even at ${g(i.even)}.`:".")+(i.gain>0&&i.action!=="BUY"?` Makes about ${Math.round(i.gain/1e4)} g if it all sells.`:""));
 if(i.sells)$("p",l,"",i.reason[0].toUpperCase()+i.reason.slice(1)+".");
 if(i.list!=null)$("p",l,"soft",(i.kind==="weekly"?"List now, 1 copper under the cheapest,":i.kind==="swing"?"List straight away":"List "+(i.nextList==="now"?"now":i.nextList))+` for ${i.hours} hours.`);
 if(i.fee)$("p",l,"",i.fee[0].toUpperCase()+i.fee.slice(1)+".");
 if(i.note)$("p",l,"soft","Tested "+i.note+".");chart(i,a)}
if(!waiting)watch.hidden=true;if(weekend.children.length<2)weekend.hidden=document.getElementById("wh").hidden=document.getElementById("wp").hidden=true;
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

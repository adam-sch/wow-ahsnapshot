/* Original pixel art, drawn in code: an orc auctioneer, a dwarf trader and coins.
   AhsArt.orc(canvas, scale, {pose:"idle|up|down|sleep", frame:0|1, blink:bool, shout:bool})
   AhsArt.dwarf(canvas, scale, {pose:"idle|drink|count|sleep", frame:0|1, blink:bool})
   AhsArt.coin(canvas, scale, "gold|silver|copper", frame 0..3)
   Each call sizes the canvas in whole pixels and paints it. Nothing is loaded from outside. */
const AhsArt=(()=>{
const RAMPS={
 stone:["#0f0d1a","#191628","#262139","#38304a","#50445a","#6f5d66","#957c6d","#c2a27a"],
 wood:["#140b12","#231318","#381e1e","#532f23","#74452a","#996234","#c08744","#e5b664"],
 dark:["#0b0812","#120d18","#1c1420","#2a1d28","#3c2a30","#543c38","#725443","#957252"],
 green:["#0c1a1a","#143026","#1f4a2e","#326836","#4b873c","#6fa845","#9bc855","#cfe67c"],
 skin:["#2a1018","#4c1e22","#7a3529","#a9583a","#cf8152","#eaa878","#fccb9c","#ffe9c8"],
 ruddy:["#33101a","#5e1d22","#8e322a","#bd5038","#e07650","#f59c74","#ffc49c","#ffe2c4"],
 red:["#240a14","#47111a","#75201a","#a6351b","#d15620","#ee8030","#ffb04e","#ffdb86"],
 hair:["#09070f","#100d18","#1a1624","#272135","#383048","#50465e","#706478","#978a94"],
 leather:["#150b11","#27141a","#40231f","#5f3928","#825335","#a87546","#cb9a60","#e8c68c"],
 iron:["#0f111c","#1c2030","#2e3549","#475167","#68768a","#93a1ac","#c3cdca","#f4f6e6"],
 gold:["#28100f","#542511","#874812","#bd7616","#e6a623","#fbd04a","#fff08e","#fffbdc"],
 cloth:["#1a0713","#390c1b","#601423","#8c1f29","#b8342f","#dc5a3e","#f48e5c","#ffc48c"],
 blue:["#0a0d20","#121a3c","#1c2d5e","#2a4781","#3e6aa3","#5f93bf","#90bfd6","#cde8e8"],
 moss:["#0a1416","#11241f","#1b3a29","#2b5433","#44713d","#69904a","#98b05f","#cdd38a"],
 violet:["#120a22","#23133d","#3b205c","#58337d","#7a4f9c","#a076b8","#c8a5d2","#ecd6ec"],
 bone:["#33242a","#5c4640","#8a7158","#b69c74","#d9c496","#f0e2b8","#fdf6d8","#ffffff"],
 paper:["#3a2622","#614431","#8a6844","#b3905f","#d2b47f","#e8d09c","#f4e4b8","#fdf5d6"],
 fire:["#3c0d14","#7a1a12","#bc3410","#ee6414","#ff9c22","#ffcf4a","#fff194","#fffde4"],
 silver:["#1a1d2c","#30364a","#4d5870","#75839a","#a2b0be","#ccd6da","#eaf0ec","#ffffff"],
 copper:["#230d10","#481a16","#74301c","#a24c26","#cc7038","#ea9a5a","#fcc890","#fff0d0"],
 glow:["#5a2408","#8a3c08","#c06010","#f09020","#ffc040","#ffe070","#fff4b0","#ffffff"],
 snow:["#1b2140","#2a3560","#41528a","#6278ae","#8ea5cc","#bccfe4","#e2edf4","#ffffff"],
};
const NAMES=Object.keys(RAMPS),IDX=Object.fromEntries(NAMES.map((n,i)=>[n,i+1]));
const rgb=h=>[parseInt(h.slice(1,3),16),parseInt(h.slice(3,5),16),parseInt(h.slice(5,7),16)];
const TAB=[null,...NAMES.map(n=>RAMPS[n].map(rgb))];
const BAY=[0,8,2,10,12,4,14,6,3,11,1,9,15,7,13,5].map(v=>(v+.5)/16-.5);
const spline=(p,seg=8)=>{const o=[],n=p.length;for(let i=0;i<n;i++){const a=p[(i+n-1)%n],b=p[i],c=p[(i+1)%n],d=p[(i+2)%n];
 for(let s=0;s<seg;s++){const t=s/seg,t2=t*t,t3=t2*t,f=k=>.5*(2*b[k]+(c[k]-a[k])*t+(2*a[k]-5*b[k]+4*c[k]-d[k])*t2+(3*b[k]-a[k]-3*c[k]+d[k])*t3);o.push([f(0),f(1)])}}return o};
class Art{
 constructor(w,h){this.w=w;this.h=h;this.m=new Uint8Array(w*h);this.l=new Float32Array(w*h);this.r=new Uint8Array(w*h);this.clip=h;this.ox=0;this.oy=0}
 px(x,y,mat,lev=.5){x=Math.round(x+this.ox);y=Math.round(y+this.oy);if(x<0||y<0||x>=this.w||y>=this.clip)return this;const i=y*this.w+x;if(mat){this.m[i]=IDX[mat];this.l[i]=lev}else this.m[i]=0;this.r[i]=0;return this}
 shade(x,y,k){x=Math.round(x+this.ox);y=Math.round(y+this.oy);if(x>=0&&y>=0&&x<this.w&&y<this.clip)this.l[y*this.w+x]*=k;return this}
 rect(x,y,w,h,mat,lev=.5){for(let j=0;j<h;j++)for(let i=0;i<w;i++)this.px(x+i,y+j,mat,lev);return this}
 /* one solid part: a mask, puffed up into a soft volume, lit from the upper left */
 part(inside,x0,y0,x1,y1,mat,o={}){
  const {lev=.5,amt=.5,bev=8,edge=.55,drop=.62,rim=1,lx=-.5,ly=-.66}=o;x0=Math.floor(x0)-1;y0=Math.floor(y0)-1;x1=Math.ceil(x1)+1;y1=Math.ceil(y1)+1;
  const w=x1-x0+1,h=y1-y0+1,D=new Float32Array(w*h);for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++)if(inside(x0+i,y0+j))D[j*w+i]=99;
  const at=(i,j)=>D[j*w+i];
  for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++){const k=j*w+i;if(D[k])D[k]=Math.min(D[k],D[k-1]+1,D[k-w]+1,D[k-w-1]+1.4,D[k-w+1]+1.4)}
  for(let j=h-2;j>0;j--)for(let i=w-2;i>0;i--){const k=j*w+i;if(D[k])D[k]=Math.min(D[k],D[k+1]+1,D[k+w]+1,D[k+w+1]+1.4,D[k+w-1]+1.4)}
  let H=D.map(d=>{const q=1-Math.min(d,bev)/bev;return Math.sqrt(1-q*q)*bev});
  for(let n=0;n<2;n++){const B=H.slice();for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++){const k=j*w+i;if(D[k])B[k]=(H[k]*2+H[k-1]+H[k+1]+H[k-w]+H[k+w])/6}H=B}
  if(drop<1)for(let j=0;j<h;j++)for(let i=0;i<w;i++)if(D[j*w+i]){this.shade(x0+i+1,y0+j+2,drop);if(o.deep)this.shade(x0+i+2,y0+j+4,drop)}
  for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++){const k=j*w+i;if(!D[k])continue;const X=Math.round(x0+i+this.ox),Y=Math.round(y0+j+this.oy);if(X<0||Y<0||X>=this.w||Y>=this.clip)continue;
   const nx=(H[k-1]-H[k+1])/2,ny=(H[k-w]-H[k+w])/2,q=1/Math.hypot(nx,ny,1),z=.56;let v=(nx*-lx*-1+ny*-ly*-1+z)*q;
   let L=lev+amt*(v-z);if(D[k]<=1){L-=(nx*lx+ny*ly<0?.5:.12)*edge*.5}
   const p=Y*this.w+X;this.m[p]=IDX[mat];this.l[p]=Math.max(0,L);this.r[p]=rim&&D[k]<=2&&D[k]>1&&nx<-.45&&ny>-.9?1:0}
  return this}
 poly(p,mat,o={}){if(!o.hard)p=spline(p);let a=1e9,b=1e9,c=-1e9,d=-1e9;for(const[x,y]of p){a=Math.min(a,x);b=Math.min(b,y);c=Math.max(c,x);d=Math.max(d,y)}
  return this.part((x,y)=>{let s=false;for(let i=0,j=p.length-1;i<p.length;j=i++){const[xi,yi]=p[i],[xj,yj]=p[j];if((yi>y)!==(yj>y)&&x<(xj-xi)*(y-yi)/(yj-yi)+xi)s=!s}return s},a,b,c,d,mat,o)}
 ell(cx,cy,rx,ry,mat,o={}){const t=o.rot||0,c=Math.cos(t),s=Math.sin(t),R=Math.max(rx,ry);return this.part((x,y)=>{const u=(x-cx)*c+(y-cy)*s,v=(y-cy)*c-(x-cx)*s;return u*u/rx/rx+v*v/ry/ry<=1},cx-R,cy-R,cx+R,cy+R,mat,{bev:Math.min(rx,ry),...o})}
 limb(x0,y0,r0,x1,y1,r1,mat,o={}){const dx=x1-x0,dy=y1-y0,q=dx*dx+dy*dy||1,R=Math.max(r0,r1);return this.part((x,y)=>{const t=Math.max(0,Math.min(1,((x-x0)*dx+(y-y0)*dy)/q));return Math.hypot(x-x0-dx*t,y-y0-dy*t)<=r0+(r1-r0)*t},Math.min(x0,x1)-R,Math.min(y0,y1)-R,Math.max(x0,x1)+R,Math.max(y0,y1)+R,mat,{bev:R,...o})}
 /* a lock of hair or a line: a curve that gets thinner */
 lock(a,b,c,w0,w1,mat,lev){const n=Math.ceil(Math.hypot(b[0]-a[0],b[1]-a[1])+Math.hypot(c[0]-b[0],c[1]-b[1]))*2;for(let i=0;i<=n;i++){const t=i/n,u=1-t,x=u*u*a[0]+2*u*t*b[0]+t*t*c[0],y=u*u*a[1]+2*u*t*b[1]+t*t*c[1],w=w0+(w1-w0)*t;
  for(let k=-w/2;k<=w/2;k+=.5)this.px(x+k,y,mat,lev-(k/(w||1))*.25)}return this}
 line(x0,y0,x1,y1,mat,lev){const n=Math.max(Math.abs(x1-x0),Math.abs(y1-y0),1);for(let i=0;i<=n;i++)this.px(x0+(x1-x0)*i/n,y0+(y1-y0)*i/n,mat,lev);return this}
 rows(x,y,s,key){s.forEach((r,j)=>[...r].forEach((c,i)=>{const k=key[c];if(k)this.px(x+i,y+j,k[0],k[1])}));return this}
 outline(){const{w,h,m}=this,o=[];for(let y=0;y<h;y++)for(let x=0;x<w;x++){const i=y*w+x;if(!m[i]&&((x&&m[i-1])||(x<w-1&&m[i+1])||(y&&m[i-w])||(y<h-1&&m[i+w])))o.push(i)}for(const i of o){m[i]=IDX.dark;this.l[i]=0;this.r[i]=0}return this}
 /* levels to colors, through a 4 by 4 dither */
 paint(ctx,x=0,y=0,light=null,dith=.35){const{w,h,m,l,r}=this,im=new ImageData(w,h),d=im.data;for(let i=0;i<w*h;i++){if(!m[i])continue;const X=i%w,Y=(i/w)|0;let v=l[i];if(light)v=light(X,Y,v,m[i]);let q=Math.round(v*7+BAY[(Y&3)*4+(X&3)]*dith*2);q=q<0?0:q>7?7:q;const c=TAB[m[i]][q],k=i*4;d[k]=c[0];d[k+1]=c[1];d[k+2]=c[2];d[k+3]=255;
   if(r[i]&&!light){d[k]=(c[0]*5+112*3)>>3;d[k+1]=(c[1]*5+150*3)>>3;d[k+2]=(c[2]*5+225*3)>>3}}
  const t=document.createElement("canvas");t.width=w;t.height=h;t.getContext("2d").putImageData(im,0,0);ctx.drawImage(t,x,y);return this}
}
const mir=(p,c)=>p.map(([x,y])=>[2*c-x,y]);
const hand=(a,x,y,mat,dir=1,o={})=>{const z=mat==="green"?1.25:1;a.ell(x,y,8*z,7*z,mat,{lev:.56,amt:.55,...o});for(let k=0;k<3;k++)a.line(x-4+k*4*z,y,x-5+k*4*z,y+5*z,mat,.2);a.ell(x-6*z*dir,y-3*z,3.4*z,4.5*z,mat,{lev:.62,drop:.8,rot:.5*dir})};
const gavel=(a,x,y,t)=>{const c=Math.cos(t),s=Math.sin(t),P=(u,v)=>[x+u*c-v*s,y+u*s+v*c];
 a.limb(...P(0,4),2,...P(0,28),2.4,"wood",{lev:.55});
 const B=(u0,u1,v,mat,lev)=>a.poly([P(u0,-v),P(u1,-v),P(u1,v),P(u0,v)],mat,{hard:1,lev,amt:.6,bev:6});
 B(-12,12,6.5,"wood",.6);B(-13,-8.5,8,"gold",.62);B(8.5,13,8,"gold",.62);B(-2,2,7,"leather",.5)};
const ORC={w:142,h:134,cut:118},DW={w:128,h:128};
function drawOrc(o={}){
 const{pose="idle",frame=0,blink=false,shout=false}=o,a=new Art(ORC.w,ORC.h),C=74,b=frame?1:0,sleep=pose==="sleep",hy=sleep?31+b:b,hx=sleep?4:0;
 a.clip=ORC.cut;const G="green";
 /* hair tail behind the head */
 a.ox=hx;a.oy=hy;a.poly([[70,16],[66,5],[74,1],[86,3],[96,12],[101,26],[97,30],[91,20],[82,14],[78,18]],"hair",{lev:.45,amt:.7,bev:5});
 a.lock([80,6],[92,10],[97,24],2,1,"hair",.7);a.lock([76,4],[86,5],[93,14],1,1,"hair",.85);a.ox=a.oy=0;
 const sy=sleep?20:b;
 /* back, neck and chest */
 a.oy=sy;a.poly([[44,70],[52,54],[74,48],[96,54],[104,70],[100,92],[48,92]],G,{lev:.4,amt:.5,bev:12});
 a.poly([[30,72],[46,66],[60,74],[74,78],[88,74],[102,66],[118,72],[116,100],[108,140],[40,140],[32,100]],"cloth",{lev:.42,amt:.55,bev:14});
 a.poly([[60,72],[74,76],[88,72],[84,92],[74,112],[64,92]],G,{lev:.5,amt:.6,bev:9,drop:1});
 a.line(74,80,74,106,G,.24);a.line(66,88,72,91,G,.28);a.line(76,91,82,88,G,.28);
 for(const s of[0,1]){const q=[[57,68],[62,72],[67,94],[74,114],[70,118],[62,100],[54,82]];a.poly(s?mir(q,C):q,"leather",{lev:.62,amt:.6,bev:3})}
 for(const y of[104,111])a.ell(74,y+4,2.6,2.6,"gold",{lev:.65});
 /* necklace of teeth */
 for(let k=-3;k<=3;k++){const x=C+k*5,y=80-Math.abs(k)*2.4;a.px(x,y-1,"leather",.2).px(x+1,y-1,"leather",.2);a.poly([[x-1.6,y],[x+2,y],[x+.4,y+6]],"bone",{hard:1,lev:.72,bev:2})}
 a.oy=0;
 const pauldron=s=>{const m=p=>s?mir(p,C):p;a.oy=sy;
  for(const p of[[[22,64],[12,52],[27,58]],[[33,58],[29,42],[41,55]]])a.poly(m(p),"bone",{hard:1,lev:.68,amt:.7,bev:4});
  a.poly(m([[13,80],[16,66],[28,56],[44,56],[55,66],[55,76],[36,76],[22,88]]),"iron",{lev:s?.42:.52,amt:.75,bev:11,deep:1});
  a.poly(m([[11,82],[20,86],[34,75],[55,74],[56,80],[37,82],[24,94],[13,91]]),"gold",{lev:s?.5:.6,amt:.65,bev:3.5});
  for(const[x,y]of m([[19,84],[32,77],[46,76]]))a.px(x,y,"iron",.95).px(x,y+1,"iron",.3);
  a.ell(...m([[34,66]])[0],4.5,4.5,"gold",{lev:.62});a.ell(...m([[34,66]])[0],2.4,2.4,"cloth",{lev:.75,drop:1});a.oy=0};
 const arm=(x0,y0,x1,y1,x2,y2,r=0)=>{a.limb(x0,y0,11,x1,y1,9.5,G,{lev:r?.42:.54,amt:.6});a.limb(x1,y1,10,x2,y2,7,G,{lev:r?.46:.58,amt:.6});
  const u=(k)=>[x1+(x2-x1)*k,y1+(y2-y1)*k],[p,q]=u(.55),[c,d]=u(.9);a.limb(p,q,9.6,c,d,8.6,"leather",{lev:r?.45:.55,amt:.65,bev:7});const[e,f]=u(.62);a.limb(e,f,1.2,c,d,1.2,"gold",{lev:.7,drop:1})};
 const head=()=>{a.ox=hx;a.oy=hy;
  for(const s of[0,1]){const q=[[95,38],[104,32],[117,29],[112,40],[104,49],[96,53]],e=s?mir(q,C):q;a.poly(e,G,{lev:s?.55:.46,amt:.6,bev:5});const r=[[100,43],[106,37],[113,32],[107,42],[101,48]];a.poly(s?mir(r,C):r,"ruddy",{lev:.2,amt:.3,bev:3,drop:1})}
  a.poly([[74,14],[87,16],[95,25],[97,38],[103,50],[103,63],[93,74],[74,78],[55,74],[45,63],[45,50],[51,38],[53,25],[61,16]],G,{lev:.55,amt:.62,bev:15,deep:1});
  /* shaved sides and hair on top */
  a.poly([[74,10],[84,13],[88,20],[80,24],[74,22],[68,24],[60,20],[64,13]],"hair",{lev:.45,amt:.7,bev:5,drop:.7});a.lock([69,21],[70,14],[75,11],1,1,"hair",.85);a.lock([64,19],[66,14],[70,12],1,1,"hair",.7);a.lock([79,21],[79,15],[75,11],1,1,"hair",.65);
  a.poly([[69,9],[79,9],[80,13],[68,13]],"gold",{hard:1,lev:.7,bev:3});
  /* cheeks and eye sockets */
  a.ell(54,54,6,7,G,{lev:.62,amt:.35,drop:1,edge:0,rim:0});a.ell(94,54,6,7,G,{lev:.5,amt:.35,drop:1,edge:0,rim:0});
  for(const s of[0,1]){const m=p=>s?mir(p,C):p;a.poly(m([[53,40],[60,38],[69,43],[69,49],[60,50],[54,46]]),G,{lev:.1,amt:.1,bev:3,drop:1});
   if(sleep||blink){a.lock(...m([[56,46],[61,49],[67,47]]),1,1,G,.02);a.lock(...m([[56,45],[61,47],[67,46]]),1,1,G,.45)}
   else{a.poly(m([[57,43],[62,43],[68,46],[67,48.6],[60,48.6]]),"glow",{hard:1,lev:.72,amt:.2,bev:2,drop:1});const[x,y]=m([[63,45]])[0];a.rect(x,y,2,3,"dark",.05);a.px(x-1,y,"glow",1)}
   /* the heavy brow */
   const lift=shout?-2:sleep?1:0;a.poly(m([[50,37+lift],[56,33+lift],[66,37+lift],[73,42],[72,46],[66,43.5+lift*.4],[57,40+lift],[51,42+lift]]),G,{lev:.66,amt:.7,bev:4});
   a.lock(...m([[53,36+lift],[61,35+lift],[69,41]]),3,1,"hair",.3)}
  a.line(73,37,72,42,G,.25);a.line(76,37,76,41,G,.25);
  /* wide flat nose */
  a.poly([[70,43],[78,43],[80,50],[84,55],[80,59],[74,60],[68,59],[64,55],[68,50]],G,{lev:.64,amt:.75,bev:5});a.rect(69,57,3,2,G,.02);a.rect(77,57,3,2,G,.02);a.px(73,50,G,.95).px(73,51,G,.95).px(72,52,G,.95);
  /* underbite: open for a shout, else a hard line */
  if(shout){a.poly([[53,62],[74,60],[95,62],[93,73],[83,80],[74,82],[65,80],[55,73]],"cloth",{lev:.12,amt:.2,bev:5});a.poly([[66,74],[74,72],[82,74],[78,79],[70,79]],"ruddy",{lev:.5,bev:3,drop:1});
   a.poly([[48,68],[60,76],[74,79],[88,76],[100,68],[99,81],[88,90],[74,92],[60,90],[49,81]],G,{lev:.6,amt:.7,bev:6});for(const x of[66,70,77,81])a.rect(x,62,2,3,"bone",.75)}
  else{a.poly([[49,64],[60,61.5],[74,63],[88,61.5],[99,64],[97,74],[87,81],[74,83],[61,81],[51,74]],G,{lev:.6,amt:.75,bev:7,drop:.5});a.lock([53,64],[74,62],[95,64],1,1,"dark",.04);a.line(69,73,79,73,G,.36)}
  const t=shout?8:0;for(const s of[0,1]){const m=p=>s?mir(p,C):p;a.poly(m([[53,69+t],[62,69+t],[61,61+t],[57,53+t*.8],[51,48+t*.7],[50,56+t],[51,63+t]]),"bone",{lev:s?.68:.78,amt:.7,bev:4});a.line(...m([[53,66+t]])[0],...m([[61,66+t]])[0],"gold",.7);a.line(...m([[53,67+t]])[0],...m([[61,67+t]])[0],"gold",.4)}
  /* beard tuft with a ring, and an earring */
  if(!shout){a.poly([[70,81],[78,81],[77,90],[74,96],[71,90]],"hair",{lev:.45,amt:.6,bev:3});a.rect(71,88,6,2,"gold",.75)}
  a.line(84,28,90,33,G,.82);a.line(85,28,91,33,G,.3);a.ox=a.oy=0};
 if(sleep){pauldron(0);pauldron(1);a.clip=ORC.h;a.limb(26,102,10,40,120,9,G,{lev:.5});head();
  a.limb(118,104,11,98,121,9,G,{lev:.46});a.limb(100,121,9,70,122,8,G,{lev:.55,amt:.6});a.limb(94,121,9,82,121.5,8.6,"leather",{lev:.55,amt:.6});a.limb(36,122,9,60,124,7.5,G,{lev:.6,amt:.6});a.limb(38,122,9.4,48,123,8.8,"leather",{lev:.58,amt:.6});hand(a,66,124,G,1);hand(a,58,125,G,-1)}
 else{
  a.clip=ORC.h;
  if(pose==="up"){arm(34,78+b,16,72+b,20,44+b);pauldron(0);gavel(a,21,18+b,-.3+(b?.08:0));hand(a,20,38+b,G,-1)}
  else if(pose!=="down"){arm(28,84+b,20,106,34,118);pauldron(0);gavel(a,45,118,1.45);hand(a,33,120,G,-1)}
  else{arm(28,84,16,100,36,108);pauldron(0);gavel(a,58,117,1.75);hand(a,38,111,G,-1)}
  arm(120,84+b,127,107,108,119,1);pauldron(1);hand(a,103,121,G,1);head()}
 a.outline();return a}
function mug(a,x,y,t=0){const c=Math.cos(t),s=Math.sin(t),P=(u,v)=>[x+u*c-v*s,y+u*s+v*c],q=(u0,v0,u1,v1,m,o)=>a.poly([P(u0,v0),P(u1,v0),P(u1,v1),P(u0,v1)],m,{hard:1,...o});
 a.limb(...P(9,-5),2,...P(14,-3),2,"iron",{lev:.5});a.limb(...P(14,-3),2,...P(14,5),2,"iron",{lev:.5});a.limb(...P(14,5),2,...P(9,7),2,"iron",{lev:.45});
 q(-9,-10,9,11,"wood",{lev:.6,amt:.6,bev:9});q(-10,-7,10,-3.5,"iron",{lev:.6,bev:5,amt:.6});q(-10,5,10,8.5,"iron",{lev:.55,bev:5,amt:.6});for(const u of[-4,1,6])a.line(...P(u,-2),...P(u,4),"wood",.25);
 for(const[u,v,r]of[[-7,-12,3.4],[-1,-14,4.2],[5,-12,3.8],[9,-9,2.6]])a.ell(...P(u,v),r,r,"bone",{lev:.86,amt:.4,drop:.9})}
function pouch(a,x,y){a.poly([[x-4,y-9],[x+4,y-9],[x+5,y-4],[x+11,y+4],[x+10,y+12],[x,y+15],[x-10,y+12],[x-11,y+4],[x-5,y-4]],"leather",{lev:.6,amt:.7,bev:8});a.rect(x-5,y-6,11,2,"gold",.7);a.lock([x-3,y-2],[x-5,y+4],[x-5,y+9],1,1,"leather",.3);a.lock([x+3,y-2],[x+5,y+3],[x+5,y+8],1,1,"leather",.3);a.ell(x,y+5,3.5,3.5,"gold",{lev:.72})}
function drawDwarf(o={}){
 const{pose="idle",frame=0,blink=false}=o,a=new Art(DW.w,DW.h),C=60,b=frame?1:0,K="skin",R="red",drink=pose==="drink",count=pose==="count";
 /* boots and short legs */
 for(const s of[0,1]){const m=p=>s?mir(p,C):p;a.poly(m([[36,96],[58,96],[57,114],[38,114]]),"leather",{lev:.3,amt:.4,bev:8});a.poly(m([[38,106],[57,106],[58,120],[57,125],[28,125],[27,119],[35,114]]),"leather",{lev:.5,amt:.7,bev:8});a.poly(m([[36,103],[58,103],[59,109],[36,109]]),"bone",{lev:.55,amt:.6,bev:3});a.rect(s?63:28,124,30,2,"dark",.12)}
 a.oy=b;
 /* barrel of a body in a blue coat */
 a.poly([[30,58],[44,50],[60,48],[76,50],[90,58],[97,76],[95,96],[88,105],[60,108],[32,105],[25,96],[23,76]],"blue",{lev:.46,amt:.6,bev:18});
 a.poly([[56,60],[64,60],[66,106],[54,106]],"leather",{lev:.4,amt:.4,bev:5,drop:1});
 a.poly([[27,99],[60,103],[93,99],[92,107],[60,111],[28,107]],"gold",{lev:.45,amt:.6,bev:3});
 for(let x=30;x<92;x+=6)a.px(x,103+(1-Math.abs(x-60)/33)*3,"cloth",.7);
 a.poly([[24,87],[60,91],[96,87],[96,95],[60,99],[24,95]],"leather",{lev:.42,amt:.6,bev:4});a.poly([[50,86],[70,86],[71,101],[49,101]],"gold",{hard:1,lev:.66,amt:.7,bev:5});a.poly([[55,90],[65,90],[65,97],[55,97]],"iron",{hard:1,lev:.4,amt:.6,bev:3});
 const sleeve=(x0,y0,x1,y1,x2,y2,r)=>{a.limb(x0,y0,12,x1,y1,10,"blue",{lev:r?.42:.55,amt:.65});a.limb(x1,y1,10,x2,y2,7.5,"blue",{lev:r?.46:.58,amt:.65});const[p,q]=[x1+(x2-x1)*.78,y1+(y2-y1)*.78];a.limb(p,q,8.6,x2,y2,8.6,"bone",{lev:.6,amt:.6,bev:6})};
 const shoulder=s=>{const m=p=>s?mir(p,C):p;a.poly(m([[14,70],[17,58],[28,50],[42,51],[46,60],[34,66],[24,76]]),"iron",{lev:s?.45:.56,amt:.8,bev:9,deep:1});a.poly(m([[12,72],[22,74],[33,64],[47,59],[47,64],[35,70],[24,80],[14,78]]),"gold",{lev:s?.52:.62,amt:.6,bev:3});a.ell(...m([[27,60]])[0],2.5,2.5,"gold",{lev:.7})};
 if(!count){sleeve(26,68,15,86,24,97);pouch(a,22,108);hand(a,24,98,K,-1)}
 if(!drink){sleeve(94,68,107,84,99,84,1)}
 /* fur collar */
 for(let k=0;k<11;k++){const t=k/10,x=30+60*t,y=56-Math.sin(t*Math.PI)*-6;a.ell(x,y,5,5,"bone",{lev:.5+(1-t)*.14,amt:.5})}
 shoulder(0);shoulder(1);
 const hy=drink?-1:0;a.oy=b+hy;
 /* side hair, ears, face */
 for(const s of[0,1]){const m=p=>s?mir(p,C):p;a.poly(m([[36,24],[42,22],[44,40],[42,56],[34,60],[31,48],[33,34]]),R,{lev:.38,amt:.6,bev:5});a.ell(...m([[37,36]])[0],4,6,K,{lev:.55})}
 a.poly([[42,20],[60,16],[78,20],[81,34],[78,48],[60,54],[42,48],[39,34]],K,{lev:.58,amt:.55,bev:13});
 a.ell(48,42,6,5,"ruddy",{lev:.62,amt:.3,edge:0,drop:1,rim:0});a.ell(72,42,6,5,"ruddy",{lev:.55,amt:.3,edge:0,drop:1,rim:0});
 /* the beard: one mass, then many locks */
 a.poly([[38,40],[44,48],[60,50],[76,48],[82,40],[88,54],[85,70],[76,82],[68,92],[60,96],[52,92],[44,82],[35,70],[32,54]],R,{lev:.44,amt:.62,bev:15,deep:1});
 const L=[[40,46,37,60,43,76],[44,50,41,66,48,84],[49,53,47,70,53,90],[54,55,53,74,57,93],[60,55,60,75,60,94],[66,55,67,74,63,93],[71,53,73,70,67,90],[76,50,79,66,72,84],[80,46,83,60,77,76]];
 L.forEach((q,k)=>{a.lock([q[0]+2,q[1]],[q[2]+2,q[3]],[q[4]+1,q[5]-3],2,1,R,.2);a.lock([q[0],q[1]],[q[2],q[3]],[q[4],q[5]],2,1,R,.78-k*.035);a.lock([q[0]-1,q[1]+7],[q[2]-1,q[3]+2],[q[4]-1,q[5]-12],1,1,R,.95-k*.05)});
 /* two braids with gold rings */
 for(const s of[0,1]){const m=(x)=>s?2*C-x:x;for(let k=0;k<5;k++)a.ell(m(47-(k%2)),74+k*5,4.4-k*.35,3.6,R,{lev:(s?.52:.62)-(k%2)*.1,amt:.7,rot:(k%2?.6:-.6)});a.rect(m(47)-4,83,8,3,"gold",.75);a.rect(m(47)-4,85,8,1,"gold",.4);a.poly([[m(47)-3,97],[m(47)+3,97],[m(47),105]],R,{lev:.6,bev:3,hard:1})}
 /* eyes under bushy brows */
 for(const s of[0,1]){const m=p=>s?mir(p,C):p;a.poly(m([[46,32],[55,32],[55,37],[47,37]]),K,{lev:.3,amt:.2,bev:3,drop:1,edge:0});const[x,y]=m([[51,34]])[0];
  if(blink||pose==="sleep"||drink){a.lock(...m([[47,35],[51,37],[55,35]]),1,1,"skin",.08)}else{a.rect(s?x-3:x-2,y-1,6,3,"bone",.95);a.rect(s?x-1:x,y-1,2,3,"blue",.45);a.px(s?x-1:x,y-1,"dark",0).px(s?x:x+1,y,"dark",0)}
  a.poly(m([[43,30],[49,26],[57,29],[58,33],[50,31.5],[44,34]]),R,{lev:.6,amt:.8,bev:3});a.lock(...m([[45,31],[49,28],[56,31]]),1,1,R,.9)}
 /* iron cap with a gold band */
 a.poly([[37,25],[39,14],[47,8],[60,6],[73,8],[81,14],[83,25],[60,20]],"iron",{lev:.52,amt:.85,bev:13,deep:1});a.poly([[58,5],[62,5],[63,20],[57,20]],"gold",{hard:1,lev:.65,amt:.6,bev:3,drop:.8});
 a.poly([[36,22],[60,17],[84,22],[84,28],[60,23.5],[36,28]],"gold",{lev:.62,amt:.65,bev:3});a.ell(60,20,3.4,3.4,"blue",{lev:.75,amt:.8});for(const x of[42,50,70,78])a.px(x,24-(x>44&&x<76?1:0),"gold",.95);
 /* moustache, then the nose on top */
 for(const s of[0,1]){const m=p=>s?mir(p,C):p;a.poly(m([[60,45],[52,44],[42,48],[33,55],[27,54],[30,60],[38,61],[49,56],[60,51]]),R,{lev:s?.56:.66,amt:.75,bev:5,deep:1});a.lock(...m([[56,47],[46,48],[35,57]]),1,1,R,.95);a.lock(...m([[56,51],[46,53],[37,59]]),1,1,R,.3)}
 a.ell(60,40,7.6,6.6,"ruddy",{lev:.66,amt:.75,bev:7});a.ell(54.5,42,3.2,3,"ruddy",{lev:.6,amt:.5,drop:1});a.ell(65.5,42,3.2,3,"ruddy",{lev:.52,amt:.5,drop:1});a.rect(56,36,2,2,"ruddy",.98);a.px(55,45,"ruddy",.1).px(56,45,"ruddy",.1).px(64,45,"ruddy",.1).px(65,45,"ruddy",.1);a.rect(59,32,3,3,K,.6);
 a.oy=b;
 if(drink){sleeve(94,68,108,72,92,62,1);mug(a,75,53,-.75+(b?-.12:0));hand(a,86,60,K,1)}
 else{mug(a,107,72);hand(a,98,76,K,1,{lev:.6})}
 if(count){sleeve(26,68,16,86,34,86);a.ell(41,85,9,4.5,K,{lev:.6});for(let k=0;k<4;k++){a.ell(41,81-k*3,6.5,2.8,"gold",{lev:.62,amt:.7,drop:.7});}a.ell(41,b?60:52,4.5,b?4.5:2,"gold",{lev:.72,amt:.7});a.ell(34,86,3,4,K,{lev:.62})}
 a.oy=0;a.outline();return a}
/* coins: front, turning, edge, turning */
const COIN=["...3445...","..467764..",".46755574.","4675775564","4757554564","4757554563","4655745543",".45555543.","..345543..","...2222..."];
function drawCoin(kind="gold",frame=0){const a=new Art(10,10),w=[10,6,2,6][frame%4];for(let y=0;y<10;y++)for(let x=0;x<w;x++){const c=COIN[y][Math.min(9,Math.floor((x+.5)*10/w))];if(c!==".")a.px(x+(10-w)/2,y,kind,+c/7)}return a}
const show=(cv,s,a)=>{cv.width=a.w*s;cv.height=a.h*s;cv.style.imageRendering="pixelated";const t=document.createElement("canvas");t.width=a.w;t.height=a.h;a.paint(t.getContext("2d"));const c=cv.getContext("2d");c.imageSmoothingEnabled=false;c.drawImage(t,0,0,cv.width,cv.height);return cv};
return{Art,RAMPS,IDX,TAB,BAY,rgb,mir,ORC,DW,drawOrc,drawDwarf,drawCoin,mug,pouch,gavel,
 orc:(cv,s=3,o)=>show(cv,s,drawOrc(o)),dwarf:(cv,s=3,o)=>show(cv,s,drawDwarf(o)),coin:(cv,s=2,k,f)=>show(cv,s,drawCoin(k,f))}})();
if(typeof module!=="undefined")module.exports=AhsArt;

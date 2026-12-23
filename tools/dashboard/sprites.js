/* A small pixel canvas: solid parts in named materials, lit from the upper left and dithered down to eight tones.
   The coins, the signs and the pictures in goods.js are drawn with it. */
const AhsArt=(()=>{
const RAMPS={
 stone:["#0f0d1a","#191628","#262139","#38304a","#50445a","#6f5d66","#957c6d","#c2a27a"],
 wood:["#140b12","#231318","#381e1e","#532f23","#74452a","#996234","#c08744","#e5b664"],
 dark:["#0b0812","#120d18","#1c1420","#2a1d28","#3c2a30","#543c38","#725443","#957252"],
 green:["#0c1a1a","#143026","#1f4a2e","#326836","#4b873c","#6fa845","#9bc855","#cfe67c"],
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
 silver:["#1a1d2c","#30364a","#4d5870","#75839a","#a2b0be","#ccd6da","#eaf0ec","#ffffff"],
 copper:["#230d10","#481a16","#74301c","#a24c26","#cc7038","#ea9a5a","#fcc890","#fff0d0"],
};
const NAMES=Object.keys(RAMPS),IDX=Object.fromEntries(NAMES.map((n,i)=>[n,i+1]));
const rgb=h=>[parseInt(h.slice(1,3),16),parseInt(h.slice(3,5),16),parseInt(h.slice(5,7),16)];
const TAB=[null,...NAMES.map(n=>RAMPS[n].map(rgb))];
const BAY=[0,8,2,10,12,4,14,6,3,11,1,9,15,7,13,5].map(v=>(v+.5)/16-.5);
const spline=(p,seg=8)=>{const o=[],n=p.length;for(let i=0;i<n;i++){const a=p[(i+n-1)%n],b=p[i],c=p[(i+1)%n],d=p[(i+2)%n];
 for(let s=0;s<seg;s++){const t=s/seg,t2=t*t,t3=t2*t,f=k=>.5*(2*b[k]+(c[k]-a[k])*t+(2*a[k]-5*b[k]+4*c[k]-d[k])*t2+(3*b[k]-a[k]-3*c[k]+d[k])*t3);o.push([f(0),f(1)])}}return o};
class Art{
 constructor(w,h){this.w=w;this.h=h;this.m=new Uint8Array(w*h);this.l=new Float32Array(w*h);this.r=new Uint8Array(w*h);}
 px(x,y,mat,lev=.5){x=Math.round(x);y=Math.round(y);if(x<0||y<0||x>=this.w||y>=this.h)return this;const i=y*this.w+x;if(mat){this.m[i]=IDX[mat];this.l[i]=lev}else this.m[i]=0;this.r[i]=0;return this}
 shade(x,y,k){x=Math.round(x);y=Math.round(y);if(x>=0&&y>=0&&x<this.w&&y<this.h)this.l[y*this.w+x]*=k;return this}
 rect(x,y,w,h,mat,lev=.5){for(let j=0;j<h;j++)for(let i=0;i<w;i++)this.px(x+i,y+j,mat,lev);return this}
 /* one solid part: a mask, puffed up into a soft volume, lit from the upper left */
 part(inside,x0,y0,x1,y1,mat,o={}){
  const {lev=.5,amt=.5,bev=8,edge=.55,drop=.62,rim=1,lx=-.5,ly=-.66}=o;x0=Math.floor(x0)-1;y0=Math.floor(y0)-1;x1=Math.ceil(x1)+1;y1=Math.ceil(y1)+1;
  const w=x1-x0+1,h=y1-y0+1,D=new Float32Array(w*h);for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++)if(inside(x0+i,y0+j))D[j*w+i]=99;
  for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++){const k=j*w+i;if(D[k])D[k]=Math.min(D[k],D[k-1]+1,D[k-w]+1,D[k-w-1]+1.4,D[k-w+1]+1.4)}
  for(let j=h-2;j>0;j--)for(let i=w-2;i>0;i--){const k=j*w+i;if(D[k])D[k]=Math.min(D[k],D[k+1]+1,D[k+w]+1,D[k+w+1]+1.4,D[k+w-1]+1.4)}
  let H=D.map(d=>{const q=1-Math.min(d,bev)/bev;return Math.sqrt(1-q*q)*bev});
  for(let n=0;n<2;n++){const B=H.slice();for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++){const k=j*w+i;if(D[k])B[k]=(H[k]*2+H[k-1]+H[k+1]+H[k-w]+H[k+w])/6}H=B}
  if(drop<1)for(let j=0;j<h;j++)for(let i=0;i<w;i++)if(D[j*w+i])this.shade(x0+i+1,y0+j+2,drop);
  for(let j=1;j<h-1;j++)for(let i=1;i<w-1;i++){const k=j*w+i;if(!D[k])continue;const X=x0+i,Y=y0+j;if(X<0||Y<0||X>=this.w||Y>=this.h)continue;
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
 paint(ctx){const{w,h,m,l,r}=this,im=new ImageData(w,h),d=im.data;for(let i=0;i<w*h;i++){if(!m[i])continue;const X=i%w,Y=(i/w)|0;let q=Math.round(l[i]*7+BAY[(Y&3)*4+(X&3)]*.7);q=q<0?0:q>7?7:q;const c=TAB[m[i]][q],k=i*4;d[k]=c[0];d[k+1]=c[1];d[k+2]=c[2];d[k+3]=255;
   if(r[i]){d[k]=(c[0]*5+112*3)>>3;d[k+1]=(c[1]*5+150*3)>>3;d[k+2]=(c[2]*5+225*3)>>3}}
  ctx.putImageData(im,0,0);return this}
}
return{Art}})();

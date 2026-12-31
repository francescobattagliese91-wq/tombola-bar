// Regole del quiz: qualificazione, spareggio e finale. File generato: le stesse regole di quiz.py.
import { BANK } from "./domande.js";
const now=()=>Date.now()/1000,rnd=n=>Math.floor(Math.random()*n),clamp=(v,a,b)=>{v=parseInt(v,10);return isNaN(v)?a:Math.max(a,Math.min(b,v))};
const own=(o,k)=>typeof k==='string'&&Object.prototype.hasOwnProperty.call(o,k)?o[k]:null,ko=t=>{throw new Regola(t)};
export class Regola extends Error {}
const nuovoId=()=>[...crypto.getRandomValues(new Uint8Array(12))].map(x=>x.toString(16).padStart(2,'0')).join('');
export const vuota=()=>({v:2,phase:'lobby',step:0,m:0,idx:-1,line:[],teams:{},ans:{},res:{},left:0,end:0,at:0,pause:false,used:[],mine:[],cfg:{formato:'completa',solo:false,np:2,n:45,ns:5,nf:10,q:10,secs:0,every:3,phone:true,eq:true,auto:true,voice:true,wait:0,ssid:'',wifi:'',off:[],types:{memoria:true,groviglio:true,colpo:true,mirror:true,fortuna:true},source:'tutte'}});

// Durata indicativa in automatico, per il pulsante della regia.
export const FORMATI={completa:{np:2,n:45,ns:5,nf:10,every:3,solo:false},flash:{np:0,n:35,ns:0,nf:0,every:5,solo:true}};

export function partita(S,online){
S.cfg={...vuota().cfg,...S.cfg};           // serate salvate prima dei turni flash
// una domanda lasciata a meta' da un riavvio riparte dalla lettura
if(['flash','open','closed'].includes(S.phase))Object.assign(S,{phase:'read',ans:{},end:0});
S.at=S.cfg.auto&&!S.pause&&!['lobby','end'].includes(S.phase)?now()+12:0;
const TYPES={normale:['Domanda','Cinque risposte, una sola giusta.'],colpo:['Colpo d’occhio','Un’immagine appare per pochi secondi. Contate in fretta!'],memoria:['Memoria fotografica','Guardate le figure e i colori: poi spariscono.'],mirror:['Allo specchio','Leggete la parola capovolta allo specchio.'],groviglio:['Il groviglio','Seguite i fili: uno solo arriva alla stella.'],fortuna:['La fortuna','Qui non serve sapere: si tira a indovinare.']};
const PAZZE=['memoria','groviglio','colpo','mirror','fortuna'],MAX=[0,1000,900,800],PAZZA=1200,SEC=[0,8,10,12];
const PARTI=[['Domande di prova','Servono a provare le pulsantiere: i punti non contano.'],['Qualificazione','Risposta giusta: più siete veloci, più punti prendete. Sbagliata: ne perdete. Se non rispondete, zero.'],['Spareggio','Sfida lampo per chi è rimasto fuori. Si riparte da zero: le prime due vanno in finale.'],['Finale','Si riparte da zero. Chi vince qui vince la serata.']];
const team=name=>({name,pts:0,att:S.phase==='lobby'||S.m<2,fin:false,spar:false});
const text=(v,n)=>String(v??'').replace(/[\x00-\x1f\x7f]+/g,' ').trim().slice(0,n),number=v=>{const s=String(v??'').replace(/[\s.'’]/g,'');return/^-?\d{1,12}$/.test(s)?+s:null};
function parse(l){const sep=l.includes('|')?'|':l.includes('\t')?'\t':';',f=l.split(sep).map(x=>text(x,220));while(f.length&&!f[f.length-1])f.pop();if(f.length<3||!f[1])throw Error('servono almeno categoria, domanda e risposta');const q={cat:f[0].slice(0,30)||'Mie domande',q:f[1]},v=f[2].toLowerCase();
 if(f[2][0]==='#'){const n=number(f[2].slice(1));if(n===null)throw Error('dopo # ci vuole un numero intero');q.n=n;q.u=(f[3]||'').slice(0,20)}
 else if(/^(vero|falso)$/.test(v)&&(f.length===3||(f.length===4&&/^(vero|falso)$/i.test(f[3]))))q.a=v==='vero'?['Vero','Falso']:['Falso','Vero'],q.vf=1;
 else{const a=f.slice(2,7).filter(Boolean).map(x=>x.slice(0,90));if(a.length<2)throw Error('serve almeno una risposta sbagliata');if(new Set(a.map(x=>x.toLowerCase())).size<a.length)throw Error('ci sono due risposte uguali');q.a=a}q.d=2;q.id=(q.cat+'|'+q.q).toLowerCase();return q}
const PRONTE=BANK.map(([cat,q,a,d,u])=>({cat,q,d,...(Array.isArray(a)?{a}:{n:a,u}),id:(cat+'|'+q).toLowerCase()})),every=()=>[...PRONTE,...S.mine],bank=()=>S.cfg.source==='mie'?S.mine:S.cfg.source==='pronte'?PRONTE:every();
const mix=a=>{a=[...a];for(let i=a.length-1;i>0;i--){const j=rnd(i+1);[a[i],a[j]]=[a[j],a[i]]}return a};
const punto=n=>String(n).replace(/\B(?=(\d{3})+$)/g,'.');
// numeri: quattro valori sbagliati vicini a quello giusto, in ordine crescente
function numeri(q){const anno=!q.u,st=anno?q.n>1000?2+rnd(5):Math.max(1,Math.round(q.n*.08)):Math.max(1,Math.round(q.n*.07)),k=rnd(5),v=[0,1,2,3,4].map(i=>q.n+(i-k)*st);return{a:v.map(n=>anno?String(n):punto(n)+' '+q.u),r:k}}
function entry(q){const e={t:'normale',id:q.id,cat:q.cat,q:q.q,d:q.d};if('n'in q)return{...e,...numeri(q)};const o=q.vf?['Vero','Falso']:mix(q.a);return{...e,a:o,r:o.indexOf(q.a[0])}}
// ---- domande pazze: disegnate al momento, sempre diverse ----
const COL=[['rosso','#d8232f'],['giallo','#ffc82e'],['verde','#0e8a50'],['blu','#1f5fe0'],['nero','#0c1230']];
const FIG={stella:'M0-46 13-14 47-14 20 7 30 40 0 20-30 40-20 7-47-14-13-14Z',cuore:'M0 40C-60 0-40-44-14-40-4-38 0-28 0-24 0-28 4-38 14-40 40-44 60 0 0 40Z',quadrato:'M-36-36H36V36H-36Z',triangolo:'M0-42 44 36H-44Z',cerchio:'M-40 0A40 40 0 1 0 40 0 40 40 0 1 0-40 0Z',rombo:'M0-46 36 0 0 46-36 0Z'};
const fig=(f,c,x,y,k=1,r=0)=>'<path d="'+FIG[f]+'" fill="'+c+'" transform="translate('+x+' '+y+') rotate('+r+') scale('+k+')"/>',svg=s=>'<svg viewBox="0 0 900 540" role="img" aria-label="Immagine della domanda">'+s+'</svg>';
const PAROLE=[['CASTELLO','CARTELLO','CANCELLO','CAPPELLO','CASTORO'],['MARTELLO','MANTELLO','MASTELLO','MONTELLO','MARCELLO'],['COLLINA','CORTINA','CANTINA','CARTINA','CASCINA'],['FORMICA','FORNAIO','FORTUNA','FORMULA','FORNACE'],['PALLONE','PADRONE','PATRONO','PARLARE','PAVONE'],['SPERANZA','SPAVENTO','SPLENDORE','SPIAGGIA','SPAZZOLA']];
function pazza(t){const e={t,id:'pazza-'+t+Math.random(),cat:'Domanda pazza',d:0};
 if(t==='colpo'){const n=7+rnd(7),cel=mix(Array.from({length:40},(_,i)=>i)),k=rnd(5),J=()=>rnd(26)-13;let s='';cel.slice(0,n).forEach(c=>s+=fig('stella','#ffc82e',62+c%8*111+J(),62+(c>>3)*104+J(),.8,rnd(70)));cel.slice(n,34).forEach((c,i)=>s+=i%3?fig(i%3>1?'cerchio':'triangolo',i%2?'#1f5fe0':'#d8232f',62+c%8*111+J(),62+(c>>3)*104+J(),.8,rnd(90)):fig('stella','#0e8a50',62+c%8*111+J(),62+(c>>3)*104+J(),.8,rnd(70)));return{...e,q:'Quante stelle gialle c’erano?',flash:4,img:svg(s),a:[0,1,2,3,4].map(i=>String(n+i-k)),r:k}}
 if(t==='memoria'){const f=mix(Object.keys(FIG)),c=f.map(()=>rnd(5)),k=rnd(6),art={stella:['la','a'],cuore:['il','o'],quadrato:['il','o'],triangolo:['il','o'],cerchio:['il','o'],rombo:['il','o']}[f[k]];return{...e,q:'Di che colore era '+art[0]+' '+f[k]+'?',flash:6,img:svg(f.map((x,i)=>fig(x,COL[c[i]][1],170+i%3*280,145+(i/3|0)*250,2)).join('')),a:COL.map(x=>art[1]==='a'&&x[0]!=='verde'&&x[0]!=='blu'?x[0].slice(0,-1)+'a':x[0]).map(x=>x[0].toUpperCase()+x.slice(1)),r:c[k]}}
 if(t==='mirror'){const w=PAROLE[rnd(PAROLE.length)],g=w[rnd(5)],a=mix(w);return{...e,q:'Che parola è?',img:svg('<text x="450" y="300" text-anchor="middle" font-family="Futura,Avenir Next,sans-serif" font-weight="700" font-size="128" fill="#0c1230" transform="rotate(180 450 270) translate(900 0) scale(-1 1)" textLength="800" lengthAdjust="spacingAndGlyphs">'+g+'</text>'),a,r:a.indexOf(g)}}
 if(t==='groviglio'){const X=[90,260,430,600,790],Y=[60,165,270,375,480],col=[[0,1,2,3,4]];for(let i=1;i<5;i++)col.push(mix([0,1,2,3,4]));const fine=rnd(5),r=col[4].indexOf(fine);let s='';for(let c=0;c<4;c++)for(const l of mix([0,1,2,3,4])){const a=X[c],b=X[c+1],y=Y[col[c][l]],z=Y[col[c+1][l]],m=(a+b)/2,d='M'+a+' '+y+'C'+m+' '+y+' '+m+' '+z+' '+b+' '+z;s+='<path d="'+d+'" fill="none" stroke="#fff" stroke-width="24"/><path d="'+d+'" fill="none" stroke="#1238a8" stroke-width="10" stroke-linecap="round"/>'}
  Y.forEach((y,i)=>{s+='<circle cx="60" cy="'+y+'" r="34" fill="#0c1230"/><text x="60" y="'+(y+14)+'" text-anchor="middle" font-family="Futura,sans-serif" font-weight="700" font-size="40" fill="#fff">'+'ABCDE'[i]+'</text>';s+=i===fine?fig('stella','#ffc82e',835,y,1.05)+'<path d="'+FIG.stella+'" fill="none" stroke="#0c1230" stroke-width="4" transform="translate(835 '+y+') scale(1.05)"/>':'<circle cx="825" cy="'+y+'" r="16" fill="#8a93b8"/>'});return{...e,q:'Quale filo arriva alla stella?',img:svg(s),a:['Filo A','Filo B','Filo C','Filo D','Filo E'],r}}
 return{...e,q:'Sotto quale bicchiere è nascosta la pallina?',img:svg([0,1,2,3,4].map(i=>'<path d="M'+(35+i*170)+' 400L'+(60+i*170)+' 170H'+(130+i*170)+'L'+(155+i*170)+' 400Z" fill="#d8232f" stroke="#0c1230" stroke-width="6"/><text x="'+(95+i*170)+'" y="325" text-anchor="middle" font-family="Futura,sans-serif" font-weight="700" font-size="72" fill="#fff">'+(i+1)+'</text>').join('')),a:['Il primo','Il secondo','Il terzo','Il quarto','Il quinto'],r:rnd(5)}}
// ---- scaletta ----
function pick(skip,cats,d){let p=bank().filter(q=>!skip.has(q.id)&&!S.cfg.off.includes(q.cat));const f=p.filter(q=>!S.used.includes(q.id));if(f.length)p=f;if(d){const x=p.filter(q=>q.d>=d);if(x.length)p=x}if(cats){const lo=Math.min(...p.map(q=>cats[q.cat]||0));p=p.filter(q=>(cats[q.cat]||0)===lo)}return p[rnd(p.length)]}
const inLine=()=>new Set(S.line.map(e=>e.id));
function build(){const skip=new Set,cats={},P=PAZZE.filter(t=>S.cfg.types[t]),line=[];let k=0;const metti=(m,n,ogni,d)=>{for(let i=1;i<=n;i++){let e;if(P.length&&ogni&&i%ogni===0)e=pazza(P[k++%P.length]);else{const q=pick(skip,cats,d);if(!q)return;skip.add(q.id);cats[q.cat]=(cats[q.cat]||0)+1;e=entry(q)}line.push({...e,m})}};
 metti(0,S.cfg.np,0);metti(1,S.cfg.n,5);metti(2,S.cfg.ns,0);metti(3,S.cfg.nf,4,2);S.line=line}
// ---- gioco ----
const cur=()=>S.line[S.idx],ids=()=>Object.keys(S.teams),att=()=>ids().filter(p=>S.teams[p].att),secs=e=>(e.d?SEC[e.d]:12)+S.cfg.secs,mas=e=>e.d?MAX[e.d]:PAZZA,left=()=>S.phase==='open'||S.phase==='flash'?Math.max(0,S.end-now()):S.left;
function go(p){S.phase=p;S.step++;plan()}
// Automatico: quanto resta ogni schermata, in secondi. null = aspetta un comando.
const parte=()=>S.m===1&&!S.line.some(e=>e.m>1)?[S.cfg.formato==='flash'?'Turno flash':'Partita','Si gioca tutti fino alla fine. Giusta: più siete veloci, più punti prendete. Sbagliata: ne perdete. Se non rispondete, zero.']:PARTI[S.m];
const minuti=c=>{const f=c.formato==='flash',t=c.np+c.n+c.ns+c.nf,g=(c.np>0)+1+(c.ns>0)+(c.nf>0);return Math.round((t*(18.3+(f?0:2)+(10+c.secs)*.9)+Math.floor(t/c.every)*8+g*14)/60)};
function pace(){const e=cur(),ph=S.phase,c=S.cfg;if(ph==='lobby')return c.wait&&ids().length>1?c.wait*60:null;if(ph==='end')return c.wait?120:null;
 if(ph==='read')return 2.5+(e.t==='normale'?e.q:TYPES[e.t].join('. ')).length/13;if(ph==='part')return 4+parte()[1].length/13;const f=c.formato==='flash';return{closed:2,reveal:f?4:5,punti:f?5:6,rank:8,finem:12}[ph]||null}
function plan(){const n=S.cfg.auto&&!S.pause?pace():null;S.at=n?now()+n:0}
function renew(){for(const t of Object.values(S.teams))Object.assign(t,{pts:0,att:true,fin:false,spar:false});pulisci();Object.assign(S,{line:[],idx:-1,m:0,pause:false});go('lobby')}
const pulisci=()=>Object.assign(S,{ans:{},res:{},left:0,end:0});
function ask(i){pulisci();S.idx=i;go('read')}
function parti(m){pulisci();const T=S.teams,A=ids();if(m>3)return go('end');
 if(m<2)A.forEach(p=>Object.assign(T[p],{att:true,fin:false,spar:false}));if(m===2)A.forEach(p=>T[p].att=T[p].spar);if(m===3)A.forEach(p=>T[p].att=T[p].fin);
 if(!S.line.some(e=>e.m===m)||(m===2&&!att().length))return m===3?go('end'):m===2?(A.forEach(p=>T[p].att=T[p].fin||T[p].att),parti(3)):parti(m+1);
 A.forEach(p=>T[p].pts=0);S.m=m;S.idx=S.line.findIndex(e=>e.m===m)-1;go('part')}
function finePartita(){pulisci();if(S.m===0)return parti(1);if(S.m===3||(S.m===1&&!S.line.some(e=>e.m>1)))return go('end');const tb=table().filter(x=>x[2].att);if(S.m===1){const q=Math.max(1,Math.min(S.cfg.q,Math.ceil(tb.length/2)));tb.forEach(([,p,t],i)=>{t.fin=i<q;t.spar=i>=q})}else tb.forEach(([,,t],i)=>{t.fin=i<2;t.spar=false});go('finem')}
const ultima=()=>!S.line[S.idx+1]||S.line[S.idx+1].m!==S.m,dentro=()=>{const a=S.line.filter(e=>e.m===S.m);return[S.idx-S.line.findIndex(e=>e.m===S.m),a.length]};
function apri(){const e=cur();S.left=secs(e);S.end=now()+S.left;go('open')}
function advance(){const e=cur();switch(S.phase){case'lobby':if(!S.line.length)build();if(S.line.length)parti(0);break;case'part':case'rank':S.phase==='rank'&&ultima()?finePartita():ask(S.idx+1);break;
 case'read':S.used=[...S.used.filter(x=>x!==e.id),e.id];if(e.flash){S.left=e.flash;S.end=now()+S.left;go('flash')}else apri();break;case'flash':apri();break;case'open':chiudi();break;case'closed':reveal();break;case'reveal':go('punti');break;
 case'punti':ultima()?finePartita():(dentro()[0]+1)%S.cfg.every===0?go('rank'):ask(S.idx+1);break;case'finem':parti(S.m+1)}}
const chiudi=()=>{S.left=0;go('closed')};
// Giusta: dal massimo al 30% secondo il tempo. Sbagliata: la meta', e chi sbaglia in fretta perde di piu'.
function reveal(){const e=cur(),M=mas(e),T=secs(e),tb=table().filter(x=>x[2].att),n=tb.length,x={};tb.forEach(([pos,p])=>x[p]=n>1?(pos-1)/(n-1):.5);const gara=tb.length&&tb[0][2].pts!==tb[n-1][2].pts;S.res={};
 for(const p in S.ans){if(!S.teams[p])continue;const a=S.ans[p],ok=a.v===e.r,f=1-.7*Math.min(1,a.t/T);let d=ok?M*f:-M*f/2;if(S.cfg.eq&&gara)d*=ok?1-.2*Math.max(0,1-2*x[p]):1-.2*Math.max(0,2*x[p]-1);d=Math.round(d);S.res[p]={d,ok,s:a.t};S.teams[p].pts+=d}
 let last=null,pos=0;Object.values(S.res).sort((a,b)=>b.d-a.d).forEach((r,i)=>{if(r.d!==last){pos=i+1;last=r.d}r.pos=pos});go('reveal')}
function vuoto(){if(!['read','flash','open','closed','reveal','punti'].includes(S.phase))return;for(const p in S.res)if(S.teams[p])S.teams[p].pts-=S.res[p].d;pulisci();go('rank')}

function allIn(){if(S.phase!=='open')return;const h=att().filter(online);if(h.length&&h.every(p=>S.ans[p]))chiudi()}
const rispondi=(p,v)=>{if(S.ans[p])return;S.ans[p]={v,t:Math.max(0,secs(cur())-left())};allIn()};
// Prossima scadenza (secondi) e che cosa fare quando arriva.
function scade(){return S.phase==='open'?S.end+.35:S.phase==='flash'?S.end:S.at||0}
function tick(){const t=scade();if(!t||now()<t)return false;if(S.phase==='open')chiudi();else if(S.phase==='flash')apri();else{S.at=0;S.phase==='end'?renew():advance()}return true}
function table(){let last=null,pos=0;return Object.entries(S.teams).sort((a,b)=>b[1].att-a[1].att||b[1].pts-a[1].pts||a[1].name.localeCompare(b[1].name)).map(([p,t],i)=>{if(!t.att)return[0,p,t];if(t.pts!==last){pos=i+1;last=t.pts}return[pos,p,t]})}
// ---- viste ----
function common(){const e=cur(),ph=S.phase,[i,tot]=ph==='lobby'?[-1,0]:dentro(),d={phase:ph,step:S.step,idx:i,tot,part:parte()[0],regola:parte()[1],solo:S.cfg.solo,pause:S.pause,wait:S.at?Math.max(0,S.at-now()):0};if(ph==='finem'){const n=ids().filter(p=>S.teams[p].fin).length;d.esito=S.m===1?(n===1?'La prima va in finale':'Le prime '+n+' in finale')+(S.line.some(e=>e.m===2)?', le altre allo spareggio':''):'Dallo spareggio passano in finale le prime due'}
 if(!e||!['read','flash','open','closed','reveal','punti'].includes(ph))return d;Object.assign(d,{t:e.t,name:TYPES[e.t][0],rule:TYPES[e.t][1],cat:e.cat,left:left(),secs:ph==='flash'?e.flash:secs(e),max:mas(e)});
 if(ph!=='flash'&&(ph!=='read'||e.t==='normale'))d.q=e.q;if(['open','closed','reveal','punti'].includes(ph))d.a=e.a;if(ph==='reveal'||ph==='punti')d.r=e.r;if(e.img&&(ph==='flash'||ph==='reveal'||(!e.flash&&(ph==='open'||ph==='closed'))))d.img=e.img;return d}
function vPlayer(pid){const p=S.teams[pid];if(!p)return{gone:true};const d=common(),solo=S.cfg.solo,ph=d.phase;if(!solo)delete d.img;if(!solo&&(ph==='read'||!S.cfg.phone)){delete d.q;if(!S.cfg.phone&&d.a)d.a=d.a.map(()=>'')}const tb=table().filter(x=>x[2].att),me=tb.find(x=>x[1]===pid),up=me&&tb.filter(x=>x[2].pts>p.pts).pop();
 d.me={name:p.name,pts:p.pts,pos:me?me[0]:0,of:tb.length,att:p.att,fin:p.fin,spar:p.spar,ans:S.ans[pid]?S.ans[pid].v:null,res:S.res[pid]||null,gap:up?up[2].pts-p.pts:0,ahead:up?up[2].name:''};
 // senza schermo grande le classifiche arrivano sui telefoni
 if(solo){if(ph==='punti')d.top=tb.filter(x=>S.res[x[1]]).map(x=>({r:S.res[x[1]],n:x[2].name,me:x[1]===pid})).sort((a,b)=>b.r.d-a.r.d).slice(0,5).map(x=>({pos:x.r.pos,name:x.n,v:x.r.d,s:x.r.s,me:x.me}));
  if(['rank','finem','end'].includes(ph))d.top=tb.slice(0,10).map(([pos,i,t])=>({pos,name:t.name,v:t.pts,me:i===pid}));if(ph==='lobby')d.quanti=ids().length}
 return d}
function vHost(){const d=common(),e=cur(),R=['reveal','punti'].includes(S.phase),c={};Object.assign(d,{cfg:S.cfg,types:Object.fromEntries(Object.entries(TYPES).map(([k,v])=>[k,v[0]]))});
 d.teams=table().map(([pos,id,t])=>({id,pos:pos||'–',name:t.name,pts:t.pts,att:t.att,fin:t.fin,on:!!online(id),in:!!S.ans[id],res:R&&S.res[id]||null,v:R&&S.ans[id]?S.ans[id].v:null}));
 if(e&&d.t)d.key=e.a[e.r];every().forEach(q=>{const x=c[q.cat]||(c[q.cat]={name:q.cat,n:0,new:0});x.n++;if(!S.used.includes(q.id))x.new++});d.cats=Object.values(c).sort((a,b)=>a.name.localeCompare(b.name));d.mine=S.mine.length;const g=S.cfg,pz=PAZZE.some(t=>g.types[t]);d.min=Object.fromEntries(Object.entries(FORMATI).map(([k,f])=>[k,minuti(k===g.formato?g:{...g,...f,formato:k})]));d.serve=g.np+g.n+g.ns+g.nf-(pz?Math.floor(g.n/5)+Math.floor(g.nf/4):0);d.disp=bank().filter(q=>!g.off.includes(q.cat)).length;return d}
// ---- comandi ----

function freeName(b){const u=new Set(Object.values(S.teams).map(t=>t.name.toLowerCase()));let n=b;for(let i=2;u.has(n.toLowerCase());i++)n=b+' '+i;return n}
function player(path,b){if(path==='/api/join'){const n=text(b.name,24)||ko('Scrivi il nome della squadra.');if(ids().length>=150)ko('Siamo al completo.');const pid=nuovoId();S.teams[pid]=team(freeName(n));if(S.phase==='lobby'&&!S.at)plan();return{pid}}
 const pid=String(b.pid);own(S.teams,pid)||ko('Squadra non trovata.');if(b.step!==S.step||path!=='/api/answer'||S.phase!=='open'||!S.teams[pid].att||now()>S.end+.35)ko('Troppo tardi.');
 if(!Number.isInteger(b.v)||b.v<0||b.v>=cur().a.length)ko('?');rispondi(pid,b.v);return{ok:true}}
function host(b){const o=b.op,t=own(S.teams,b.id),first=S.phase==='lobby'?0:S.idx+1,i=clamp(b.i,-1,9999),free=i>=first&&i<S.line.length,nada='Nessuna domanda disponibile: controlla categorie e tipi.';
 if(o==='line')return{line:S.line,idx:S.idx,phase:S.phase};if(o==='mine')return{mine:S.mine};
 if(o==='find'){const w=text(b.w,60).toLowerCase().split(/\s+/),k=inLine(),r=every().filter(q=>!k.has(q.id)&&w.every(x=>(q.cat+' '+q.q).toLowerCase().includes(x)));return{n:r.length,r:r.slice(0,40).map(q=>({id:q.id,cat:q.cat,q:q.q,old:S.used.includes(q.id)}))}}
 if(['next','void'].includes(o)&&b.step!==S.step)return{ok:true};
 if(o==='next'){advance();if(S.phase==='lobby')ko(nada)}else if(o==='void')vuoto();else if(o==='stop'){if(['part','read','punti','rank'].includes(S.phase))finePartita()}
 else if(o==='new'){if(b.teams)S.teams={};renew()}
 else if(o==='pause'){S.pause=!S.pause;plan()}
 else if(o==='formato'&&own(FORMATI,b.f)){if(S.phase!=='lobby')ko('Prima finisci la partita, o premi Nuova partita.');Object.assign(S.cfg,FORMATI[b.f],{formato:b.f});S.line=[];plan()}
 else if(o==='solo')S.cfg.solo=!!b.v;
 else if(o==='cfg'){const c=S.cfg,x=b.c,K=()=>JSON.stringify([c.np,c.n,c.ns,c.nf,c.off,c.types,c.source]),era=K();c.np=clamp(x.np,0,5);c.n=clamp(x.n,1,60);c.ns=clamp(x.ns,0,20);c.nf=clamp(x.nf,0,40);c.q=clamp(x.q,1,30);c.secs=clamp(x.secs,0,60);c.every=clamp(x.every,1,20);c.phone=!!x.phone;c.eq=!!x.eq;c.ssid=text(x.ssid,32);c.wifi=text(x.wifi,63);c.off=Array.isArray(x.off)?x.off.slice(0,200).map(y=>text(y,30)):[];c.types=Object.fromEntries(PAZZE.map(t=>[t,!!(x.types||{})[t]]));c.source=['tutte','mie','pronte'].includes(x.source)?x.source:'tutte';c.auto=!!x.auto;c.voice=!!x.voice;c.wait=clamp(x.wait,0,60);if(S.phase==='lobby'&&K()!==era)S.line=[];plan()}
 else if(o==='build'){if(S.phase!=='lobby')ko('La partita è già iniziata.');build();if(!S.line.length)ko(nada)}
 else if(o==='swap'&&free){const e=S.line[i];S.line[i]={...(e.t==='normale'?entry(pick(inLine())||ko('Non ci sono altre domande.')):pazza(e.t)),m:e.m}}
 else if(o==='type'&&free&&own(TYPES,b.t)){const e=S.line[i];S.line[i]={...(b.t==='normale'?entry(pick(inLine())||ko('Non ci sono altre domande.')):pazza(b.t)),m:e.m}}
 else if(o==='up'&&free&&i>first&&S.line[i-1].m===S.line[i].m)[S.line[i-1],S.line[i]]=[S.line[i],S.line[i-1]];else if(o==='cut'&&free)S.line.splice(i,1);
 else if(o==='put'){const q=every().find(q=>q.id===b.q)||ko('Non posso aggiungerla.');let k=S.line.map(e=>e.m).lastIndexOf(1);if(k+1<first)ko('La qualificazione è già finita.');S.line.splice(k<0?S.line.length:k+1,0,{...entry(q),m:1})}
 else if(o==='load'){const bad=[];let n=0;String(b.text||'').split(/\r?\n/).forEach((l,k)=>{if(!l.trim())return;try{const q=parse(l);if(S.mine.length<1500&&!S.mine.some(x=>x.id===q.id)){S.mine.push(q);n++}}catch(x){bad.push('Riga '+(k+1)+': '+x.message+'.')}});return{ok:n,bad:bad.slice(0,8),nbad:bad.length}}
 else if(o==='del')S.mine=S.mine.filter(q=>q.id!==b.q);else if(o==='forget')S.used=[];else if(o==='add')S.teams[nuovoId()]=team(freeName(text(b.name,24)||ko('Scrivi il nome.')));else if(o==='pts'&&t)t.pts+=clamp(b.d,-1000,1000);
 else if(o==='kick'&&t){delete S.teams[b.id];delete S.ans[b.id];delete S.res[b.id]}
 else ko('Comando non disponibile adesso.');return{ok:true}}
return{player,host,vPlayer,vHost,scade,tick,allIn};
}

// NEXUS · Vistas de escritorio. Los valores proceden del agente local.
const studio = (() => {
const shapes={
home:'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z',
pad:'M9 5h6c4 0 5.5 3.5 6.5 11 .6 4.3-2.3 5-4.5 2.2L15 16H9l-2 2.2C4.8 21 1.9 20 2.5 16 3.5 8.5 5 5 9 5z M6 11h4M8 9v4m7-2h.1m2-2h.1',
pc:'M3 4h18v13H3z M12 17v4 M7 21h10',
settings:'M10 2h4l.65 2.7 2.17.97 2.54-1.16 2.14 3.6-2 2V14l2 2.1-2.14 3.39-2.54-1.16-2.17.97L14 22h-4l-.65-2.7-2.17-.97-2.54 1.16-2.14-3.5 2-2.1v-3.78l-2-2 2.14-3.6 2.54 1.16 2.17-.97z M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0',
play:'M6 4.5a1 1 0 0 1 1.5-.9l13 7.6a1 1 0 0 1 0 1.6l-13 7.6A1 1 0 0 1 6 19.5z',
sliders:'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h5m4 0h9M11 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M17 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M12 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
cpu:'M5 5h14v14H5z M9 9h6v6H9z M8 2v3m4-3v3m4-3v3M8 19v3m4-3v3m4-3v3M2 8h3m-3 4h3m-3 4h3M19 8h3m-3 4h3m-3 4h3',
gpu:'M2 4v14m0-12h19v11H2m4 0v3h8v-3M11 11.5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M18.5 11.5a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
ram:'M2 6h20v11H2z M6 10v3m4-3v3m4-3v3m4-3v3M5 17v2m4-2v2m6-2v2m4-2v2',
vram:'M12 3 2 8l10 5 10-5z M2 12l10 5 10-5M2 16l10 5 10-5',
drive:'M3 14h18v6H3zM3 14l3-9h12l3 9M6 17h.2m3 0h.2',
temp:'M9 13.5V5a3 3 0 1 1 6 0v8.5a5 5 0 1 1-6 0zm3-5v9m5-12h3m-3 4h2',
chev:'M9 5l7 7-7 7',down:'M5 9l7 7 7-7',back:'M20 12H4m7-7-7 7 7 7',arrow:'M4 12h16m-7-7 7 7-7 7',more:'M4 12h.2m7.7 0h.2m7.7 0h.2',
chart:'M3 3v18h18M7 16l5-6 3 3 6-8',activity:'M2 12h5l3-8 4 16 3-8h5',
copy:'M9 9h12v12H9zM15 5V3H3v12h2',
game:'M2 3h20v15H2z M8 21h8M12 18v3M10 7l5 3.5-5 3.5z',
refresh:'M20 9a8 8 0 0 0-14-3L3 9m0-6v6h6m-5 6a8 8 0 0 0 14 3l3-3m0 6v-6h-6',
search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5',
clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2',
plus:'M12 4v16M4 12h16',x:'M5 5l14 14M19 5 5 19',check:'m4 12 5 5L20 6',
bolt:'M14 2 4 14h7l-1 8 10-13h-7z',eye:'M2 12Q12-3 22 12 12 27 2 12zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
info:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 11v5m0-9v.3',
fan:'M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0M12 9c-3-4-2-7 2-7s4 4 0 7m1 3c4-3 7-2 7 2s-4 4-7 0m-3 1c3 4 2 7-2 7s-4-4 0-7m-1-3c-4 3-7 2-7-2s4-4 7 0',
lock:'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3m-4 5v2',
speaker:'M3 9h4l5-4v14l-5-4H3z M15 9q4 3 0 6m3-9q6 6 0 12',
grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3zM14 14h7v7h-7z',
list:'M3 5h.2m4 0H21M3 12h.2m4 0H21M3 19h.2m4 0H21',
spark:'M11 4Q12 12 20 13 12 14 11 22 10 14 2 13 10 12 11 4ZM19 2v6M16 5h6',
restore:'M3 12a9 9 0 1 1 3 6.7M3 4v8h8',
target:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0'
};
function ic(name,size=19){
return `<svg aria-hidden="true" class="ico" width="${size}" height="${size}" viewBox="0 0 24 24" fill="${name==='play'?'currentColor':'none'}" stroke="currentColor" stroke-width="${name==='more'?3:1.75}" stroke-linecap="round" stroke-linejoin="round"><path d="${shapes[name]}"/></svg>`}
const storeIcon=`<svg aria-hidden="true" width="18" height="18" viewBox="0 0 32 32" fill="currentColor"><path d="M.4 18.9A16 16 0 1 0 0 15l8.6 3.6a4.7 4.7 0 0 1 3-.6l4.3-6.1a6.1 6.1 0 1 1 5.8 5.9L15 22a4.8 4.8 0 0 1-9 2.2ZM16.9 11.6a4.4 4.4 0 1 0 8.8 0 4.4 4.4 0 0 0-8.8 0"/><circle cx="21.3" cy="11.6" r="3.1"/><path d="M7 23.7a3.7 3.7 0 1 0 3-5l2.6 1.1a2.8 2.8 0 1 1-2.2 5.1z"/></svg>`;
const rep=(n,fn)=>Array.from({length:n},(_,i)=>fn(i)).join('');
function hardware(kind,prefix=''){
 let chip=kind==='cpu', base=prefix+(chip?'chip':'card'), grad=(nm,c,vert=false)=>`<linearGradient id="${base}${nm}" x1="0" y1="0" x2="${vert?0:1}" y2="1">${c.split(' ').map((x,i,a)=>`<stop offset="${i/(a.length-1)}" stop-color="#${x}"/>`).join('')}</linearGradient>`;
 const metal=`url(#${base}m)`,dark=`url(#${base}d)`,rim=`url(#${base}r)`,core=`url(#${base}c)`;
 let fan=(x)=>`<g transform="translate(${x},53)">
 <circle r="46" fill="#020610" stroke="${metal}" stroke-width="1.8"/>
 <circle r="42" fill="none" stroke="#294256"/>
 ${rep(13,i=>`<path d="M-4-12 Q-15-23-7-40 Q1-43 10-40 Q-3-30 5-12Z" stroke="#46718a" stroke-width=".55" fill="${dark}" transform="rotate(${360*i/13})"/>`)}
 <circle r="14" stroke="#6b93a8" fill="${rim}"/><circle r="12" fill="${dark}"/><path d="M-5-5v10L5-5V5" stroke="#72e3fe" fill="none" stroke-width="1.75"/></g>`;
 return `<svg class="part-art ${kind}" viewBox="0 0 332 202" fill="none" aria-hidden="true"><defs>
 ${grad('m','233747 94b7c8 40627c 203d57 7b98a9 2e4556')+grad('d','101f30 355066 081522 030911')+grad('r','395264 101f33 426c86 101a28')+grad('c','537692 c6d8e6 7e9cb8 436184 889ab5')}
 </defs>
 ${chip?`<g transform="matrix(.94 -.355 .98 .5 23 94)">
 <rect y="14" width="150" height="150" rx="9" fill="#101427" stroke="#40607c"/>
 ${rep(36,i=>`<path d="M${i*4+3} 151v10 M150 ${i*4+3}v10" stroke="#bd9154" stroke-width="2"/>`)}
 <rect y="6" width="150" height="150" rx="8" fill="#244a55" stroke="#7cdce9"/>
 <rect width="150" height="150" rx="8" fill="#152f41" stroke="#698aaf"/>
 ${rep(15,i=>[0,90,180,270].map(a=>`<rect x="${21+i*7.4}" y="3.5" height="4.6" width="4" transform="rotate(${a} 75 75)" fill="#98c5c7"/>`).join(''))}
 <rect x="11" y="5" width="128" height="133" rx="12" fill="${metal}" stroke="#a6c5df" stroke-width="2"/>
 <rect x="11" y="-5" width="128" height="130" rx="12" fill="${core}" stroke="#c9e2ff" stroke-width="2"/>
 <path d="M15 24v76L33 120h90M122 0H34L15 20" stroke="#a9c4d7" opacity=".7"/>
 <path d="M23 5h12L23 17z" fill="#152334"/>
 <g fill="#1b314a" font-family="Segoe UI,sans-serif" text-anchor="middle"><text x="75" y="43" font-size="12" font-weight="700">NEXUS</text><text x="75" y="68" font-size="22" letter-spacing="1.5" font-weight="700">CPU</text><text x="75" y="86" font-size="9" letter-spacing="1.2"></text></g>
 </g>`:`<g transform="matrix(1 -.215 .02 .96 15 75)">
 <path d="M0 0 29-21H294L270 0Z" fill="${metal}" stroke="#6a98b7"/>
 <path d="M269 0 294-21v109l-25 18z" fill="${dark}" stroke="#365276"/>
 ${rep(8,i=>`<path d="M276 ${4+10*i}l14-11" stroke="#0c1628" stroke-width="4"/>`)}
 <path d="M10 0 37-16h248L265 0Z" fill="#081320"/><path d="M37-9H127M201-9H275" stroke="#1eebff" stroke-width="2.2"/>
 <path d="M40 106v9h14v-9m4 0v9h102v-9" fill="#c69653"/>${rep(25,i=>`<path d="M${59+4*i} 107v8" stroke="#543d1b" stroke-width="1.3"/>`)}
 <rect width="270" height="106" rx="5" fill="${dark}" stroke="#58788e"/>
 ${rep(80,i=>`<path d="M${14+i*3} 6v94" stroke="#385670" stroke-width="1.1"/>`)}
 <path d="M6 0H257L270 15v85l-7 6H17L0 90V8Z" fill="${rim}" stroke="${metal}" stroke-width="3"/>
 <path d="m86 0 96 106h-17L70 0zm5 106L186 0h18L110 106z" fill="${metal}"/>
 <path d="m85 0 93 105M91 105 187 0" stroke="#6d8ba5" stroke-width="1"/>
 ${fan(54)}${fan(216)}
 <text x="136" y="18" fill="#ceecff" font-size="10" text-anchor="middle" font-weight="700" font-family="Arial">GPU</text>
 <path d="M4 0v113h-6V-5H9" stroke="#7895ac" stroke-width="2"/>
 </g>`}</svg>`
}

function linechart(nums,col,id,x=300,y=62){
 const pts=nums.map((a,k)=>[k*x/(nums.length-1),y-(a/100*y)]);let curve=`M0 ${pts[0][1]}`;
 for(let i=1;i<pts.length;i++){let prev=pts[i-1],end=pts[i],middle=(prev[0]+end[0])/2;curve+=` C${middle} ${prev[1]},${middle} ${end[1]},${end[0]} ${end[1]}`}
 return `<svg class="graph" viewBox="0 0 ${x} ${y}" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="gl${id}" x1="0" x2="0" y1="0" y2="1"><stop stop-color="${col}" stop-opacity=".31"/><stop offset="1" stop-color="${col}" stop-opacity=".015"/></linearGradient></defs><path d="${curve}L${x} ${y}H0Z" fill="url(#gl${id})"/><path d="${curve}" fill="none" stroke="${col}" stroke-width="2" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>`;
}

const recentStats = Object.create(null);
const live = `<span class="caption"><i class="dot light"></i> En tiempo real</span>`;
const fmt = (n, digits = 1) => isNum(n) ? n.toLocaleString("es-ES", {maximumFractionDigits:digits}) : "—";
const temp = n => isNum(n) ? fmt(n)+" °C" : "—";
const size = n => isNum(n) ? fmt(n/1073741824) : "—";
const capacity = (a,b) => isNum(b) ? `${size(a)} / ${size(b)} GB` : "—";
const shortName = n => String(n || "—").replace(/^(AMD|NVIDIA|Intel\(R\))\s+/i,"").replace(/\s+(\d+-Core )?Processor$/i,"");
const meta = (game) => `<span class="row" data-no-i18n>${game.launcher==="steam"?storeIcon:""}${esc(game.launcher_name||game.launcher)}</span><i class="sep"></i>`;
const art = '<div class="art" aria-hidden="true"></div><div class="shade"></div>';
const button = (id,text,icon,primary=false,disabled=false) => `<button id="${id}" class="btn${primary?" primary":""}" ${disabled?"disabled":""}>${ic(icon,17)}${text}</button>`;
function chart(data,color,id){
  if(data.length<2) return "";
  const min=Math.max(0,Math.min(...data)-5), top=Math.max(min+22,Math.max(...data)+4);
  return linechart(data.map(n=>(n-min)*100/(top-min)),color,id);
}
function updateStats(node,s,active){
  const cpu=s.cpu||{}, gpu=s.gpu?.gpus?.[0]||{}, mem=s.memory||{};
  const stats=[
    ["cpu",cpu.usage_percent,shortName(cpu.name),cpu.temperature_c,cpu.temperature_c>=90?"#ffb460":"#63b4ff"],
    ["gpu",gpu.usage_percent,shortName(gpu.name),gpu.temperature_c,gpu.temperature_c>=90?"#ffb460":"#2ee6ef"],
    ["ram",mem.usage_percent,capacity(mem.used_bytes,mem.total_bytes),null,"#719aff"],
    ["vram",gpu.vram_usage_percent,capacity(gpu.vram_used_bytes,gpu.vram_total_bytes),null,"#ae95ff"]
  ];
  if(!node.children.length){
    node.innerHTML=stats.map(([id])=>`<button class="card stat" data-part="${id}"></button>`).join("");
    for(const item of node.children) item.onclick=()=>setView("pc",item.dataset.part==="vram"?"gpu":item.dataset.part);
  }
  stats.forEach(([id,v,sub,t,c],idx)=>{
    const item=node.children[idx], data=recentStats[id] ||= [];
    if(isNum(v)){ data.push(v); if(data.length>60)data.shift(); }else data.length=0;
    item.style.setProperty("--tone",c);
    item.innerHTML=`<div class="row">${ic(id,19)}${id.toUpperCase()}<span class="badge">${isNum(t)?temp(t):""}</span></div>
      <div class="num">${fmt(v,0)}${isNum(v)?"<span> %</span>":""}</div><small title="${esc(sub)}">${esc(sub)}</small>${chart(data,c,id)}`;
  });
  const hot=stats.find(r=>r[3]>=90), full=stats.find(r=>r[1]>=92 && (r[0]!=="gpu"||!active));
  const note=$("#nx-notice");
  if(hot||full){
    const r=hot||full;
    const message=hot?"Revisa la refrigeración y los procesos que más recursos consumen.":
      r[0]==="vram"?"Comprueba la memoria de vídeo antes de subir las texturas.":"Consulta qué procesos consumen más recursos.";
    if(!note.children.length){
      note.innerHTML=`<span class="sq">${ic("temp",23)}</span><div><b></b><p></p></div><button class="link">Ver procesos ${ic("arrow",16)}</button>`;
      note.querySelector("button").onclick=()=>setView("pc","processes");
    }
    note.querySelector("b").textContent=r[0].toUpperCase()+" · "+(hot?temp(r[3]):pct(r[1]));
    note.querySelector("p").textContent=message;
  }
  note.hidden=!(hot||full);
}
function hero(node,game,recorded){
  const playing=!!game?.running;
  node.innerHTML=art+`<span class="kicker">${playing?"En juego":recorded?"Último juego registrado":game?"Juego destacado":"Biblioteca"}</span>
    <h2 data-no-i18n>${esc(game?.name||"NEXUS")}</h2>
    <div class="meta">${game?meta(game)+ic("sliders",16)+esc(game.graphics_profile?.mode_name||"Perfil original"):"Añade tu primer juego para empezar."}</div>
    <div class="actions row">${game?(playing?'':button("nx-launch","Jugar","play",true))+button("nx-config","Configurar","sliders"):button("nx-find","Mis juegos","pad",true)}</div>
    <button class="under" id="nx-library">${ic("grid",15)} Ver biblioteca ${ic("chev",14)}</button>`;
  $("#nx-library").onclick=()=>setView("games");
  if(!game){$("#nx-find").onclick=()=>setView("games");return;}
  libraryArt(node.querySelector(".art"),game);
  $("#nx-config").onclick=()=>setView("games",game);
  if(!playing) $("#nx-launch").onclick=async e=>{
    const btn=e.currentTarget;
    btn.disabled=true;
    try {await act(()=>api.post(`/game_center/games/${game.id}/launch`),"Orden de inicio enviada.");}
    finally {setTimeout(()=>{btn.disabled=false;},3000);}
  };
}
function dashboard(){
  setActions(`<span class="head-state" id="nx-session">${ic("pad",19)}<span>Conectando…</span></span>`);
  $("#view").innerHTML=`<div class="nx56"><section class="hero" id="nx-home"></section>
    <div class="bar"><h2>Tu PC ahora</h2><div class="row"><span id="nx-status"></span><i class="sep"></i>
    <button class="link" id="nx-pc">Ver Mi PC ${ic("arrow",16)}</button></div></div>
    <div class="stats"></div><div id="nx-notice" class="notice row" hidden></div></div>`;
  $("#nx-pc").onclick=()=>setView("pc");
  const panel=$("#nx-home");
  let key="",recent=null,last=0,wasPlaying=false;
  hero(panel,null,false);
  Object.values(recentStats).forEach(a=>a.length=0);
  poll(2000,async()=>{
    if(!panel.isConnected) return;
    const [s,active]=await Promise.all([api.get("/pc_control/status").catch(()=>null),api.get("/game_center/active").catch(()=>null)]);
    if(!panel.isConnected)return;
    const current=active?.games?.[0];
    if(!current && (wasPlaying||Date.now()-last>30000)){
      recent=await api.get("/game_center/recent").catch(()=>null);
      if(!panel.isConnected)return;
      last=Date.now();
    }
    wasPlaying=!!current;
    const game=current||recent?.game;
    const id=JSON.stringify([game?.id,game?.running,game?.graphics_profile?.mode_name,!!recent?.recorded]);
    if(id!==key){hero(panel,game,!!recent?.recorded);key=id;}
    nexusPanels.liveGame(panel,current,active?.fps_meter);
    $("#nx-session span").textContent=!active?"Sin conexión":current?"En juego":"Sin juego abierto";
    $("#nx-status").innerHTML=s?live:"Sin datos";
    updateStats($(".nx56 .stats"),s||{},!!current);
  });
}

function pcTabs(tabs){
  for(const [key,title] of [["processes","Procesos"],["apps","Aplicaciones"],["power","Energía"]]){
    const tab=document.createElement("button");
    tab.className="chip";tab.textContent=title;tab.dataset.sub=key;
    tab.onclick=()=>setView("pc",key);
    tabs.appendChild(tab);
  }
}
function highlightPc(tab){
  for(const btn of document.querySelectorAll("#section-pages button")){
    const active=tab==="hardware"?btn.dataset.page==="pc":btn.dataset.sub===tab;
    btn.classList.toggle("active",active);btn.setAttribute("aria-pressed",String(active));
  }
}
function pcSummary(d,main,first){
  const details=$("#view>.grid"), names=Object.create(null);
  details.id="nx-tech";
  const panels=[...details.children];
  const order=["summary",...d.gpus.map(g=>g===main?"gpu":"other"),"cpu","ram","drive","fan","extras","sources"];
  order.forEach((k,i)=>names[k]=panels[i]);
  const screen=d.system.displays?.[0]||{};
  const res=screen.width?`${screen.width} × ${screen.height}`:"—";
  const refresh=screen.refresh?num(screen.refresh,"Hz"):"";
  const ram=`${size(d.ram.total)} GB ${d.ram.facts?.Tipo?.value||""}`;
  const cores=d.cpu.cores?`${d.cpu.cores} núcleos · ${d.cpu.threads||"—"} hilos`:"";
  const drive=d.storage.map(x=>[x.drive,x.kind].filter(Boolean).join(" ")).join(" · ")||"—";
  const secondary=d.gpus.find(g=>g!==main);
  setActions(`<div class="nx56"><div class="row tools"><div class="seg">
    <button id="nx-overview">${ic("grid",16)}Resumen</button><button id="nx-details">${ic("list",16)}Detalles</button></div>
    ${button("nx-copy","Copiar resumen","copy")}</div></div>`);
  const spec=[main?.name,d.cpu.name,ram,drive,res+" "+refresh].filter(Boolean).join("\n");
  $("#nx-copy").onclick=async()=>{
    try {await navigator.clipboard.writeText(spec);toast("Resumen copiado.");}
    catch {modal({title:"Copiar resumen",html:`<textarea class="input" rows="6" readonly>${esc(spec)}</textarea>`,buttons:[{label:"Cerrar",onClick:closeModal}]});}
  };
  const top=(key,caption,title,subtitle)=>`<section class="card featurePart ${key==="cpu"?"purple":""}">
    <div class="row kicker">${ic(key,18)}${caption}</div>${hardware(key)}
    <h2 title="${esc(title||"—")}" data-no-i18n>${esc(shortName(title))}</h2><small>${esc(subtitle)}</small>
    <div id="nx-${key}" class="partMetrics"></div><div class="between"><small id="nx-${key}-info"></small>
    <button class="link" data-part="${key}">Ver detalles ${ic("arrow",16)}</button></div></section>`;
  const parts=[["ram","ram","Memoria RAM",ram],["drive","drive","Almacenamiento",drive],["pc","display","Pantalla",res],
    ...(secondary?[["gpu","other",secondary.integrated?"Gráfica integrada":"Otra gráfica",secondary.name]]:[]),["fan","fan","Refrigeración","—"]];
  details.insertAdjacentHTML("beforebegin",`<div class="nx56" id="nx-machine">
    <div class="pcPair">${top("gpu","Gráfica principal",main?.name,main?.vram_total?size(main.vram_total)+" GB VRAM":"—")}
    ${top("cpu","Procesador",d.cpu.name,cores)}</div>
    <div class="bar"><h2>Otros componentes</h2><span id="nx-data"></span></div>
    <div class="card pcrows">${parts.map(([icon,k,t,value])=>`<button class="pcrow" data-part="${k}">
      <span class="sq">${ic(icon)}</span><b>${t}</b><span class="text" title="${esc(value)}">${esc(value)}</span>
      <span class="note keep" id="nx-part-${k}">${k==="display"?esc(refresh):""}</span>${ic("chev",17)}</button>`).join("")}</div></div>`);
  const frame=$("#nx-machine");
  const pick=nexusPanels.pcDetails(details,d,main,[res,refresh].filter(Boolean).join(" · "),ram,drive,cores);
  function toggle(part){
    frame.hidden=!!part;details.hidden=!part;
    $("#nx-overview").classList.toggle("chosen",!part);$("#nx-details").classList.toggle("chosen",!!part);
    $("#view").scrollTop=0;
    if(part)pick(part);
  }
  $("#nx-overview").onclick=()=>toggle(null);
  $("#nx-details").onclick=()=>toggle("gpu");
  for(const btn of frame.querySelectorAll("[data-part]")){
    btn.onclick=()=>btn.dataset.part==="display"?setView("display"):toggle(btn.dataset.part);
  }
  toggle(first);
  const metrics=rows=>rows.map(([label,v,warm])=>`<div><small>${label}</small><b class="${warm?"warm":""}">${esc(v)}</b></div>`).join("");
  poll(2400,async()=>{
    if(!frame.isConnected)return;
    const s=await api.get("/pc_control/status").catch(()=>null);
    if(!frame.isConnected)return;
    const gpus=s?.gpu?.gpus||[],cpu=s?.cpu||{},mem=s?.memory||{};
    const match=g=>gpus.find(x=>x.name===g?.name);
    const gpu=match(main)||(d.gpus.length===1?gpus[0]:null)||{};
    const fans=(s?.cooling?.fans||[]).filter(f=>f.rpm>0);
    $("#nx-data").innerHTML=s?live:"Sin datos";
    $("#nx-gpu").innerHTML=metrics([["Uso",pct(gpu.usage_percent)],["Temperatura",temp(gpu.temperature_c),gpu.temperature_c>=90],["VRAM",capacity(gpu.vram_used_bytes,gpu.vram_total_bytes||main?.vram_total)]]);
    $("#nx-cpu").innerHTML=metrics([["Uso",pct(cpu.usage_percent)],["Temperatura",temp(cpu.temperature_c),cpu.temperature_c>=90],["Consumo",isNum(cpu.power_watts)?fmt(cpu.power_watts)+" W":"—"]]);
    $("#nx-cpu-info").textContent="Frecuencia · "+num(cpu.frequency_mhz,"MHz");
    $("#nx-gpu-info").textContent="Controlador · "+(main?.facts?.Controlador?.value||s?.gpu?.driver_version||"—");
    $("#nx-part-ram").innerHTML=isNum(mem.usage_percent)?`<span class="meter mini"><i style="width:${Math.min(100,mem.usage_percent)}%"></i></span>${pct(mem.usage_percent)}`:"—";
    $("#nx-part-drive").textContent=pct(s?.storage?.[0]?.usage_percent);
    $("#nx-part-fan").textContent=num(fans[0]?.rpm,"rpm");
    frame.querySelector('[data-part="fan"] .text').textContent=fans.length?fans.length+" ventiladores":"—";
    if(secondary)$("#nx-part-other").textContent=pct(match(secondary)?.usage_percent);
    if(names.fan){
      let readings=names.fan.querySelector(".nx-sensors");
      if(!readings){readings=document.createElement("div");readings.className="nx-sensors";names.fan.appendChild(readings);}
      readings.innerHTML=[...fans,...(s?.cooling?.temperatures||[])].map(t=>`<div class="row"><span>${esc(t.name)}</span><b>${t.rpm?num(t.rpm,"rpm"):temp(t.value)}</b></div>`).join("");
    }
  });
}

function gamePanel(game){
  return `<div class="nx56" id="nx-game">
    <section class="widegame">${art}<div class="meta">${meta(game)}<span id="nx-access">Analizando…</span></div>
      <h1 data-no-i18n>${esc(game.name)}</h1><div class="actions row">
      ${button("launch",game.running?"Juego abierto":"Jugar","play",true,game.running)}
      ${button("nx-restore","Restaurar ajustes","restore",false,true)}</div></section>
    <div class="gamegrid"><section class="card pad" id="nx-profile">Analizando el juego…</section>
      <section class="card pad performance"><div id="nx-score">Leyendo…</div><div id="nx-change"></div>
        <button class="link" id="nx-more-fps">Ver mediciones ${ic("arrow",15)}</button></section></div>
    <section class="card pad" id="nx-coach" hidden></section>
    <div class="bar"><h2>Más opciones</h2></div><div class="moreopts" id="nx-links"></div>
    <div class="nx-insights"><section class="card" id="nx-diagnosis"></section><section class="card" id="nx-follow"></section></div>
    </div>`;
}
function reveal(node){ nexusPanels.reveal(node); }
function initGame(game){
  nexusPanels.gameNavigation();
  libraryArt($("#nx-game .art"),game);
  $("#nx-more-fps").onclick=()=>reveal($("#nx-measurements"));
}
function score(s){
  const count=s.fps?.samples||0, avg=s.fps?.avg;
  const ready=count>=2 && isNum(avg);
  $("#nx-score").innerHTML=`<div class="between"><h2>Rendimiento</h2><span class="tag ${ready?"green":"orange"}">${count} / ${Number(s.samples)||0} <span>válidas</span></span></div>
    <div class="score"><span class="num">${count?fmt(avg):"—"} <small>FPS</small></span>
    <span class="muted">${ready?"Media":count?"Última lectura válida":"Sin muestras"}</span></div>
    <div class="lastseen">${ic("clock",15)}${esc(s.to?when(s.to):"Sin partidas registradas")}</div>
    ${ready?`<div class="nx-reading"><span>FPS mínimo / máximo</span><b>${fmt(s.fps.min)} / ${fmt(s.fps.max)}</b></div>
    <div class="nx-reading"><span>${s.fps_low_method==="typical"?"FPS bajos típicos":"1 % low"}</span><b>${fmt(s.fps_1pct_low)}</b></div>`:
    `<div class="measure">${ic("activity",19)}<div><b>Faltan datos para calcular la media</b><p>Juega unos minutos con NEXUS abierto.</p></div></div>`}`;
}
function access(code){
  if(["MODIFICABLE","ACEPTADO","VERIFICADO"].includes(code))return "Ajustes disponibles";
  if(code==="RESTRINGIDO")return "Requiere permiso";
  if(["DETECTADO","BLOQUEADO"].includes(code))return "Solo lectura";
  return code==="SIN_DATOS"?"Sin datos":"Sin analizar";
}
function comparison(bm,d){
  let a,b,label,description;
  const last=d.batch_check;
  if(d.coach?.result||d.coach?.trial||d.coach?.measuring){
    const message=d.coach.current||d.coach.message||"En prueba";
    $("#nx-change").innerHTML=`<small>${esc(message)}</small>`;
    return;
  }
  if(bm?.available && bm.comparable){
    a=bm.before.fps_avg;b=bm.after.fps_avg;label="Antes y después";description=bm.text;
  }else if(!bm?.available && last?.state==="CONCLUIDO" && last.kept?.length && isNum(last.fps_delta)){
    a=last.fps_before;b=last.fps_after;label="Última prueba";description=when(last.checked_at);
  }
  const el=$("#nx-change");
  if(!isNum(a)||!isNum(b)||a<=0||b<=0){
    el.innerHTML='<small>Antes y después · Faltan mediciones comparables.</small>';return;
  }
  el.innerHTML=`<div class="nx-reading" title="${esc(description||"")}"><span>${label}</span>
    <b>${fmt(a)} → ${fmt(b)} FPS <span class="${b<a?"warm":"accent"}">${b>a?"+":""}${fmt((b-a)*100/a)} %</span></b></div>`;
}
function diagnosis(game,d,mode){
  const panel=$("#nx-diagnosis");
  const token=panel.request={};
  panel.innerHTML=`<div class="row kicker">${ic("activity")} Diagnóstico del juego</div><p>Analizando…</p><button class="link">Ver recomendaciones ${ic("arrow",16)}</button>`;
  panel.querySelector("button").onclick=()=>{
    reveal($("#pcfit"));
    
  };
  comparison(null,d);
  clearTimeout(panel.pending);
  panel.pending=setTimeout(async()=>{
    if(!panel.isConnected)return;
    const fit=await api.get(`/game_config/games/${game.id}/pcfit?mode=${mode}`).catch(()=>null);
    if(!panel.isConnected||panel.request!==token)return;
    comparison(fit?.benchmark,d);
    const why=plainCauses(fit?.bottleneck?.causes)[0];
    const rec=fit?.recommendations?.find(r=>r.status==="recommended");
    panel.querySelector("p").textContent=(why||"Sin datos suficientes.")+(rec?` ${rec.category} · ${rec.current} → ${rec.proposed}`:"");
  },350);
}
function log(game,d){
  const activity=d.activity||[];
  const buttons=[{label:"Cerrar",onClick:closeModal}];
  if(d.can_restore&&!d.running)buttons.push({label:"Restaurar ajustes",onClick:()=>{closeModal();$("#opt-restore")?.click();}});
  modal({title:"Historial de cambios",html:`<p data-no-i18n>${esc(game.name)}</p><div class="nx-log">
    ${activity.length?activity.map(r=>`<section><small>${esc(when(r.at))}</small><b>${esc(r.title)}</b>
      ${r.lines.map(s=>`<div>${esc(s)}</div>`).join("")}${r.problems.map(s=>`<div class="warn">${esc(s)}</div>`).join("")}</section>`).join(""):"Aún no hay cambios registrados."}</div>`,buttons});
}
function timingName(k){return ({live:"En directo",close:"Al cerrar",manual:"Solo en el menú",read:"Solo lectura",blocked:"Protegido",unchanged:"Sin cambios"})[k]||"";}
function bindCoach(game,d,goal,refresh,busy){
  const c=d.coach, box=$("#nx-coach");
  if(!c){box.hidden=true;return;}
  box.hidden=false;
  const choices=[
    ["suggest","Solo recomendar","NEXUS muestra sus sugerencias al salir. Tú decides qué aplicar."],
    ["close","Al cerrar","NEXUS podrá probar un ajuste compatible tras cerrar este juego."],
    ["live","En tiempo real","NEXUS podrá aplicar cambios reversibles verificados durante la partida y ajustes compatibles al cerrar."]];
  const active=choices.find(x=>x[0]===c.mode)||choices[0], result=c.result;
  const pending=!!c.trial, before=result?.before, after=result?.after;
  const fps=v=>isNum(v)?fmt(v)+" FPS":"—";
  const rate=v=>isNum(v)?fmt(v,2):"—";
  const comparisonLine=(label,a,b,format=fps)=>`<div class="nx-reading"><span>${label}</span><b>${format(a)} → ${format(b)}</b></div>`;
  const limit=result?.floor??(Math.max(c.baseline?.mean_raw||0,c.accepted?.mean_raw||0)*.95);
  const message=c.current||c.message||active[2];
  box.innerHTML=`<div class="nx-coach-head"><h2>${ic("activity",18)} Fluidez y automatización</h2>
    <span class="tag ${c.select?"orange":"cyan"}">${pending?("Prueba · "+c.sessions+" / 2"):active[1]}</span></div>
    <div class="nx-coach-grid"><div><div class="nx-switches" role="group" aria-label="Permiso de este juego">
      ${choices.map(([key,label])=>`<button type="button" data-coach="${key}" aria-pressed="${key===active[0]}" ${busy?"disabled":""}>${label}</button>`).join("")}
    </div><p class="nx-coach-info">${esc(c.paused?"Seguimiento pausado":active[2])}</p>
    ${active[0]!=="suggest"?'<button class="link" data-pause>Pausar seguimiento</button>':""}
    ${active[0]==="live"&&!c.live.length?'<p class="nx-coach-info">Sin cambios verificados en directo. Se evaluará al cerrar.</p>':""}
    <div class="nx-coach-actions">${pending?c.select?
      `<button class="btn" data-coach="keep" ${d.running?"disabled":""}>Conservar</button>${c.can_undo?`<button class="btn" data-coach="undo" ${d.running?"disabled":""}>Restaurar prueba</button>`:'<button class="btn" data-all>Revisar restauración</button>'}`:"":
      `<button class="btn ${c.baseline?"":"primary"}" data-coach="measure" ${c.measuring||busy?"disabled":""}>${c.measuring?"Midiendo…":c.baseline?"Volver a medir":"Medir primero"}</button>
      <button class="btn" data-once ${busy||d.running||!d.pending?"disabled":""}>Optimizar ahora</button>`}
    </div></div>
    <div class="nx-proof" aria-live="polite">
      <strong>${esc(message===active[2]?"Seguimiento de este juego":message)}</strong>
      ${c.trial?`<span class="dim">${esc(c.trial)}</span>`:""}
      ${result?comparisonLine("Media",before?.fps_avg,after?.fps_avg)+comparisonLine(after?.low_method==="1pct"?"1 % más lento":"Bajones típicos",before?.fps_1pct_low_avg,after?.fps_1pct_low_avg)+comparisonLine("Fotogramas de más de 50 ms/min",before?.slow_per_min,after?.slow_per_min,rate):""}
      ${c.baseline?`<div class="nx-reading"><span>Original · Última aceptada</span><b>${fps(c.baseline.fps_avg)} · ${fps(c.accepted?.fps_avg)}</b></div>`:""}
      ${limit?`<div class="nx-reading"><span>Mínimo para conservar</span><b>${fps(limit)}</b></div>`:'<p class="nx-coach-info">Solo se admite perder hasta un 5 % de la media si mejoran los bajones.</p>'}
    </div></div>`;
  const prompts={
    measure:["Medir primero","Juega con tus ajustes actuales. NEXUS medirá la fluidez sin modificar opciones durante la prueba."],
    keep:["Conservar","Se conservarán los valores actuales y terminará la prueba."],
    undo:["Restaurar prueba","Se recuperarán solo los valores que NEXUS cambió durante esta prueba."]};
  for(const [key,label,info] of choices)prompts[key]=[label,info];
  for(const button of box.querySelectorAll("[data-coach]")){
    button.onclick=async()=>{
      const action=button.dataset.coach;
      const [title,info]=prompts[action];
      if(!await confirmDialog(title,game.name+" · "+info))return;
      if(!box.isConnected)return;
      for(const b of box.querySelectorAll("button"))b.disabled=true;
      try{await api.post(`/game_config/games/${game.id}/automation`,{confirm:true,action,goal});}
      catch(error){toast(error.message,true);}
      if(box.isConnected)refresh(goal);
    };
  }
  const pause=box.querySelector("[data-pause]");
  if(pause)pause.onclick=async()=>{
    if(!await confirmDialog("Pausar seguimiento","Se comprobará la prueba pendiente sin iniciar otras."))return;
    pause.disabled=true;
    try{await api.post('/game_config/games/'+game.id+'/auto/pause',{confirm:true});}
    catch(error){toast(error.message,true);}
    if(box.isConnected)refresh(goal);
  };
  const once=box.querySelector("[data-once]");
  if(once)once.onclick=()=>$("#opt-apply").click();
  const all=box.querySelector("[data-all]");
  if(all)all.onclick=()=>$("#opt-restore").click();
  $("#opt-apply").disabled ||= pending;
  $("#opt-auto").onclick=()=>{document.querySelector(".nx-subback")?.click();box.scrollIntoView({block:"center"});box.querySelector('[aria-pressed=true]').focus({preventScroll:true});};
  $("#opt-auto").textContent="Configurar automatización";
}


function bindGame(game,d,mode,refresh,busy){
  const active=d.auto_follow||d.library_auto;
  const status=access(d.file_state);
  $("#nx-access").textContent=status;
  $("#nx-access").title=d.file_summary||"";
  const play=$("#launch");
  play.disabled=!!d.running;
  play.innerHTML=ic("play",17)+(d.running?"Juego abierto":"Jugar");
  const restore=$("#nx-restore");
  restore.disabled=busy||d.running||!d.can_restore;
  restore.onclick=()=>$("#opt-restore").click();
  const sections=[
    ["max_fps","Más FPS","bolt","Prioriza los FPS aunque haya que reducir la calidad gráfica."],
    ["balanced","Equilibrado","sliders","Conserva la calidad si el juego alcanza tu objetivo de FPS."],
    ["ultra","Mayor calidad","eye","Prioriza el detalle gráfico."],
    ["auto","Automático","spark","NEXUS propone un perfil para tu PC."] ];
  const note=d.running?"Cierra el juego para aplicar cambios.":status==="Solo lectura"?"Los ajustes internos se cambian desde el menú del juego.":sections.find(s=>s[0]===mode)?.[3];
  const profile=$("#nx-profile");
  profile.innerHTML=`<div class="between"><h2>Perfil gráfico</h2><span class="tag cyan">${d.running?"En juego":d.pending?"Vista previa":d.ladder.state==="APLICADO"?"Aplicado":status}</span></div>
    <div class="modes">${sections.map(([key,label,icon])=>`<button data-style="${key}" aria-pressed="${key===mode}" class="${key===mode?"selected":""}" ${busy?"disabled":""}>${ic(icon,15)}${label}</button>`).join("")}</div>
    <p class="fine">${esc(note||"")}</p>
    <div class="target between"><span class="row">${ic("target",17)}Objetivo de FPS</span><div id="nx-target"></div></div>
    <button class="btn primary full" id="nx-review">${ic("sliders",17)}${d.pending?"Revisar cambios":"Ver ajustes"}</button>`;
  for(const btn of profile.querySelectorAll("[data-style]"))btn.onclick=()=>{
    if(mode!==btn.dataset.style)refresh(btn.dataset.style);
  };
  const on=$("#opt-fps-on"), controls=on.parentElement;
  $("#opt-fps").setAttribute("aria-label","Objetivo de FPS");
  if(mode==="max_fps"){
    
    $("#nx-target").textContent="Sin objetivo";
  }
  else {
    
    $("#nx-target").appendChild(controls);
  }
  $("#nx-review").onclick=()=>reveal($("#studio-review"));
  const count=d.discovery?.items?.length||0, mapped=d.discovery?.menu?.filter(r=>r.key).length||0;
  const links=[
    ["sliders","Ajustes detectados",count+" ajustes",$("#optimize .discovery:not(.visual-menu)")],
    ["list","Menú gráfico",mapped?mapped+" vinculados":"Sin ajustes vinculados",$("#menu-book")],
    ["activity","Historial de cambios","Ver actividad","log"]];
  $("#nx-links").innerHTML=links.map(([icon,title,sub,node])=>`<button class="card opt" ${node?"":"disabled"}>${ic(icon,19)}<span>${title}<small>${sub}</small></span>${ic("chev",16)}</button>`).join("");
  $("#nx-links").querySelectorAll("button").forEach((btn,i)=>{
    const node=links[i][3];btn.onclick=()=>node==="log"?log(game,d):reveal(node);
  });
  const follow=$("#nx-follow");
  bindCoach(game,d,mode,refresh,busy);
  if(d.coach){
    follow.innerHTML=`<div class="row kicker">${ic("sliders")} Compatibilidad</div><p></p><button class="link">Ver ajustes ${ic("arrow",16)}</button>`;
    follow.querySelector("p").textContent=["live","close","manual","read","blocked"].map(k=>[k,d.rows.filter(r=>r.timing===k).length]).filter(r=>r[1]).map(([k,n])=>n+" "+timingName(k)).join(" · ")||"Sin cambios pendientes";
    follow.querySelector("button").onclick=()=>reveal($("#studio-review"));
    if(!busy)diagnosis(game,d,mode);
    return;
  }
  follow.innerHTML=`<div class="row kicker">${ic("refresh")} Ajustes automáticos</div>
    <p>${active?"Seguimiento activo al cerrar el juego.":"Puedes autorizar cambios y pruebas al cerrar el juego."}</p>
    <button class="link" ${busy||(!active&&d.running)?"disabled":""}>${busy?"Trabajando…":active?"Pausar seguimiento":"Revisar y activar"} ${ic("arrow",16)}</button>`;
  follow.querySelector("button").onclick=async()=>{
    if(!active){$("#opt-auto").click();return;}
    if(!await confirmDialog("Pausar seguimiento",`${game.name} conservará los cambios actuales. NEXUS comprobará las pruebas pendientes sin iniciar otras. La pausa también se aplica a la automatización de la biblioteca.`,"Pausar"))return;
    try{
      await api.post(`/game_config/games/${game.id}/auto/pause`,{confirm:true});
      if(follow.isConnected)refresh(mode);
    }catch(error){toast(error.message,true);}
  };
  if(!busy)diagnosis(game,d,mode);
}
return {ic,timingName,hardware,storeIcon,dashboard,pcTabs,highlightPc,pcSummary,gamePanel,initGame,score,bindGame,access};
})();

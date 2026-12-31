// Las vistas secundarias utilizan los controles reales del agente y conservan su estado.
const nexusPanels = (() => {
  const icon = (name,px=18)=>studio.ic(name,px);
  const caption = (name,label)=>`<span class="nx-caption">${icon(name)}${label}</span>`;
  const titles = {review:"Cambios",settings:"Ajustes detectados",menu:"Menú gráfico",perf:"Rendimiento",
    guide:"Guía",pcfit:"Diagnóstico",intel:"Ficha",advanced:"Avanzado"};
  const steps = {DETECTADO:"Detectado",ANALIZADO:"Analizado",MODIFICABLE:"Ajustes disponibles",APLICADO:"Aplicado",
    ACEPTADO:"Aceptado",VERIFICADO:"Verificado",OPTIMIZADO:"Optimizado"};
  const modes={auto:"Automático",balanced:"Equilibrado",max_fps:"Más FPS",ultra:"Mayor calidad"};

  function gameNavigation(){
    const area=$(".nx-sections");
    let simple;
    area.insertAdjacentHTML("afterbegin",`<div class="nx-subtop span-3">
      <button class="nx-subback">${icon("back")}Volver al perfil</button>
      <div class="nx-subnav"></div></div>`);
    const links=document.createElement("div");
    links.className="nx-tools";
    const options=[["guide","list","Guía de ajustes"],["intel","info","Ficha del juego"]];
    links.innerHTML=options.map(([key,ic,label])=>`<button data-to="${key}">${icon(ic)}${label}${icon("chev",16)}</button>`).join("");
    $("#nx-game").appendChild(links);
    for(const b of links.children)b.onclick=()=>show(b.dataset.to);
    area.querySelector(".nx-subback").onclick=()=>show("home");
    area.hidden=true;
  }
  function select(key){
    if(key==="home")return $("#nx-game");
    if(key==="settings")return $("#optimize .discovery:not(.visual-menu)");
    if(key==="menu")return $("#menu-book");
    if(key==="advanced")return $("#advanced")||$("#nx-simple");
    if(key==="review")return $("#studio-review");
    return $("#"+key)?.parentElement;
  }
  function show(key,reset=true){
    const area=$(".nx-sections"),root=$("#nx-game"),view=$("#view");
    if(!area||!root)return;
    if(!select(key))key="home";
    const current=select(key);
    if(key!=="home"&&!root.hidden)area.dataset.homeTop=view.scrollTop;
    area.dataset.page=key;
    root.hidden=key!=="home";
    area.hidden=!root.hidden;
    if(key==="home"){
      view.scrollTop=Number(area.dataset.homeTop)||0;
      return;
    }
    const nav=area.querySelector(".nx-subnav");
    nav.innerHTML=Object.keys(titles).filter(k=>select(k)).map(k=>
      `<button data-to="${k}" aria-pressed="${key===k}">${titles[k]}</button>`).join("");
    for(const b of nav.children)b.onclick=()=>show(b.dataset.to);
    for(const child of area.children){
      if(child.classList.contains("nx-subtop"))continue;
      const used=child===current||child.contains(current);
      child.hidden=!used;
      if(child.tagName==="DETAILS")child.open=used;
    }
    for(const part of area.querySelectorAll("#optimize>.discovery, #optimize>.nx-review-body")){
      const active=part.classList.contains("nx-review-body")?key==="review":part===current;
      part.hidden=!active;
      if(part.tagName==="DETAILS")part.open=active;
    }
    if(reset){
      view.scrollTop=0;
      nav.querySelector('[aria-pressed="true"]')?.scrollIntoView({block:"nearest",inline:"nearest"});
    }
    if(key==="pcfit"&&reset)$("#pcfit-load")?.click();
    if(key==="intel"&&reset)$("#intel-load")?.click();
  }
  function reveal(node){
    if(!node)return;
    const key=node.id==="nx-measurements"?"perf":node.id==="pcfit"?"pcfit":node.id==="menu-book"?"menu":node.classList.contains("discovery")?"settings":"review";
    show(key);
  }
  function refreshGame(outcome){
    const area=$(".nx-sections");
    if(outcome)show("review");
    else if(area&&!area.hidden)show(area.dataset.page,false);
    else if(area)for(const el of area.querySelectorAll("#optimize>.discovery"))el.hidden=true;
  }
  function reviewTop(d,mode,busy){
    const pending=Number(d.pending)||0, state=steps[d.ladder?.state]||studio.access(d.file_state);
    return `<div class="nx-review-head">
      <div>${caption("sliders","Perfil gráfico")}<h2>${esc(modes[mode]||d.mode_name)}<span class="nx-tag">${esc(state)}</span></h2></div>
      <div class="nx-actionbar"><button class="btn" id="opt-restore" ${busy||!d.can_restore||d.running?"disabled":""}>${icon("restore",16)}Restaurar ajustes</button>
      <button class="btn primary" id="opt-apply" ${busy||!pending||d.running?"disabled":""}>${icon("check",16)}${pending?("Optimizar · "+pending):"Sin cambios pendientes"}</button></div>
    </div>`;
  }
  function recent(latest,html){
    if(!latest)return "";
    const hasProblems=latest.problems?.length;
    return `<details class="nx-result" ${hasProblems?"open":""}>
      <summary>${caption("clock","Última optimización")}<span>${esc(latest.at?when(latest.at):"")}</span>
        ${hasProblems?'<b class="warn">Revisar avisos</b>':""}${icon("down",16)}</summary>
      <div>${html}</div></details>`;
  }
  function follow(d,busy){
    if(d.coach)return `<div class="nx-actions-card"><div>${caption("refresh","Permiso de este juego")}<p>${d.coach.mode==="live"?"En tiempo real":d.coach.mode==="close"?"Al cerrar":"Solo recomendar"}</p></div>
      <button class="btn" id="opt-auto">Configurar automatización</button></div>`;
    return `<div class="nx-actions-card">
      <div>${caption("refresh","Ajustes automáticos")}<p>${d.auto_follow||d.library_auto?"Seguimiento activo al cerrar el juego.":"Puedes autorizar cambios y pruebas al cerrar el juego."}</p></div>
      <div class="nx-actionbar">${d.auto_follow&&!simpleView()?'<button class="btn" id="opt-notice">Probar aviso de Windows</button>':""}
      <button class="btn" id="opt-auto" ${busy||d.running?"disabled":""}>${d.auto_follow||d.library_auto?"Revisar automatización":"Revisar y activar"}${icon("arrow",16)}</button></div></div>`;
  }
  function library(game,count){
    const title=$(".featured-info h2"), group=$(".library-cards");
    title.insertAdjacentHTML("beforebegin",`<div class="nx-library-kicker">${game.running?"Juego abierto":"Juego destacado"}</div>`);
    $("#game-analysis").insertAdjacentHTML("afterbegin",icon("sliders",16));
    group.insertAdjacentHTML("beforebegin",`<div class="nx-library-heading"><h2>Biblioteca</h2><span>${count}</span>
      <button id="nx-filter">${icon("sliders",16)}Filtrar</button></div>`);
    $("#nx-filter").onclick=()=>{const menu=$("#game-tools");menu.open=true;menu.querySelector("summary").focus();};
    const metrics=$(".performance-strip");
    metrics.insertAdjacentHTML("afterend",`<button class="nx-perf-link">Ver rendimiento ${icon("arrow",16)}</button>`);
    $(".nx-perf-link").onclick=()=>{renderGame(game);show("perf");};
  }
  function libraryInfo(el,game,plan){
    const ready=["MODIFICABLE","ACEPTADO","VERIFICADO"].includes(plan.file_state);
    const label=studio.access(plan.file_state);
    const header=el.closest(".featured-info").querySelector(".nx-library-kicker");
    header.textContent=game.running?"Juego abierto":label;
    header.classList.toggle("warn",!ready&&!game.running);
    el.innerHTML=`<span data-no-i18n>${game.launcher==="steam"?studio.storeIcon:icon("pad",16)}${esc(game.launcher_name||game.launcher)}</span>
      ${plan.fps_target_enabled===false?"<span>Objetivo de FPS apagado</span>":isNum(plan.fps_target)?`<span>${icon("target",16)}Objetivo · ${num(plan.fps_target,"FPS")}</span>`:""}`;
  }
  function pcDetails(details,d,main,screen,ram,drive,cores){
    const old=[...details.children];
    const extras=old.slice(1+d.gpus.length);
    const list=d.gpus.map((g,i)=>[g===main?"gpu":"other"+i,"gpu",g.integrated?"Gráfica integrada":"Tarjeta gráfica",
      g.name,g.vram_total?gb(g.vram_total)+" VRAM":"",old[1+i]]);
    if(main)list.sort((a,b)=>Number(b[0]==="gpu")-Number(a[0]==="gpu"));
    list.push(["cpu","cpu","Procesador",d.cpu.name,cores,extras[0]],["ram","ram","Memoria RAM",ram,"",extras[1]],
      ["drive","drive","Almacenamiento",drive,"",extras[2]],["display","pc","Pantalla",screen,"",null],
      ["fan","fan","Refrigeración","Sistema y temperaturas","",extras[3]],
      ["extras","bolt","Compatibilidad","Tecnologías","",extras[4]],["sources","info","Origen de los datos","Fuentes","",extras[5]],
      ["overview","list","Equipo","Resumen del ordenador","",old[0]]);
    const menu=document.createElement("div");
    menu.className="nx-part-list";
    const sheet=document.createElement("div");
    sheet.className="nx-sheet";
    details.replaceChildren(menu,sheet);
    sheet.innerHTML='<div class="nx-spec-hero"></div><div class="nx-spec-title"><h3>Especificaciones</h3><button></button></div>';
    const origin=sheet.querySelector("button");
    origin.innerHTML=icon("info",16)+"Origen de los datos";
    origin.onclick=()=>pick("sources");
    list.forEach(([id,pic,label,name,desc,panel])=>{
      const item=document.createElement("button");
      item.innerHTML=icon(pic,20)+`<span>${esc(label)}<small>${esc(id==="gpu"||id==="cpu"?String(name||"—").replace(/^(NVIDIA|AMD) /,""):name||"—")}</small></span>`;
      item.dataset.part=id;
      item.onclick=()=>id==="display"?setView("display"):pick(id);
      menu.appendChild(item);
      if(panel)sheet.appendChild(panel);
    });
    function pick(request){
      if(request==="other")request=list.find(x=>x[0].startsWith("other"))?.[0];
      const active=list.find(x=>x[0]===request&&x[5])||list[0];
      const [id,pic,label,name,desc]=active;
      for(const row of list)if(row[5])row[5].hidden=row!==active;
      for(const b of menu.children)b.setAttribute("aria-pressed",String(b.dataset.part===id));
      sheet.querySelector(".nx-spec-hero").innerHTML=`<div>${caption(pic,esc(label))}
        <h2>${esc(name||"—")}</h2>${desc?`<span class="nx-tag">${esc(desc)}</span>`:""}</div>
        ${["gpu","cpu"].includes(pic)?studio.hardware(pic,"detail"):icon(pic,78)}`;
      origin.hidden=id==="sources";
      $("#view").scrollTop=0;menu.querySelector('[aria-pressed="true"]')?.scrollIntoView({block:"nearest",inline:"nearest"});
    }
    return pick;
  }
  function settings(){
    const group=$("#view>.grid");
    if(!group)return;
    group.classList.add("nx-settings");
    for(const [index,p] of [...group.children].entries()){
      const art=p.querySelector("#startup")?"lock":p.querySelector("[data-notify]")?"speaker":p.querySelector("#diag-export")?"info":index?"pc":"game";
      p.querySelector("h3")?.insertAdjacentHTML("afterbegin",icon(art,20));
    }
    group.querySelector("#diag-export")?.closest(".panel").classList.add("nx-help");
  }
  function liveGame(panel,game,meter){
    let card=$("#nx-live-card");
    panel.classList.toggle("nx-playing",!!game);
    if(!game){card?.remove();return;}
    if(card&&card.dataset.id!==game.id){card.remove();card=null;}
    const sample=game.last_sample||{};
    if(!card){
      panel.insertAdjacentHTML("afterend",`<section id="nx-live-card" class="card">
        <div class="nx-live-title"><strong id="nx-live-fps"></strong><span id="nx-avg"></span><span id="nx-low"></span>
        <small><i class="dot light"></i> En tiempo real</small></div><div id="nx-plot"></div></section>`);
      card=$("#nx-live-card");
      card.dataset.id=game.id;
      card.frames=[];
      api.get(`/game_center/games/${game.id}/history?limit=16`).then(rows=>{
        if(!card.isConnected||!Array.isArray(rows)||!isNum(sample.session_seconds))return;
        const start=Date.parse(sample.ts)-1000*sample.session_seconds;
        card.frames=[...rows.filter(r=>Date.parse(r.ts)>=start),...card.frames];
        paintFrames(card);
      }).catch(()=>{});
    }
    const value=$("#nx-live-fps");
    value.textContent=isNum(sample.fps)?num(sample.fps,"FPS"):"Midiendo FPS…";
    value.title=meter?.reason||"";
    $("#nx-low").textContent=isNum(sample.fps_1pct_low)?"1 % low · "+num(sample.fps_1pct_low,"FPS"):"";
    if(sample.ts)card.frames.push(sample);
    paintFrames(card);
  }
  function paintFrames(card){
    const end=Date.now(), floor=end-60000;
    const recent=new Map(card.frames.map(r=>[Date.parse(r.ts),r]));
    card.frames=[...recent.keys()].filter(t=>t>=floor&&t<=end).sort((a,b)=>a-b).map(t=>recent.get(t));
    const good=card.frames.filter(r=>isNum(r.fps)&&r.fps>0&&r.foreground!==false);
    $("#nx-avg").textContent=good.length>1?"Media · "+num(good.reduce((n,r)=>n+r.fps,0)/good.length,"FPS"):"";
    if(good.length<2){
      $("#nx-plot").innerHTML=`<small>${icon("activity")} Esperando más muestras de FPS</small>`;
      return;
    }
    const max=Math.max(...good.map(r=>r.fps)), min=Math.min(...good.map(r=>r.fps));
    const spread=Math.max(max-min,18);
    let last=0, line="";
    for(const r of card.frames){
      if(!good.includes(r)){last=0;continue;}
      const t=Date.parse(r.ts), x=(t-floor)/60, y=45-70*(r.fps-(max+min)/2)/spread;
      line+=(t-last>8500?"M":"L")+x+" "+y+" ";last=t;
    }
    $("#nx-plot").innerHTML=`<svg viewBox="0 0 1000 90" preserveAspectRatio="none" aria-hidden="true">
      <path d="${line}" vector-effect="non-scaling-stroke" stroke="#35e3f4" stroke-width="2" stroke-linejoin="round" fill="none"/></svg>
      <div><span>−60 s</span><span>−45 s</span><span>−30 s</span><span>−15 s</span><span>Ahora</span></div>`;
  }
  return {gameNavigation,show,reveal,refreshGame,reviewTop,recent,follow,caption,pcDetails,settings,library,libraryInfo,liveGame};
})();

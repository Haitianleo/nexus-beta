"use strict";
const NXCommunity = (() => {
  const t=(es,en)=>window.NEXUS_LANG==="en"?en:es;
  const get=id=>document.getElementById("nc-"+id);
  let generation=0,status={},tab="room",timer,loading=false,draft=null;
  async function call(action,args={}){
    try{return await window.pywebview.api.community(action,args)||{error:"offline"};}
    catch{return {error:"offline"};}
  }
  const fail=e=>({
    "429":t("Espera unos segundos y vuelve a intentarlo.","Please wait a moment before trying again."),
    "403":t("No se permite enviar este mensaje.","You cannot send this message."),
    "422":t("Revisa el alias y el texto del mensaje.","Check the nickname and message."),
    invalid:t("Elige otro alias. Usa de 2 a 22 letras, números, guiones o guiones bajos.","Choose another nickname. Use 2–22 letters, digits, hyphens or underscores.")
  })[e]||t("Sin conexión. Comprueba que el servidor esté activo e inténtalo de nuevo.","Offline. Check the server is running and try again.");
  const btn=(label,action,klass="")=>{
    const b=document.createElement("button");b.type="button";b.className="nc-btn "+klass;
    b.textContent=label;b.onclick=action;return b;
  };
  function navigate(){
    clearInterval(timer);generation++;loading=false;draft=null;
    if(status.joined){call("leave");status.joined=false;}
  }
  function note(value,error=false){
    const n=get("note");if(n){n.textContent=value;n.classList.toggle("nc-error",error);}
  }
  function messages(items){
    const box=get("log");if(!box)return;
    const stamp=JSON.stringify(items);
    if(box._stamp===stamp)return;
    const bottom=box.scrollHeight-box.scrollTop-box.clientHeight<55;
    box._stamp=stamp;box.replaceChildren();
    if(!items.length){
      const e=document.createElement("p");e.className="nc-empty";
      e.textContent=t("Aún no hay mensajes. ¿Qué juego estás ajustando?","No messages yet. Which game are you tuning?");
      box.append(e);return;
    }
    for(const m of items){
      // No message, alias or remote value is interpreted as HTML, a URL, or a command.
      const div=document.createElement("article");div.className="nc-post"+(m.mine?" self":"");
      const head=document.createElement("div");head.className="nc-row";
      const author=document.createElement("strong");author.textContent=m.alias+" · "+m.tag.slice(0,6);
      const date=document.createElement("time");date.textContent=new Date(m.time*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});
      head.append(author,date);
      const act=async action=>{
        const seq=generation;
        const r=await call(action,{id:m.id,tag:m.tag});
        if(seq!==generation)return;
        if(r.error)return note(fail(r.error),true);
        note(action==="report"?t("Reporte enviado.","Report sent."):action==="block"?t("Alias bloqueado.","Nickname blocked."):t("Mensaje eliminado.","Message deleted."));
        poll(seq);
      };
      if(m.mine)head.append(btn(t("Eliminar","Delete"),()=>act("delete"),"link"));
      else head.append(btn(t("Bloquear","Block"),()=>act("block"),"link"),btn(t("Reportar","Report"),()=>act("report"),"link"));
      const body=document.createElement("p");body.textContent=m.text;
      div.append(head,body);box.append(div);
    }
    if(bottom)box.scrollTop=box.scrollHeight;
  }
  async function poll(seq){
    if(seq!==generation||loading||document.hidden||!get("log"))return;
    loading=true;
    const result=await call("room");
    if(seq!==generation)return;
    loading=false;
    if(result.error){note(fail(result.error),true);return;}
    if(get("note")?.classList.contains("nc-error"))note("");
    messages(result.messages);
  }
  function joined(seq,first){
    get("room").innerHTML=`<div class="nc-row"><h2># general</h2><button class="nc-btn link" id="nc-reset">${t("Desbloquear todos","Unblock all")}</button><button class="nc-btn" id="nc-leave">${t("Salir","Leave")}</button></div>
      <div id="nc-log" role="log" aria-live="polite" aria-relevant="additions"></div>
      <form id="nc-send" class="nc-row"><input maxlength="360" required id="nc-text" autocomplete="off" class="nc-field" aria-label="${t("Mensaje","Message")}" placeholder="${t("Escribe un mensaje","Write a message")}"><button class="nc-btn fill">${t("Enviar","Send")}</button></form>
      <p role="status" id="nc-note"></p>`;
    get("leave").onclick=async()=>{clearInterval(timer);await call("leave");if(seq===generation)render();};
    get("reset").onclick=async()=>{await call("unblock");poll(seq);};
    get("send").onsubmit=async e=>{
      e.preventDefault();
      const input=get("text"),text=input.value.trim();
      if(!text||input.disabled)return;
      input.disabled=true;
      if(!draft||draft.text!==text)draft={text,nonce:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("")};
      const r=await call("send",draft);
      if(seq!==generation)return;
      input.disabled=false;input.focus();
      if(r.error)return note(fail(r.error),true);
      draft=null;input.value="";note("");get("log").scrollTop=get("log").scrollHeight;poll(seq);
    };
    messages(first);get("text").focus();timer=setInterval(()=>poll(seq),4500);
  }

  function roomPage(seq){
    get("body").innerHTML=`<div class="nc-grid">
      <div class="nc-card" id="nc-room">
       <div class="nc-speaker"><svg viewBox="0 0 58 54" stroke="currentColor" fill="none" stroke-width="2.8" stroke-linejoin="round"><path d="M9 5h29a6 6 0 0 1 6 6v16a6 6 0 0 1-6 6H22L9 43v-10a6 6 0 0 1-6-6V11a6 6 0 0 1 6-6Z"/><path d="M50 17q5 1 5 7v12q0 6-6 6v8l-11-8H26M13 17h20m-20 7h12"/></svg></div>
       <h2>${t("Sala general","General chat")}</h2>
       <p>${t("Comparte tus ajustes, pregunta por un juego o ayuda a otro jugador.","Share your settings, ask about a game or help another player.")}</p>
       <form id="nc-join">
       <label for="nc-alias">${t("Tu alias","Your nickname")}</label>
       <div class="nc-row"><input class="nc-field" placeholder="${t("Elige un alias","Choose a nickname")}" id="nc-alias" autocomplete="off" minlength="2" maxlength="22" required>
       <button class="nc-btn fill">${t("Entrar al chat","Join chat")}  →</button></div>
       </form>
       <p class="nc-fine">${t("Al entrar te conectas al servidor. Todos los participantes verán tu alias, etiqueta y mensajes durante un máximo de 7 días. Evita datos personales. No se comparte tu biblioteca.","Joining connects you to the server. Your nickname, tag and messages are visible to everyone in the room for up to 7 days. Avoid personal information. Your library stays private.")}</p>
       <p id="nc-note" role="status"></p>
      </div>
      <div class="nc-stack"><div class="nc-card"><h3>${t("Comparte tus ajustes","Share your settings")}</h3><p>${t("Indica el juego, la resolución y qué cambio te ayudó con los FPS o los tirones.","Mention the game, resolution and which change helped with FPS or stutter.")}</p></div>
      <div class="nc-card"><h3>${t("Reglas de la sala","Room rules")}</h3><p>${t("Respeta a los demás. Nada de spam, credenciales ni archivos. Los alias no verifican la identidad de nadie.","Respect others. No spam, credentials or files. Nicknames do not verify anyone’s identity.")}</p><p class="nc-fine" id="nc-host"></p></div></div>
      </div>`;
    get("alias").value=status.alias||"";
    get("host").textContent=status.server;
    get("join").onsubmit=async e=>{
      e.preventDefault();const button=e.target.querySelector("button");if(button.disabled)return;
      button.disabled=true;
      note(t("Conectando…","Connecting…"));
      const r=await call("join",{alias:get("alias").value.trim()});
      if(seq!==generation){await call("leave");return;}
      button.disabled=false;
      if(r.error){await call("leave");return note(fail(r.error),true);}
      status.joined=true;joined(seq,r.messages);
    };
  }
  async function profiles(seq){
    let games;
    try{games=Object.values(await window.pywebview.api.community_profiles());}
    catch{games=[];}
    if(seq!==generation)return;
    get("body").innerHTML=`<div class="nc-grid"><div class="nc-card">
      <div class="nc-label">${games.length} ${t("FICHAS INCLUIDAS","BUNDLED PROFILES")}</div>
      <h2>${t("¿Qué conviene probar?","What should I try?")}</h2>
      <p>${t("Estas estimaciones orientan el orden de las pruebas. El impacto real depende de tu equipo.","These estimates help order tests. Actual impact depends on your hardware.")}</p>
      <label for="nc-games">${t("Elige un juego","Choose a game")}</label>
      <select class="nc-field" id="nc-games"></select><div id="nc-settings"></div></div>
      <div class="nc-card"><h3>${t("Aporta una comparación","Contribute a comparison")}</h3>
      <p>${t("Juega la misma escena antes y después de ajustar una opción. Compara FPS medios, mínimos del 1 % y tirones. Anota si cambia el aspecto del juego.","Play the same scene before and after changing one setting. Compare average FPS, 1% lows and stutters. Note any visual difference.")}</p>
      <p>${t("En GitHub, abre una propuesta de perfil. La revisión es manual. Aquí no se envían archivos ni se aplican ajustes.","Open a profile request on GitHub for manual review. This page does not upload files or apply settings.")}</p>
      <div class="nc-fine selectable">github.com/Haitianleo/nexus-beta</div></div></div>`;
    const select=get("games");
    games.forEach((g,i)=>select.add(new Option(g.name,i)));
    select.onchange=()=>{
      const dest=get("settings");dest.replaceChildren();
      const rows=Object.entries(games[select.value]?.categories||{});
      const level=[t("Sin datos","Unknown"),t("Bajo","Low"),t("Medio","Medium"),t("Alto","High")];
      const head=document.createElement("div");head.className="nc-table nc-fine";
      for(const label of [t("Ajuste","Setting"),t("Coste en FPS","FPS cost"),t("Impacto visual","Visual impact")]){
        const cell=document.createElement("span");cell.textContent=label;head.append(cell);
      }
      dest.append(head);
      for(const [key,row] of rows){
        const line=document.createElement("div");line.className="nc-table";
        for(const v of [row.menu||key,level[row.cost||0],level[row.visual||0]]){
          const cell=document.createElement("span");cell.textContent=v;line.append(cell);
        }
        dest.append(line);
      }
    };
    select.onchange();
  }
  async function privacy(seq){
    const bridge=window.pywebview.api;
    let usage=null,updates=null;
    try{const prefs=await bridge.community_privacy();usage=prefs.usage;updates=prefs.updates;}catch{}
    if(seq!==generation)return;
    const flag=b=>b==null?t("Sin confirmar","Unknown"):b?t("Activo","On"):t("Desactivado","Off");
    const rows=[
      [t("En tu PC","On your PC"),t("Los ajustes detectados, las mediciones de FPS, el hardware y las copias se guardan en el equipo. Revisa el diagnóstico antes de compartirlo.","Detected settings, FPS readings, hardware data and backups stay on your PC. Review any diagnostics before sharing.")],
      [t("Permisos y cambios","Permissions and changes"),t("El instalador registra un servicio que arranca con Windows para sensores, FPS y refrigeración compatible. En Juegos → Configurar revisa el historial y restaura los cambios de NEXUS.","Setup registers a service that starts with Windows for sensors, FPS and supported cooling controls. In Games → Configure review your history and restore NEXUS changes.")],
      [t("Estadísticas","Usage statistics")+" · "+flag(usage),t("Con permiso, Cloudflare recibe un ID aleatorio, edición, versión, instalación, actividad cada cinco minutos e interacciones de uso. Puedes desactivarlo en Ajustes → Privacidad.","With consent Cloudflare receives a random ID, edition, version, setup, activity every five minutes and usage events. Disable this in Settings → Privacy.")],
      [t("Actualizaciones","Update checks")+" · "+flag(updates),t("GitHub proporciona las versiones y la información de compatibilidad. También se pueden solicitar portadas a servicios de juegos. Desactivar estadísticas no desactiva esas conexiones.","GitHub provides releases and compatibility data. Game services may supply covers. Turning usage statistics off does not disable these connections.")],
      [t("Chat y encuesta","Chat and poll"),t("La sala usa un ID aleatorio distinto del voto. Se guardan mensajes hasta 7 días y votos hasta 90 días. El servidor recibe tu IP al conectar. Puedes borrar tus mensajes en la sala.","Chat and votes use different random IDs. Messages are retained for up to 7 days and votes for up to 90 days. The server sees your IP on connection. Delete your own messages in the room.")],
      [t("Código disponible para revisión","Source available for review"),status.published?t("Puedes leer el código de esta versión y consultar los permisos de la licencia de revisión.","Read the code for this release and review the source inspection terms."):t("Versión de prueba local. La apertura del acceso para revisión está pendiente. Las bibliotecas externas conservan sus licencias.","Local preview. Access for review is pending. Third-party libraries retain their licenses.")]
    ];
    const body=get("body");body.className="nc-trans";body.replaceChildren();
    for(const [title,desc] of rows){
      const card=document.createElement("article");card.className="nc-card";
      const heading=document.createElement("h3");heading.textContent=title;
      const text=document.createElement("p");text.textContent=desc;card.append(heading,text);body.append(card);
    }
    if(status.published)body.lastChild.append(btn(t("Revisar el código en GitHub ↗","Review source on GitHub ↗"),()=>bridge.open_link("https://github.com/Haitianleo/nexus-beta/tree/v0.60.0-beta/source/0.60.0")));
    body.firstChild.append(btn(t("Ver mis juegos","View my games"),()=>setView("games")));
    body.children[2].append(btn(t("Abrir ajustes","Open settings"),()=>setView("security")));
  }
  async function render(next="room"){
    navigate();const seq=generation;tab=next;
    status=await call("status");
    if(seq!==generation||state.view!=="community")return;
    const view=document.getElementById("view");
    view.innerHTML=`<div id="nc-main" data-no-i18n><div class="nc-tabs" id="nc-tabs"></div><div id="nc-body"></div></div>`;
    for(const [k,title] of [["room",t("Chat general","General chat")],["profiles",t("Perfiles","Profiles")],["privacy",t("Transparencia","Transparency")]]){
      const item=btn(title,()=>{if(k!==tab)render(k);},k===tab?"on":"");
      item.setAttribute("aria-pressed",k===tab);get("tabs").append(item);
    }
    const chip=document.createElement("span");chip.className="nc-label";
    chip.textContent=status.local?t("PRUEBA LOCAL","LOCAL PREVIEW"):t("SALA COMPARTIDA","SHARED ROOM");get("tabs").append(chip);
    if(tab==="room")roomPage(seq);else if(tab==="profiles")profiles(seq);else privacy(seq);
  }
  return {render,navigate};
})();


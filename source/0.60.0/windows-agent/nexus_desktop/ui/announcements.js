"use strict";
const NXNews=(()=>{
  const t=(es,en)=>window.NEXUS_LANG==="en"?en:es;
  const icon=name=>`<div class="glyph"><svg viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${({
    code:"M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
    chat:"M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10l-6 3v-3q-2 0-2-2V6q0-2 3-2ZM7 9h9m-9 4h5",
    privacy:"m12 2 8 3v6q0 7-8 11-8-4-8-11V5ZM8 12l3 3 5-6",
    heart:"M12 21 3 12C-3 5 7-2 12 6 17-2 27 5 21 12Z"
  })[name]}"/></svg></div>`;
  const row=(symbol,title,caption)=>`<div class="row60">${icon(symbol)}<div><b>${title}</b><p>${caption}</p></div></div>`;
  let active=false,info={};
  async function pay(provider){
    let ok=false;
    try{ok=await window.pywebview.api.donate(provider);}catch{}
    if(!ok)toast(t("No se pudo abrir el enlace de apoyo.","Could not open the support link."),true);
    return ok;
  }
  function choices(donation=false){
    return donation?`<div class="choices"><button data-give="kofi">Ko-fi ↗</button>${info.paypal?'<button data-give="paypal">PayPal ↗</button>':''}</div>`:
      `<div class="choices"><button data-answer="yes">${t('Sí, me alegra','Yes, I am')}</button><button data-answer="no">No</button></div>`;
  }
  function present(kind="A", preview=false){
    if(active||document.querySelector("dialog[open]")||!document.querySelector("#modal")?.classList.contains("hidden"))return false;
    const isGive=kind==="D", compact=kind==="B";
    const dialog=document.createElement("dialog");
    dialog.id="nx60dialog";dialog.setAttribute("aria-labelledby","nx60-title");dialog.setAttribute("data-no-i18n","");
    dialog.className=isGive?"tight give":compact?"tight":"";
    const question=t("¿Te alegra que ahora puedas revisar el código de NEXUS?","Are you happy you can now review the NEXUS source code?");
    const tag=`<div class="tag">NEXUS <span>0.60.0</span>${preview?t(" · VISTA PREVIA"," · PREVIEW"):""}</div>`;
    const later=`<button class="later" data-answer="skip">${t("Ahora no","Not now")}</button>`;
    const privacy=t("Voto opcional, separado de tu alias y de las estadísticas de uso.","Optional vote, separate from your nickname and usage statistics.");
    const note=preview?t("Vista previa de Dev. Los votos de prueba no cuentan para el público.","Dev preview. Test votes are not part of the public poll."):privacy;
    let html="";
    if(isGive){
      html=`${icon("heart")}<h2 id="nx60-title">${t("¿Te está ayudando NEXUS?","Is NEXUS helping you?")}</h2>
       <p>${t("Si te ha servido para jugar mejor, puedes ayudarme a seguir desarrollándolo y probar más juegos. Gracias por estar aquí.","If it’s helped you enjoy your games, you can help me keep building NEXUS and testing more games. Thanks for being here.")}</p>
       ${choices(true)}${later}<button class="unsub" data-answer="never">${t("No volver a recordármelo","Don’t remind me again")}</button>`;
    }else if(compact){
      html=`${icon("code")}${tag}<h2 id="nx60-title">${question}</h2>
        <p>${t("El código está disponible para consulta. Puedes ver cómo se detectan los ajustes de tus juegos y qué datos se envían.","The code is available for inspection. See how NEXUS finds your game settings and what data it sends.")}</p>
        ${choices()}${later}<div class="fine">${note}</div>`;
    }else{
      html=`${tag}<h2 id="nx60-title">${t("Novedades de NEXUS","What’s new in NEXUS")}</h2>
        ${row("code",t("Código disponible para revisión","Source available for review"),t("Consulta cómo se leen y modifican los ajustes de tus juegos.","See how your game settings are read and changed."))}
        ${row("chat",t("Chat de la comunidad","Community chat"),t("Entra con un alias y comparte tus ajustes con otros jugadores.","Join with a nickname and share settings with other players."))}
        ${row("privacy",t("Centro de transparencia","Transparency center"),t("Revisa los permisos y qué información sale de tu PC.","Review permissions and what information leaves your PC."))}
        <details class="all60"><summary>${t("Ver más cambios","More changes")}</summary>
        <p>${t("Compara el coste en FPS y el impacto visual de los ajustes con las fichas de 185 juegos. En el chat puedes borrar tus mensajes, bloquear y reportar. Ko-fi y PayPal están en la barra lateral.","Compare the estimated FPS and visual impact of settings in 185 game profiles. In chat, delete your own messages, block and report. Ko-fi and PayPal are in the sidebar.")}</p>
        </details><div class="prompt"><h3>${question}</h3>${choices()}<div class="fine">${note}</div>${later}</div>`;
    }
    dialog.innerHTML=`<button class="x" aria-label="${t("Cerrar","Close")}" data-answer="skip">×</button>${html}<div class="err" role="status"></div>`;
    active=true;
    document.body.append(dialog);
    dialog.addEventListener("close",()=>{active=false;dialog.remove();});
    let busy=false;
    async function finish(answer){
      if(busy)return;busy=true;
      const reply=await window.pywebview.api.announcement_reply(isGive?"donation":"news",answer).catch(()=>null);
      if(!reply?.ok&&answer!=="skip"){
        dialog.querySelector(".err").textContent=t("No se pudo guardar tu respuesta. Puedes intentarlo de nuevo.","Could not save your response. You can try again.");
        busy=false;return;
      }
      dialog.close();
      if(["yes","no"].includes(answer))toast(preview?t("Respuesta de prueba guardada en este PC.","Test answer saved on this PC."):t("Gracias por tu opinión.","Thanks for your feedback."));
    }
    dialog.oncancel=e=>{e.preventDefault();finish("skip");};
    dialog.querySelectorAll("[data-answer]").forEach(b=>b.onclick=()=>finish(b.dataset.answer));
    dialog.querySelectorAll("[data-give]").forEach(b=>b.onclick=async()=>{if(await pay(b.dataset.give))finish("support");});
    dialog.showModal();
    return true;
  }
  function side(){
    if(document.getElementById("nx60-side"))return;
    const card=document.createElement("div");
    card.id="nx60-side";card.setAttribute("data-no-i18n","");
    card.innerHTML=`<button class="news60">${t("Novedades","What’s new")} · 0.60</button><strong>${t("Apoyar NEXUS","Support NEXUS")}</strong>
      <div class="choices"><button data-give="kofi"><span>♥</span>Ko-fi</button>${info.paypal?'<button data-give="paypal"><span>P</span>PayPal</button>':''}</div>`;
    document.querySelector(".agent-state").before(card);
    card.querySelector(".news60").onclick=manualNews;
    card.querySelectorAll("[data-give]").forEach(b=>b.onclick=()=>pay(b.dataset.give));
  }
  let stopPending=()=>{}, checking=false;
  function manualNews(){
    if(present(info.variant||"A",info.preview))stopPending();
  }
  async function start(){
    try{info=await window.pywebview.api.announcement_status();}catch{return;}
    side();
    if(!info.news&&!info.donation)return;
    const news=!!info.news;
    let waiting=true,timer=null,initial=null;
    const ready=()=>waiting&&!active&&!document.hidden&&!document.querySelector("dialog[open]")&&
      $("#modal")?.classList.contains("hidden")&&(news||(document.hasFocus()&&state.view==="dashboard"));
    const show=async()=>{
      if(checking||!ready())return;
      checking=true;
      try{
        if(await gameActivity()!==false||!ready())return;
        if(!present(news?"A":"D",info.preview))return;
        stopPending();
        // Mark news only on an explicit dismissal or vote. The user might close
        // the window before reading. Support reminders are limited on display.
        if(!news)await window.pywebview.api.announcement_seen("donation");
      }catch{}finally{checking=false;}
    };
    stopPending=()=>{
      waiting=false;clearTimeout(initial);clearInterval(timer);
      window.removeEventListener("focus",show);
      document.removeEventListener("visibilitychange",show);
    };
    timer=setInterval(show,news?4000:15000);
    initial=setTimeout(show,news?200:9500);
    if(news){
      window.addEventListener("focus",show);
      document.addEventListener("visibilitychange",show);
    }
  }
  return {present,start,get active(){return active;}};
})();

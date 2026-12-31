const day=86400;
const reply=(result={},status=200)=>Response.json(result,{status,headers:{"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'"}});
const now=()=>Math.floor(Date.now()/1000);
async function digest(text){
 const bytes=new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text)));
 return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
}
async function budget(req,env,kind,limit,seconds){
 const edge=kind==='read'?env.READS:env.WRITES;
 const ip=req.headers.get("CF-Connecting-IP")||'local';
 if(edge&&!(await edge.limit({key:ip})).success)return false;
 if(kind==='read')return true;
 const stamp=now(), epoch=Math.floor(stamp/seconds);
 if(!env.RATE_SEED)return false;
 const bucket=await digest(env.RATE_SEED+":"+ip+":"+kind+":"+epoch);
 const spent=await env.DB.prepare('INSERT INTO rate VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET n=n+1 WHERE n<? RETURNING n').bind(bucket,stamp+seconds,limit).first();
 return !!spent;
}
async function handle(req,env){
 const url=new URL(req.url);
 const path=url.pathname,method=req.method;
 if(url.search||req.headers.has('Origin'))return reply({},403);
 if(method==='GET'&&path==='/health')return reply({service:'nexus-community',api:1});
 if(!['GET','POST','DELETE'].includes(method))return reply({},405);
 const stamp=now(), db=env.DB;
 if(method==='GET'&&path==='/v1/results'){
   if(!await budget(req,env,'read'))return reply({},429);
   const rows=await db.prepare("SELECT answer,count(*) AS total FROM votes WHERE created>? GROUP BY answer").bind(stamp-90*day).all();
   const totals={yes:0,no:0};for(const row of rows.results)totals[row.answer]=row.total;return reply(totals);
 }
 const header=req.headers.get('Authorization')||'';
 if(!/^Bearer [a-f0-9]{64}$/.test(header))return reply({},401);
 const actor=await digest((path==='/v1/vote'?'poll':'chat')+header);
 if(method==='GET'&&path==='/v1/room'){
   if(!await budget(req,env,'read'))return reply({},429);
   const rows=await db.prepare("SELECT id,alias,body as text,substr(actor,1,12) as tag, actor=? as mine,created as time FROM messages WHERE created>? ORDER BY id DESC LIMIT 60").bind(actor,stamp-7*day).all();
   return reply({messages:rows.results.reverse().map(m=>({...m,mine:!!m.mine}))});
 }
 if(!await budget(req,env,'write',24,60))return reply({},429);
 const del=path.match(/^\/v1\/room\/([1-9]\d{0,14})$/);
 if(del&&method==='DELETE'){
   const row=await db.prepare('DELETE FROM messages WHERE id=? AND actor=? RETURNING id').bind(Number(del[1]),actor).first();
   return row?reply({ok:true}):reply({},404);
 }
 if(method!=='POST')return reply({},404);
 if(!req.headers.get('content-type')?.startsWith('application/json'))return reply({},415);
 const size=Number(req.headers.get('content-length')||-1);
 if(!Number.isSafeInteger(size)||size<1||size>4096)return reply({},413);
 let val;
 try{val=await req.json();}catch{return reply({},400);}
 if(!val||Array.isArray(val)||typeof val!=='object')return reply({},422);
 const keys=Object.keys(val).sort().join(',');
 if(path==='/v1/vote'){
   if(keys!=='answer'||!['yes','no'].includes(val.answer))return reply({},422);
   if(!await budget(req,env,'vote',8,3600))return reply({},429);
   await db.prepare("INSERT OR IGNORE INTO votes VALUES(?,?,?)").bind(actor,val.answer,stamp).run();
   const row=await db.prepare("SELECT answer FROM votes WHERE voter=?").bind(actor).first();
   return reply({ok:true,answer:row.answer});
 }
 const flag=path.match(/^\/v1\/report\/([1-9]\d{0,14})$/);
 if(flag){
   if(keys)return reply({},422);
   const id=Number(flag[1]);
   await db.prepare("INSERT OR IGNORE INTO reports SELECT id,?,? FROM messages WHERE id=? AND actor<>? AND created>?").bind(actor,stamp,id,actor,stamp-7*day).run();
   return reply({ok:true});
 }
 if(path!=='/v1/room')return reply({},404);
 if(keys!=='alias,nonce,text'||typeof val.text!=='string'||typeof val.alias!=='string'||typeof val.nonce!=='string'||!/^[a-f0-9]{32}$/.test(val.nonce))return reply({},422);
 const name=val.alias.normalize('NFC').trim(), text=val.text.normalize('NFC').trim();
 if(!/^[\p{L}\p{N}_-]{2,22}$/u.test(name)||/admin|moderator|moderador|nexus|support|soporte/i.test(name)||!text||[...text].length>360||/\p{C}/u.test(text))return reply({},422);
 const existing=await db.prepare("SELECT id FROM messages WHERE actor=? AND nonce=?").bind(actor,val.nonce).first();
 if(existing)return reply({id:existing.id});
 if(await db.prepare("SELECT 1 FROM banned WHERE actor=? AND until_ts>?").bind(actor,stamp).first())return reply({},403);
 const row=await db.prepare("INSERT OR IGNORE INTO messages(actor,alias,body,nonce,created) SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT id FROM messages WHERE actor=? AND created>?) RETURNING id").bind(actor,name,text,val.nonce,stamp,actor,stamp-3).first();
 return row?reply({id:row.id}):reply({},429);
}
export default {
 async fetch(req,env){try{return await handle(req,env);}catch{return reply({},503);}},
 async scheduled(event,env){
   const stamp=now();
   await env.DB.batch([
      env.DB.prepare("DELETE FROM messages WHERE created<=?").bind(stamp-7*day),
      env.DB.prepare("DELETE FROM votes WHERE created<=?").bind(stamp-90*day),
      env.DB.prepare("DELETE FROM banned WHERE until_ts<=?").bind(stamp),
      env.DB.prepare("DELETE FROM rate WHERE expires<=?").bind(stamp)
   ]);
 }
};

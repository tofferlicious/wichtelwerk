'use strict';
// Demo-only API: disposable state; requests never fall through to the network.
(() => {
const future=()=>new Date(Date.now()+30*86400000).toISOString().slice(0,10);
function seed(){
 const names=['Alice','Bob','Cara','Dani','Emil'],accounts={1:{id:1,email:'owner@example.invalid',name:'Organisation',language:'de'}};
 const adults=names.map((name,i)=>{accounts[i+2]={id:i+2,email:name.toLowerCase()+'@example.invalid',name,language:'de'};return {id:i+1,name,email:accounts[i+2].email,user_id:i+2,gives:true,receives:false,wishes:'',managers:[]}});
 const children=Array.from({length:6},(_,i)=>({id:i+6,name:'Kind '+(i+1),email:'',user_id:null,gives:false,receives:true,wishes:'Beispielwunsch '+(i+1),managers:[Math.floor(i/2)+1]}));
 return {current:1,nextEvent:2,nextPerson:12,accounts,events:[{id:'demo-flex',owner:1,title:'Beispiel: 5 Schenkende, 6 Kinder',date:future(),budget:'25 €',invitation:'Nur Beispieldaten',retention:24,expires:null,drawn:null,people:[...adults,...children],exclusions:[],assignments:[],mail:[]}],mailbox:[],tokens:new Map()};
}
let state=seed();
const json=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}});
const lang=()=>window.WWI18N?.language||'de',label=(de,en)=>lang()==='en'?en:de;
const fail=(de,en,status=400)=>{throw {message:label(de,en),status}};
function text(value,max,required=false){if(typeof value!=='string'||value.length>max||required&&!value.trim())fail('Ungültiges Feld.','Invalid field.');return value.trim()}
function email(value){if(typeof value!=='string')fail('Ungültige E-Mail-Adresse.','Invalid email address.');value=value.trim().toLowerCase();if(value.length>254||!/^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(value))fail('Ungültige E-Mail-Adresse.','Invalid email address.');return value}
function shuffle(values){for(let i=values.length-1;i>0;i--){const limit=Math.floor(4294967296/(i+1))*(i+1),buffer=new Uint32Array(1);do{crypto.getRandomValues(buffer)}while(buffer[0]>=limit);const j=buffer[0]%(i+1);[values[i],values[j]]=[values[j],values[i]]}return values}
function solve(event){
 const g=shuffle(event.people.filter(p=>p.gives)),r=shuffle(event.people.filter(p=>p.receives));if(!g.length||!r.length)return null;
 const source=0,sink=g.length+r.length+1,ss=sink+1,tt=sink+2,graph=Array.from({length:tt+1},()=>[]),demand=Array(tt+1).fill(0),edges=[];
 const add=(a,b,c)=>{const forward={to:b,cap:c},reverse={to:a,cap:0};forward.reverse=reverse;reverse.reverse=forward;graph[a].push(forward);graph[b].push(reverse);return forward};
 const bounded=(a,b,low,high)=>{demand[a]-=low;demand[b]+=low;return add(a,b,high-low)};
 const q=Math.floor(r.length/g.length),hi=Math.ceil(r.length/g.length),blocked=new Set((event.exclusions||[]).map(([a,b])=>a+':'+b));
 g.forEach((giver,i)=>{bounded(source,i+1,q,hi);const choices=shuffle(r.map((recipient,j)=>({recipient,node:g.length+j+1})));for(const {recipient,node} of choices)if(giver.id!==recipient.id&&!recipient.managers.includes(giver.id)&&!blocked.has(giver.id+':'+recipient.id)){const edge=bounded(i+1,node,0,1);edges.push({giver:giver.id,receiver:recipient.id,edge})}});
 r.forEach((_,i)=>bounded(g.length+i+1,sink,1,1));bounded(sink,source,0,r.length);
 let required=0;demand.forEach((value,node)=>{if(node>sink)return;if(value>0){add(ss,node,value);required+=value}else if(value<0)add(node,tt,-value)});
 let total=0;
 while(true){
  const level=Array(graph.length).fill(-1),queue=[ss];level[ss]=0;
  for(let k=0;k<queue.length;k++)for(const edge of graph[queue[k]])if(edge.cap&&level[edge.to]<0){level[edge.to]=level[queue[k]]+1;queue.push(edge.to)}
  if(level[tt]<0)break;
  const cursor=Array(graph.length).fill(0);
  function send(node,amount){if(node===tt)return amount;while(cursor[node]<graph[node].length){const edge=graph[node][cursor[node]];if(edge.cap&&level[edge.to]===level[node]+1){const pushed=send(edge.to,Math.min(amount,edge.cap));if(pushed){edge.cap-=pushed;edge.reverse.cap+=pushed;return pushed}}cursor[node]++}return 0}
  let pushed;while((pushed=send(ss,1000000000)))total+=pushed;
 }
 return total===required?edges.filter(e=>e.edge.reverse.cap).map(({giver,receiver})=>({giver,receiver})):null;
}
function validate(payload){
 const title=text(payload.title,100,true),day=text(payload.date,10,true),date=new Date(day+'T12:00:00Z'),today=new Date();
 if(!/^\d{4}-\d{2}-\d{2}$/.test(day)||!Number.isFinite(date.getTime())||date.toISOString().slice(0,10)!==day||day<today.toISOString().slice(0,10)||date.getUTCFullYear()>today.getUTCFullYear()+10)fail('Ungültiges Datum.','Invalid date.');
 const retention=payload.retention??24;if(!Number.isInteger(retention)||![0,6,12,24,60].includes(retention))fail('Ungültige Aufbewahrung.','Invalid retention.');
 if(!Array.isArray(payload.people)||payload.people.length<1||payload.people.length>100)fail('Bitte 1 bis 100 Personen angeben.','Enter 1 to 100 people.');
 const names=new Set(),emails=new Set(),people=payload.people.map((p,i)=>{
  if(!p||typeof p!=='object')fail('Ungültige Person.','Invalid person.');
  const name=text(p.name,100,true).normalize('NFC'),key=name.toLowerCase().replace(/ß/g,'ss');if(names.has(key))fail('Namen müssen eindeutig sein.','Names must be unique.');names.add(key);
  if(typeof p.gives!=='boolean'||typeof p.receives!=='boolean'||!p.gives&&!p.receives)fail('Bitte Rollen wählen.','Choose roles.');
  if(p.email!==undefined&&typeof p.email!=='string')fail('Ungültige E-Mail-Adresse.','Invalid email address.');const address=p.email?email(p.email):'';
  if(address&&emails.has(address))fail('E-Mail-Adressen müssen eindeutig sein.','Email addresses must be unique.');if(address)emails.add(address);
  if(p.gives&&!address)fail('Schenkende Personen brauchen eine E-Mail-Adresse.','Givers need an email address.');
  const managers=p.managers??[];if(!Array.isArray(managers)||managers.some(m=>!Number.isInteger(m))||new Set(managers).size!==managers.length)fail('Ungültige Betreuung.','Invalid managers.');
  return {id:i,name,email:address,gives:p.gives,receives:p.receives,managers,wishes:''};
 });
 for(const p of people){if(p.managers.some(i=>i<0||i>=people.length||i===p.id||!people[i].email))fail('Ungültige Betreuung.','Invalid managers.');if(p.receives&&!p.email&&!p.managers.length)fail('Empfangende Personen brauchen einen Zugang oder Betreuung.','Recipients need an account or manager.');}
 const exclusions=payload.exclusions??[];if(!Array.isArray(exclusions)||exclusions.length>10000||exclusions.some(pair=>!Array.isArray(pair)||pair.length!==2||pair.some(i=>!Number.isInteger(i)||i<0||i>=people.length)||pair[0]===pair[1]))fail('Ungültige Ausschlüsse.','Invalid exclusions.');
 if(!solve({people,exclusions}))fail('Keine ausgewogene Geschenkverteilung möglich. Rollen, Betreuung und Ausschlüsse prüfen.','No balanced allocation is possible. Check roles, managers and exclusions.',409);
 return {title,date:day,budget:text(payload.budget??'',50),invitation:text(payload.invitation??'',3000),retention,people,exclusions};
}
function accountFor(address,name){let account=Object.values(state.accounts).find(a=>a.email===address);if(!account){const id=Math.max(...Object.keys(state.accounts).map(Number))+1;account=state.accounts[id]={id,email:address,name,language:lang()}}return account}
function round(id,owner=false){const e=state.events.find(e=>e.id===id);if(!e||(e.owner!==state.current&&(owner||!e.people.some(p=>p.user_id===state.current))))fail('Runde nicht gefunden.','Round not found.',404);return e}
function view(e){
 const member=e.people.find(p=>p.user_id===state.current),organizer=e.owner===state.current;
 return {id:e.id,title:e.title,date:e.date,budget:e.budget,invitation:e.invitation,retention:e.retention,expires:e.expires,drawn:e.drawn,organizer,member_name:member?.name||null,gives:!!member?.gives,
  wishes:e.people.filter(p=>p.receives&&(p.user_id===state.current||p.managers.some(id=>e.people.find(m=>m.id===id)?.user_id===state.current))).map(p=>({id:p.id,name:p.name,wishes:p.wishes})),
  assignments:e.drawn&&member?.gives?e.assignments.filter(a=>a.giver===member.id).map(a=>{const p=e.people.find(p=>p.id===a.receiver);return {recipient:{id:p.id,name:p.name,wishes:p.wishes}}}):[],
  ...(organizer?{people:e.people.map(({id,name,email,user_id,gives,receives,wishes})=>({id,name,email,user_id,gives,receives,wishes_filled:!!wishes.trim()})),mail:e.mail.map(m=>({...m}))}:{})};
}
function mail(e,uid,kind){const token='demo-'+crypto.randomUUID();state.tokens.set(token,uid);state.mailbox.push({kind,to:state.accounts[uid].email,token});return {user_id:uid,kind,status:'submitted',attempts:1,mailed:Math.floor(Date.now()/1000)}}
window.fetch=async(input,options={})=>{
 try{
  const path=new URL(input,location.href).pathname,method=(options.method||'GET').toUpperCase(),payload=options.body?JSON.parse(options.body):{};
  if(!path.startsWith('/api/'))return json({error:'Demo blocks unknown requests.'},418);
  if(path==='/api/me')return json({user:state.accounts[state.current]||null,csrf:'demo-only',can_create_events:state.current===1});
  if(path==='/api/language'){if(state.accounts[state.current])state.accounts[state.current].language=payload.language;return json({ok:true})}
  if(path==='/api/login'){const address=email(payload.email),account=accountFor(address,address.split('@')[0]),token='demo-'+crypto.randomUUID();state.tokens.set(token,account.id);state.mailbox.push({kind:'login',to:address,token});return json({message:label('Demo: Anmeldelink im Testpostfach, keine echte E-Mail.','Demo: sign-in link in the test mailbox, no real email.')})}
  if(path==='/api/auth'){if(!state.tokens.has(payload.token))fail('Ungültiger oder bereits verwendeter Link.','Invalid or already used link.');state.current=state.tokens.get(payload.token);state.tokens.delete(payload.token);return json({ok:true})}
  if(path==='/api/logout'){state.current=null;return json({ok:true})}
  if(!state.current)fail('Bitte anmelden.','Please sign in.',401);
  if(path==='/api/flex/events'&&method==='GET')return json({events:state.events.filter(e=>e.owner===state.current||e.people.some(p=>p.user_id===state.current)).map(e=>({id:e.id,title:e.title,date:e.date,drawn:e.drawn,owner:e.owner}))});
  if(path==='/api/flex/events'&&method==='POST'){
   if(state.current!==1)fail('Nur die Organisation erstellt Runden.','Only the organizer creates rounds.',403);
   if(state.events.filter(e=>e.owner===state.current).length>=30)fail('Maximal 30 Runden.','At most 30 rounds.');
   const valid=validate(payload),ids=valid.people.map(()=>state.nextPerson++);
   const people=valid.people.map((p,i)=>({...p,id:ids[i],user_id:p.email?accountFor(p.email,p.name).id:null,managers:p.managers.map(j=>ids[j])}));
   const e={...valid,id:'demo-'+state.nextEvent++,owner:state.current,people,exclusions:valid.exclusions.map(([a,b])=>[ids[a],ids[b]]),expires:null,drawn:null,assignments:[],mail:[]};state.events.push(e);return json({id:e.id});
  }
  const match=path.match(/^\/api\/flex\/events\/([^/]+)(?:\/(wishes|invite|draw|retry-mail|delete))?$/);
  if(match){const action=match[2],e=round(decodeURIComponent(match[1]),['invite','draw','retry-mail','delete'].includes(action));
   if(!action&&method==='GET')return json(view(e));if(method!=='POST')return json({error:'Method not allowed'},405);
   if(action==='wishes'){const p=e.people.find(p=>p.id===payload.person);if(!p?.receives||!(p.user_id===state.current||p.managers.some(id=>e.people.find(m=>m.id===id)?.user_id===state.current)))fail('Wunschzettel nicht gefunden.','Wish list not found.',403);p.wishes=text(payload.wishes??'',5000);return json({ok:true})}
   if(['invite','draw','retry-mail'].includes(action)&&payload.confirmed!==true)fail('Bitte bestätigen.','Please confirm.');
   if(action==='invite'){if(e.drawn)fail('Bereits ausgelost.','Already drawn.',409);let queued=0;for(const uid of new Set(e.people.map(p=>p.user_id).filter(Boolean))){const job=e.mail.find(m=>m.user_id===uid&&m.kind==='invite');if(!job||job.status==='failed'){const next=mail(e,uid,'invite');if(job)Object.assign(job,next);else e.mail.push(next);queued++}}return json({queued})}
   if(action==='draw'){if(e.drawn)fail('Bereits ausgelost.','Already drawn.',409);const assignments=solve(e);if(!assignments)fail('Keine ausgewogene Geschenkverteilung möglich.','No balanced allocation is possible.',409);e.assignments=assignments;e.drawn=Math.floor(Date.now()/1000);for(const uid of new Set(e.people.map(p=>p.user_id).filter(Boolean)))e.mail.push(mail(e,uid,'draw'));return json({ok:true})}
   if(action==='retry-mail'){const jobs=e.mail.filter(m=>m.kind==='draw'&&m.status==='failed');if(!jobs.length)fail('Keine fehlgeschlagenen Auslosungsmails.','No failed draw messages.',409);jobs.forEach(m=>Object.assign(m,mail(e,m.user_id,'draw')));return json({queued:jobs.length})}
   if(action==='delete'){if(!['DELETE','LÖSCHEN'].includes(payload.confirm))fail('Löschen bestätigen.','Confirm deletion.');state.events=state.events.filter(item=>item!==e);return json({ok:true})}
  }
  return json({error:'Demo blocks unknown API calls.'},404);
 }catch(error){return json({error:error.message||'Demo error'},error.status||400)}
};
function banner(){
 const node=document.createElement('aside');node.id='demo-banner';node.className='card soft demo-tools';
 node.innerHTML='<p data-demo-description></p><div class="actions"><button data-demo-user="1" class="secondary small">Demo: Organisation</button><button data-demo-user="2" class="secondary small">Demo: Alice</button><button data-demo-user="3" class="secondary small">Demo: Bob</button><button data-demo-reset class="danger small">Demo zurücksetzen</button></div><label><span data-demo-role-label></span><select data-demo-account></select></label><button data-demo-example class="secondary small" hidden>5/6-Beispiel eintragen</button><details><summary data-demo-mail-title></summary><div id="demo-mail"></div></details>';
 document.querySelector('.site-header').after(node);
 function update(){
  node.querySelector('[data-demo-description]').textContent=label('Testversion – nur Beispieldaten, keine echten Mails; beim Neuladen zurückgesetzt. Alle Demo-Konten sind hier umschaltbar.','Test version – fictional data, no real emails; reload resets everything. All demo accounts can be selected here.');
  node.querySelector('[data-demo-role-label]').textContent=label('Demo-Konto wechseln','Switch demo account');node.querySelector('[data-demo-mail-title]').textContent=label('Testpostfach – simulierte Mails','Test mailbox – simulated messages');
  const select=node.querySelector('select');select.replaceChildren();for(const account of Object.values(state.accounts)){const option=document.createElement('option');option.value=account.id;option.textContent=account.name+' · '+account.email;select.append(option)}select.value=state.current;
  node.querySelector('[data-demo-example]').hidden=!document.querySelector('[data-form=create]');
  const box=node.querySelector('#demo-mail');box.replaceChildren();for(const m of state.mailbox){const line=document.createElement('p'),link=document.createElement('a');line.append(`${m.kind==='invite'?label('Einladung','Invitation'):m.kind==='draw'?label('Ausgelost','Draw complete'):label('Anmeldung','Sign-in')}: ${m.to} · `);link.href='#token='+m.token;link.textContent=label('Anmeldelink öffnen','Open sign-in link');line.append(link);box.append(line)}
 }
 const allowDiscard=()=>!document.querySelector('[data-dirty]')||confirm(label('Ungespeicherte Eingaben verwerfen?','Discard unsaved changes?'));
 function switchAccount(id){if(!allowDiscard()){update();return}state.current=Number(id);location.hash='dashboard';window.dispatchEvent(new HashChangeEvent('hashchange'))}
 node.addEventListener('change',e=>{if(e.target.matches('[data-demo-account]'))switchAccount(e.target.value)});
 node.addEventListener('click',async e=>{
  const user=e.target.closest('[data-demo-user]');if(user)switchAccount(user.dataset.demoUser);
  if(e.target.closest('[data-demo-reset]')){if(!allowDiscard())return;state=seed();location.hash='';window.dispatchEvent(new HashChangeEvent('hashchange'))}
  if(e.target.closest('[data-demo-example]')){
   const form=document.querySelector('[data-form=create]');if(!form||!allowDiscard())return;
   while(form.querySelector('[data-action=remove-pair]'))form.querySelector('[data-action=remove-pair]').click();
   while(form.querySelectorAll('.person-row').length>2)form.querySelector('[data-action=remove-person]').click();
   const example=seed().events[0];for(let i=0;i<example.people.length;i++){
    if(i>=2){form.querySelector('[data-action=add-person]').click();await new Promise(resolve=>setTimeout(resolve,0))}const row=form.querySelectorAll('.person-row')[i],person=example.people[i];
    for(const name of ['name','email']){const field=row.querySelector(`[name=${name}]`);field.value=person[name];field.dispatchEvent(new Event('input',{bubbles:true}))}
    for(const name of ['gives','receives']){const field=row.querySelector(`[name=${name}]`);field.checked=person[name];field.dispatchEvent(new Event('input',{bubbles:true}))}
   }
   const rows=[...form.querySelectorAll('.person-row')];rows.forEach((row,i)=>{const keys=example.people[i].managers.map(id=>rows[id-1].querySelector('[data-person-name]').dataset.personName);for(const check of row.querySelectorAll('[name=manager]')){check.checked=keys.includes(check.value);check.dispatchEvent(new Event('input',{bubbles:true}))}});
   form.querySelector('[name=title]').value='Flex-Test: 5 / 6';form.querySelector('[name=invitation]').value='Nur Beispieldaten';form.querySelector('[name=budget]').value='25 €';
  }
 });
 new MutationObserver(update).observe(document.querySelector('#app'),{childList:true,subtree:true});window.addEventListener('ww:languagechange',update);update();
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',banner);else banner();
})();

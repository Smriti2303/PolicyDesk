const el=(id)=>document.getElementById(id);
let session=null,currentTab='home',chatOpen=false,activeRequest=null;
let recorder, recordingTimer;
async function call(url,opts={}){
 const headers={...(opts.headers||{})};if(session?.csrf && opts.method && opts.method!=='GET')headers['X-Demo-CSRF']=session.csrf;
 if(opts.body && !(opts.body instanceof FormData))headers['Content-Type']='application/json';
 const resp=await fetch(url,{...opts,headers,credentials:'same-origin'});
 const raw=await resp.text();let value;try{value=JSON.parse(raw)}catch{value={detail:raw.slice(0,180)}}
 if(!resp.ok)throw new Error(value.detail||`HTTP ${resp.status}`);return value;
}
const text=(value)=>document.createTextNode(String(value));
function tag(name,cls,content){const x=document.createElement(name);if(cls)x.className=cls;if(content!==undefined)x.append(text(content));return x}
function clear(node){node.replaceChildren()}
function showTab(tab){currentTab=tab;document.querySelectorAll('.view').forEach(x=>x.classList.toggle('hidden',x.id!==`view-${tab}`));document.querySelectorAll('nav .tab').forEach(x=>x.classList.toggle('active',x.dataset.tab===tab));if(tab==='policies'||tab==='content'||tab==='home')refreshPolicies();if(tab==='admin')renderAdmin()}
function toggleChat(force){chatOpen=force===undefined?!chatOpen:force;el('chatPanel').classList.toggle('hidden',!chatOpen);if(chatOpen)el('question').focus()}
async function init(){
 const previous=session?.user;
 session=await call('/api/session');el('loginScreen').classList.toggle('hidden',session.logged_in);el('appScreen').classList.toggle('hidden',!session.logged_in);
 el('cloudConsent').classList.toggle('hidden',!session.cloud);
 el('micBtn').classList.toggle('hidden',!session.voice);
 if(previous!==session.user){
  activeRequest?.abort();
  if(recorder?.state==='recording')recorder.stop();
  el('chatBody').replaceChildren(tag('div','bubble ai','Ask about a policy, allowance or workflow. You’ll get page-level evidence from the documents available to this demo account.'));
  el('consentCloud').checked=false;
  el('question').value='';
 }
 if(session.logged_in){el('signedName').textContent=session.name;el('adminTab').hidden=!session.is_admin;showTab('home');toggleChat(false)}
}
async function refreshPolicies(){
 try{
 const {policies}=await call('/api/policies');el('homeCount').textContent=policies.length;el('contentCount').textContent=`${policies.length} documents available to this account`;
 el('docSummary').textContent=`${policies.length} total · ${policies.filter(x=>x.status==='ready'||x.status==='searchable').length} searchable`;
 const list=el('policyList');clear(list);
 if(!policies.length)list.append(tag('div','empty','There are no policies assigned to this account yet. Use the chatbot upload tab to add PDFs for the demo.'));
 policies.forEach(doc=>{const row=tag('div','file-row');row.append(tag('div','file-icon','PDF'));
 const info=tag('div','file-info');info.append(tag('strong','',doc.name));info.append(tag('small','',`${doc.pages||0} ${doc.pages===1?'page':'pages'} · ${doc.chunk_count||0} ${doc.chunk_count===1?'chunk':'chunks'}${doc.error?' · '+doc.error:''}`));row.append(info);
 row.append(tag('span','status'+(doc.status==='failed'?' failed':''),doc.status));
 const a=tag('a','file-link','Open PDF');a.href=`/api/documents/${encodeURIComponent(doc.id)}/pdf`;a.target='_blank';a.rel='noopener';row.append(a);list.append(row)})
 }catch(e){el('policyList').replaceChildren(tag('div','empty',e.message))}
}
async function renderAdmin(){
 const area=el('adminDocs');clear(area);
 try{const {policies}=await call('/api/policies');if(!policies.length){area.append(tag('div','empty','No indexed PDFs yet. Upload PDFs through the chatbot icon.'));return}
 policies.forEach(doc=>{
 const item=tag('div','admin-box');item.append(tag('strong','',doc.name));item.append(tag('p','muted',`${doc.status} · ${doc.chunk_count} chunks`));const row=tag('div','grant-row');
 ['EMP001','EMP002','EMP003'].forEach(emp=>{
  const label=tag('label');const input=document.createElement('input');input.type='checkbox';input.checked=doc.employees.includes(emp);
  input.addEventListener('change',async()=>{try{await call('/api/admin/permission',{method:'POST',body:JSON.stringify({document_id:doc.id,employee:emp,enabled:input.checked})})}catch(e){alert(e.message);input.checked=!input.checked}});
  label.append(input,text(emp));row.append(label)
 });item.append(row);const remove=tag('button','danger','Delete document for all employees');remove.addEventListener('click',async()=>{
 if(!confirm('Delete this demo document and all its access grants?'))return;
 try{await call(`/api/admin/documents/${doc.id}`,{method:'DELETE'});renderAdmin()}catch(e){alert(e.message)}
 });item.append(remove);area.append(item)
 });
 }catch(e){area.append(tag('div','empty',e.message))}
}
// Render AI Markdown as readable HTML without interpreting raw HTML from PDFs.
function inlineFormatted(value){
 const out=document.createDocumentFragment();const pattern=/(\*\*[^*\n]+\*\*|\[S\d+\]|`[^`\n]+`)/g;
 let start=0,m;
 while((m=pattern.exec(value))){
  if(m.index>start)out.append(text(value.slice(start,m.index)));
  const token=m[0];
  out.append(token.startsWith('**')?tag('strong','',token.slice(2,-2)):token.startsWith('`')?tag('code','',token.slice(1,-1)):tag('span','source-ref',token));
  start=pattern.lastIndex;
 }
 if(start<value.length)out.append(text(value.slice(start)));
 return out;
}
function renderAnswer(markdown){
 const root=tag('div','formatted-answer'),lines=String(markdown).replace(/\r/g,'').split('\n');let i=0;
 const parseRow=(s)=>s.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(x=>x.trim());
 while(i<lines.length){
  const line=lines[i].trim();if(!line){i++;continue}
  const heading=line.match(/^(#{1,4})\s+(.+)$/);
  if(heading){const h=tag(heading[1].length<=2?'h3':'h4');h.append(inlineFormatted(heading[2]));root.append(h);i++;continue}
  if(line.includes('|') && i+1<lines.length && /^\|?[\s|:-]+\|?$/.test(lines[i+1].trim()) && lines[i+1].includes('-')){
   const table=tag('table'),thead=tag('thead'),tr=tag('tr');
   parseRow(line).forEach(v=>{const th=tag('th');th.append(inlineFormatted(v));tr.append(th)});
   thead.append(tr);table.append(thead);i+=2;const tbody=tag('tbody');
   while(i<lines.length && lines[i].trim().includes('|')){const row=tag('tr');parseRow(lines[i++]).forEach(v=>{const cell=tag('td');cell.append(inlineFormatted(v));row.append(cell)});tbody.append(row)}
   table.append(tbody);const wrap=tag('div','table-scroll');wrap.append(table);root.append(wrap);continue;
  }
  if(/^([-*]\s+|\d+\.\s+)/.test(line)){
   const numbered=/^\d+\.\s+/.test(line),list=tag(numbered?'ol':'ul');
   while(i<lines.length && (numbered?/^\s*\d+\.\s+/:/^\s*[-*]\s+/).test(lines[i])){
    const li=tag('li');li.append(inlineFormatted(lines[i++].replace(/^\s*(?:[-*]|\d+\.)\s+/,'')));list.append(li)}
   root.append(list);continue;
  }
  const parts=[];
  while(i<lines.length && lines[i].trim() && !/^(#{1,4}\s+|[-*]\s+|\d+\.\s+)/.test(lines[i].trim())){
   if(parts.length && lines[i].includes('|') && i+1<lines.length && /^\|?[\s|:-]+\|?$/.test(lines[i+1].trim()))break;
   parts.push(lines[i++].trim());
  }
  if(parts.length){const p=tag('p');p.append(inlineFormatted(parts.join(' ')));root.append(p)}else i++;
 }
 return root;
}

function chatMessage(role,message){let bubble=tag('div','bubble '+role,message);el('chatBody').append(bubble);el('chatBody').scrollTop=el('chatBody').scrollHeight;return bubble}
function setChatTab(tab){el('askPane').classList.toggle('hidden',tab!=='ask');el('uploadPane').classList.toggle('hidden',tab!=='upload');el('askTab').classList.toggle('active',tab==='ask');el('uploadTab').classList.toggle('active',tab==='upload')}
function showSources(data){
 const area=tag('div');
 area.append(tag('div','hint',`${data.mode === 'offline evidence' ? 'Local evidence · ' : ''}${data.sources.length} permitted ${data.sources.length===1?'source':'sources'}`));
 for(const source of data.sources){
  const details=tag('details','source');
  details.append(tag('summary','',`[${source.label}] ${source.document} · Page ${source.page}`),tag('p','',source.excerpt));
  const link=tag('a','','Open cited PDF');
  link.href=`/api/documents/${encodeURIComponent(source.document_id)}/pdf#page=${source.page}`;
  link.target='_blank';link.rel='noopener';details.append(link);area.append(details);
 }
 el('chatBody').append(area);
}

async function ask(){
 const question=el('question').value.trim();
 if(!question||activeRequest)return;
 const controller=new AbortController();activeRequest=controller;
 el('askBtn').disabled=true;
 chatMessage('user',question);el('question').value='';
 const wait=chatMessage('ai','Searching permitted documents…');
 let draft='',finalized=false;
 try{
  const response=await fetch('/api/chat',{
   method:'POST', credentials:'same-origin', signal:controller.signal,
   headers:{'Content-Type':'application/json','X-Demo-CSRF':session.csrf},
   body:JSON.stringify({question,allow_cloud:el('consentCloud').checked}),
  });
  if(!response.ok||!response.body)throw new Error('The question could not be processed.');
  const reader=response.body.getReader(),decoder=new TextDecoder();
  let buffer='';
  while(true){
   const {done,value}=await reader.read();
   buffer+=decoder.decode(value,{stream:!done});
   const messages=buffer.split('\n\n');buffer=messages.pop();
   for(const message of messages){
    if(!message.startsWith('data: '))continue;
    const data=JSON.parse(message.slice(6));
    if(data.type==='delta'){
     draft+=data.text;
     wait.replaceChildren(renderAnswer(draft));
    }else if(data.type==='done'){
     finalized=true;wait.replaceChildren(renderAnswer(data.answer));
     if(data.sources.length)showSources(data);
    }
    el('chatBody').scrollTop=el('chatBody').scrollHeight;
   }
   if(done)break;
  }
  if(!finalized)throw new Error('The answer stream ended before completion.');
 }catch(error){
  if(error.name!=='AbortError')wait.textContent=error.message;
 }finally{
  if(activeRequest===controller){activeRequest=null;el('askBtn').disabled=false;}
 }
}

async function recordQuestion(){
 const account=session?.user;
 const status=el('chatStatus'),button=el('micBtn');
 if(recorder?.state==='recording'){recorder.stop();return;}
 button.disabled=true;
 try{
  const mic=await navigator.mediaDevices.getUserMedia({audio:true});
  if(account!==session?.user){mic.getTracks().forEach(track=>track.stop());return;}
  let clip;
  try { clip=new MediaRecorder(mic); }
  catch(error){mic.getTracks().forEach(track=>track.stop());throw error;}
  recorder=clip;
  const parts=[];
  clip.ondataavailable=event=>parts.push(event.data);
  clip.onstop=async()=>{
   clearTimeout(recordingTimer);mic.getTracks().forEach(track=>track.stop());recorder=null;
   button.textContent='Mic';button.disabled=true;
   try{
    if(account!==session?.user)return;
    status.textContent='Transcribing on this device…';
    const response=await fetch('/api/transcribe',{method:'POST',credentials:'same-origin',
     headers:{'X-Demo-CSRF':session.csrf},body:new Blob(parts,{type:clip.mimeType})});
    const result=await response.json();
    if(!response.ok)throw new Error(result.detail);
    if(account===session?.user){
     el('question').value=result.text;status.textContent='Review your transcript before sending.';
    }
   }catch(error){status.textContent=error.message;}
   finally{button.disabled=false;}
  };
  clip.start();button.textContent='Stop';status.textContent='Recording locally…';
  recordingTimer=setTimeout(()=>{if(clip.state==='recording')clip.stop();},30000);
 }catch(error){status.textContent='Microphone unavailable. Check browser permission.';}
 finally{button.disabled=false;}
}
async function upload(){const files=[...el('fileUpload').files];if(!files.length){el('uploadStatus').textContent='Select policy documents first';return}
 if(files.length>100){el('uploadStatus').textContent='Maximum 100 documents per upload';return}
 el('uploadBtn').disabled=true;el('uploadStatus').textContent=`Uploading ${files.length} documents...`;
 try{const data=new FormData();files.forEach(f=>data.append('files',f));const res=await call('/api/upload',{method:'POST',body:data});
 const failed=res.uploaded.filter(x=>x.error);el('uploadStatus').textContent=`${res.uploaded.length-failed.length} accepted; ${failed.length} rejected. Indexing runs in the background. Check Policies for live status.`;
 if(failed.length)el('uploadStatus').textContent+=' '+failed.slice(0,3).map(x=>x.name+': '+x.error).join(' | ');
 el('fileUpload').value='';refreshPolicies();chatMessage('ai',`Accepted ${res.uploaded.length-failed.length} documents. Open Content Management → Policies to monitor extraction and indexing.`)
 }catch(e){el('uploadStatus').textContent=e.message}finally{el('uploadBtn').disabled=false}
}
window.addEventListener('DOMContentLoaded',()=>{
 el('loginBtn').addEventListener('click',async()=>{try{await call('/api/demo-login',{method:'POST',body:JSON.stringify({user:el('loginUser').value})});await init()}catch(e){alert(e.message)}});
 el('signout').addEventListener('click',async()=>{try{await call('/api/logout',{method:'POST'});await init()}catch(e){alert(e.message)}});
 document.querySelectorAll('[data-tab]').forEach(b=>b.addEventListener('click',()=>showTab(b.dataset.tab)));
 document.querySelectorAll('[data-goto]').forEach(b=>b.addEventListener('click',()=>showTab(b.dataset.goto)));
 el('chatBubble').addEventListener('click',()=>toggleChat());el('closeChat').addEventListener('click',()=>toggleChat(false));el('openChatCard').addEventListener('click',()=>toggleChat(true));
 el('askTab').addEventListener('click',()=>setChatTab('ask'));el('uploadTab').addEventListener('click',()=>setChatTab('upload'));
 el('askBtn').addEventListener('click',ask);el('question').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();ask()}});
 el('uploadBtn').addEventListener('click',upload);el('refreshDocs').addEventListener('click',refreshPolicies);
 el('micBtn').addEventListener('click',recordQuestion);
 el('reindex').addEventListener('click',async()=>{try{const r=await call('/api/admin/reindex',{method:'POST'});alert(`${r.queued} document verification tasks queued`)}catch(e){alert(e.message)}});
 init().catch(e=>alert(e.message));
 setInterval(()=>{if(session?.logged_in && currentTab==='policies')refreshPolicies()},5500);
});

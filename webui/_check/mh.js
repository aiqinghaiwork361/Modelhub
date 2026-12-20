
const NAV=[['overview','概览','⌂'],['models','模型','▦'],['run','运行','▶'],['chat','对话','◍'],['agent','Agent','✦'],['schedule','定时','◷'],['image','画图','▧'],['video','视频','▣'],['monitor','监测','∿'],['settings','设置','⚙']];
let models=[],running=null,lastModel=null,engines=[],hist=[],SETTINGS={},alertFired={};
let store=[],installed=[],imgModels=[],mtab='rec',recTag='';
let sessions=[],cur=0,chatMode='chat',streaming=false;
let agentTasks=[],agentPerm='仅限工作区';
let dlJobs=[];
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
$('nav').innerHTML=NAV.map((n,i)=>`<button class="${i===0?'on':''}" onclick="go(${i})"><span class="ic">${n[2]}</span>${n[1]}</button>`).join('');
$('mobilenav').innerHTML=NAV.map((n,i)=>`<button class="${i===0?'on':''}" onclick="go(${i})">${n[1]}</button>`).join('');
function go(i){document.querySelectorAll('nav button').forEach((b,j)=>b.classList.toggle('on',j%NAV.length===i));
 document.querySelectorAll('.page').forEach(s=>s.classList.remove('on'));
 $('p-'+NAV[i][0]).classList.add('on');
 if(NAV[i][0]==='run')loadLogs(); if(NAV[i][0]==='schedule')loadSched();
 if(NAV[i][0]==='image'||NAV[i][0]==='video')probeComfy();
 if(NAV[i][0]==='models')loadStore();
 if(NAV[i][0]==='agent')loadAgent();}
function toast(title,sub){const t=$('toast');t.innerHTML=`<b>${esc(title)}</b><span>${sub?esc(sub):''}</span>`;
 t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',6000);}
const badge=t=>`<span class="badge ${t==='流畅'?'':t==='能跑'?'warn':'bad'}">${t}</span>`;
const engName=id=>(engines.find(e=>e.id===id)||{}).name||id;
function fitLabel(v){return v>=30?'流畅':v>=15?'能跑':v>=8?'勉强':'跑不动';}
function btn(m){
 if(running===m.id)return '<button class="btn stop" onclick="stop()">停止</button>';
 if(!m.startable)return '<button class="btn" disabled>不可启动</button>';
 if(!m.exists)return '<button class="btn" disabled>文件缺失</button>';
 if(running)return `<button class="btn" onclick="start('${m.id}',true)">切换启动</button>`;
 return `<button class="btn" onclick="start('${m.id}',false)">一键启动</button>`;}
function placeHtml(m){const p=m.placement;if(!p)return'';
 const cls=p.verdict==='可以跑'||p.verdict==='正在运行'?'ok':p.verdict==='内存吃紧'?'warn':'bad';
 const tot=p.vram_gib+p.ram_gib+p.disk_gib||1;
 return `<div class="minitier"><div class="v" style="flex:${p.vram_gib/tot}"></div><div class="r" style="flex:${p.ram_gib/tot}"></div><div class="d" style="flex:${p.disk_gib/tot}"></div></div>
 <div class="place ${cls}"><b>${p.verdict}</b> · 显卡约 ${p.vram_gib}G / 内存约 ${p.ram_gib}G${p.disk_gib?` / 硬盘兜底 ${p.disk_gib}G`:''}<br>${p.hint}</div>`;}
async function load(){
 let d;try{d=await(await fetch('/api/models')).json();}
 catch(e){const msg=`<div class="empty card">连不上 ModelHub 服务。<br>解决办法：确认计划任务 ModelHubWebUI 在跑，或手动启动后刷新本页。</div>`;
  $('rec').innerHTML=msg;$('instGrid').innerHTML=msg;return;}models=d.models;running=d.running;lastModel=d.last;
 engines=(await(await fetch('/api/engines')).json()).engines;
 $('spLast').textContent=lastModel||'—';
 $('runName').textContent=running||'无';
 const rm=models.find(m=>m.id===running);
 $('runEngine').textContent=rm?engName(rm.engine):'—';
 $('agentBackend').textContent=rm?rm.name:'本地模型未启动（Agent 会等模型，先启动一个）';
 $('step3').className='step '+(running?'done':'wait');
 $('step3p').textContent=running?('正在运行 '+running):'从下面的推荐里选一个';
 const rec=[...models].filter(m=>m.startable&&m.exists)
  .sort((a,b)=>((b.placement.verdict==='可以跑'||b.placement.verdict==='正在运行')-(a.placement.verdict==='可以跑'||a.placement.verdict==='正在运行'))
   ||(b.speed_num-a.speed_num)).slice(0,4);
 $('rec').innerHTML=rec.length?rec.map(m=>`<div class="rowline ${running===m.id?'run':''}"><div class="grow">
  <span class="mname">${esc(m.name)}</span>${m.uncensored?'<span class="tag unc">无审查</span>':''}<span class="tag">${esc(engName(m.engine))}</span>
  <div class="mnote">${esc(m.note)} · 首载${esc(m.first_load)}</div>
  <div class="mmeta"><span>实测速度<b>${esc(m.speed)}</b></span><span>上下文<b>${esc(m.ctx)}</b></span><span>大小<b>${esc(m.size)}</b></span><span>判定<b>${esc(m.placement.verdict)}</b></span></div>
 </div>${badge(m.tag)}${btn(m)}</div>`).join('')
  :`<div class="empty card">没有已就绪、可一键启动的模型。<br>解决办法：到「模型 → 已安装」看文件是否缺失，或在「推荐模型」下载一个。</div>`;
 const sel=rm||models.find(m=>m.id===lastModel);
 if(sel){const p=sel.placement,tot=p.vram_gib+p.ram_gib+p.disk_gib||1;
  $('tierV').style.flex=`0 0 ${Math.max(12,p.vram_gib/tot*100)}%`;
  $('tierR').style.flex=`0 0 ${p.ram_gib/tot*100}%`;
  $('tierCap').textContent=`${sel.name}：显卡约 ${p.vram_gib}G、内存约 ${p.ram_gib}G${p.disk_gib?`、硬盘兜底 ${p.disk_gib}G`:''}。越靠左越快。`;}}
function setMtab(t){mtab=t;
 document.querySelectorAll('#mTabs button').forEach(b=>b.classList.toggle('on',b.dataset.mt===t));
 ['rec','inst','img','hf'].forEach(k=>$('mtab-'+k).style.display=k===t?'block':'none');
 if(t==='rec')loadStore(); if(t==='inst')loadInstalled(); if(t==='img')loadImg();}
function setRecTag(t){recTag=t;
 document.querySelectorAll('#recChips .chip').forEach(c=>c.classList.toggle('on',c.dataset.tag===t));
 loadStore();}
async function loadStore(){
 const d=await(await fetch('/api/store')).json();store=d.store;
 const h=await(await fetch('/api/hw')).json();
 const vram=(h.vram_total||8192)/1024,ramFree=h.ram_free??32;
 const list=store.filter(m=>{
  if(recTag==='适合我的电脑'){return m.sizes[m.rec]*1.1<=ramFree||vram>=m.sizes[m.rec]*0.5;}
  if(recTag&&!recTag.includes('适合'))return m.tags.includes(recTag);
  return true;});
 $('recGrid').innerHTML=list.length?list.map(m=>{
  const sz=m.sizes[m.rec]||Object.values(m.sizes)[0];
  const verdict=sz*1.1<=ramFree?'能跑':(sz*1.6<=ramFree?'勉强':'跑不动');
  return `<div class="mcard">
  <div><span class="mname" style="font-size:15px">${esc(m.name)}</span>${m.tags.includes('看图')?'<span class="tag unc">看图</span>':''}</div>
  <div class="badge ${verdict==='能跑'?'':verdict==='勉强'?'warn':'bad'}">${verdict}</div>
  <div class="mnote">${esc(m.desc)}</div>
  <div class="mnote" style="font-size:12px;color:var(--ink3)">${esc(m.org)} · ${esc(m.released)}</div>
  <div class="mmeta"><span>下载<b>${sz} GB</b></span><span>量化<b>${esc(m.rec)}</b></span></div>
  <div style="display:flex;gap:8px;align-items:center">
  <select id="qsel-${esc(m.id)}" style="flex:1;padding:7px 10px">
   ${Object.keys(m.sizes).map(q=>`<option value="${esc(q)}"${q===m.rec?' selected':''}>${esc(q)}${q===m.rec?'（推荐）':''}</option>`).join('')}
  </select>
  <button class="btn" onclick="dlStore('${esc(m.id)}')">下载 ${sz} GB</button></div>
  </div>`;}).join('')
 :`<div class="empty card" style="grid-column:1/-1">这个分类下暂时没有适合的模型。<br>解决办法：点「全部」看看其他分类。</div>`;}
async function dlStore(id){
 const m=store.find(x=>x.id===id);if(!m)return;
 const q=$('qsel-'+id)?$('qsel-'+id).value:m.rec;
 const sz=m.sizes[q];
 if(!confirm(`下载 ${m.name}（${q}，约 ${sz} GB）？\n下载完成后自动登记到已安装。`))return;
 const r=await(await fetch('/api/dl/add',{method:'POST',body:JSON.stringify({kind:'download',
  name:`${m.name} ${q}`,size_gb:sz,repo:m.repo,quant:q,register:true,
  meta:{id:m.id,name:m.name,repo:m.repo,uncensored:false}})})).json();
 toast(r.ok?'已开始下载 '+m.name:r.error,r.ok?'进度在「模型 → 下载任务」里看；完成后可在运行页启动。':r.hint);
 if(r.ok)pollDl();}
async function loadInstalled(){
 const d=await(await fetch('/api/installed')).json();installed=d.items;
 $('instGrid').innerHTML=installed.length?installed.map(m=>{
  // 判定用后端按真实 vram_gib/ram_gib 算出的 placement，不按文件体积猜
  const p=m.placement,v=p?p.verdict:(m.exists?'文件就绪':'文件缺失');
  const vcls=running===m.id?'run':['可以跑','正在运行'].includes(v)?'':['勉强','内存吃紧'].includes(v)?'warn':'bad';
  const fit=p?`显卡约 ${p.vram_gib}G / 内存约 ${p.ram_gib}G`:'未登记，无法预估';
  return `<div class="mcard ${running===m.id?'run':''}">
  <div><span class="mname" style="font-size:15px">${esc(m.name)}</span>${m.uncensored?'<span class="tag unc">无审查</span>':''}${m.exists?'':'<span class="tag grey">文件缺失</span>'}${m.tag==='未登记'?'<span class="tag grey">未登记</span>':''}</div>
  <div><span class="badge ${vcls}">${esc(v)}</span> <span class="tag">${esc(m.engine)}</span> <span class="tag">${m.size_gib} GB</span></div>
  <div class="mnote">${esc(m.note||'')}</div>
  <div class="mnote">${esc(fit)} · 实测 <b>${esc(m.speed||'未测速')}</b></div>
  <div class="mnote" style="font-size:12px;color:var(--ink3);font-family:var(--mono)">${esc(m.path)}</div>
  <div style="display:flex;gap:8px;flex-wrap:wrap">
   ${m.startable?btn({id:m.id,startable:true,exists:m.exists}):''}
   <button class="btn ghost small" onclick="openLoc('${esc(m.path)}')">打开位置</button>
   <button class="btn stop small" onclick="delModel('${esc(m.id)}')">删除</button>
  </div></div>`;}).join('')
 :'<div class="empty card" style="grid-column:1/-1">还没有安装模型。<br>到「推荐模型」下载，或点上面「导入本地 GGUF」。</div>';}
async function loadImg(){
 const d=await(await fetch('/api/store')).json();imgModels=d.img;
 const probe=await(await fetch('/api/probe')).json();
 const comfy=!!(SETTINGS.engine_paths&&SETTINGS.engine_paths.comfyui);
 $('imgGrid').innerHTML=(probe.comfyui?'<div class="card" style="grid-column:1/-1;padding:16px 20px;margin:0"><b>ComfyUI 在线</b> <span class="cap">权重会直接下到它的 models 目录。</span></div>':'<div class="card" style="grid-column:1/-1;padding:16px 20px;margin:0"><b>还没探测到 ComfyUI</b> <span class="cap">先装 ComfyUI（默认 8188）并在 设置→推理引擎 填好路径；没装时权重会下到数据目录 comfyui-models/，之后手动放进 ComfyUI 的 models 文件夹。8G 显存选量化版（Z-Image Turbo / Wan2.2 480P）。</span></div>')
  +imgModels.map(m=>`<div class="mcard">
  <div><span class="mname" style="font-size:15px">${esc(m.name)}</span><span class="tag">${esc(m.kind)}</span></div>
  <div class="mnote">${esc(m.desc)}</div>
  <div class="mnote" style="font-size:12px;color:var(--ink3);font-family:var(--mono)">${esc(m.repo)}</div>
  <div id="imgfiles-${esc(m.id)}" class="mnote" style="font-family:var(--mono);font-size:12px"></div>
  <button class="btn ghost small" onclick="dlImg('${esc(m.id)}')">查看权重文件</button>
  </div>`).join('');}
async function dlImg(id){
 const m=imgModels.find(x=>x.id===id);if(!m)return;
 const box=$('imgfiles-'+id);box.textContent='正在读取仓库文件列表…';
 const r=await(await fetch('/api/imgdl/files',{method:'POST',body:JSON.stringify({repo:m.repo})})).json();
 if(!r.ok){box.textContent=r.error||'读取失败';toast(r.error||'读取失败',r.hint||'');return;}
 if(!r.files.length){box.textContent='仓库里没有权重文件（可能是 repackaged 格式或需要令牌）。';return;}
 box.innerHTML='权重文件（点一个下载）：<br>'+r.files.map(f=>`<a href="javascript:dlImgFile('${esc(m.repo)}','${esc(f)}','${esc(m.kind)}')" style="color:var(--blue)">${esc(f)}</a>`).join('<br>');}
async function dlImgFile(repo,file,kind){
 const r=await(await fetch('/api/imgdl',{method:'POST',body:JSON.stringify({repo,file,kind})})).json();
 if(r.ok){toast('已开始下载 '+file,r.comfy_installed?'下到 ComfyUI 的 models 目录。':'ComfyUI 没装：先下到数据目录 comfyui-models/，装好后移进去。');pollDl();}
 else toast(r.error||'下载失败',r.hint||'');}
function importDialog(){setMtab('inst');$('importPath').focus();}
async function importFile(){
 const p=$('importPath').value.trim();
 if(!p){toast('先选文件','点「选择文件…」或把 .gguf 路径粘贴进来。');return;}
 const r=await(await fetch('/api/import',{method:'POST',body:JSON.stringify({path:p})})).json();
 if(r.ok){toast('已导入 '+r.info.name,`量化 ${r.info.quant} · ${r.info.size_gib} GiB。到运行页选它启动。`);
  $('importPath').value='';loadInstalled();load();}
 else toast(r.error,r.hint);}
async function openLoc(p){const r=await(await fetch('/api/openloc',{method:'POST',body:JSON.stringify({path:p})})).json();
 if(!r.ok)toast(r.error,r.hint);}
async function delModel(id){const m=installed.find(x=>x.id===id);
 if(!confirm(`删除 ${m?m.name:id}？\n文件会一起删除（下载来的可重新下载）。`))return;
 const r=await(await fetch('/api/delmodel',{method:'POST',body:JSON.stringify({id})})).json();
 toast(r.ok?'已删除':r.error,r.hint||'');loadInstalled();load();}
async function hfSearch(){
 const q=$('hfq').value.trim();if(!q)return;
 $('hfResults').innerHTML='<div class="skel" style="min-height:80px"></div>';
 const r=await(await fetch('/api/hfsearch?q='+encodeURIComponent(q))).json();
 if(r.error){$('hfResults').innerHTML=`<div class="empty">${esc(r.error)}<br>${esc(r.hint||'')}</div>`;return;}
 if(!r.results.length){$('hfResults').innerHTML='<div class="empty">没找到。换个关键词，或确认仓库名（如 unsloth/Qwen3.6-35B-A3B-GGUF）。</div>';return;}
 $('hfResults').innerHTML=r.results.map(x=>`<div class="hfcard">
  <b>${esc(x.repo_id||x.name||'?')}</b> <span class="cap">下载 ${x.downloads??'?'} · 喜欢 ${x.likes??'?'}</span>
  ${x.files?`<div class="files">${x.files.slice(0,40).map(f=>`<a onclick="hfDl('${esc(x.repo_id)}','${esc(f)}')">${esc(f)}</a>`).join('<br>')}</div>`:''}
  <div class="toolbar" style="margin:8px 0 0">
   <button class="btn ghost small" onclick="dlRepo('${esc(x.repo_id)}')">下载整仓（GGUF）</button>
  </div></div>`).join('');}
async function hfDl(repo,file){
 const r=await(await fetch('/api/dl/add',{method:'POST',body:JSON.stringify({kind:'download',
  name:file,repo,quant:'',file,register:true,meta:{id:repo.replace(/\//g,'-'),name:file.replace('.gguf',''),repo,uncensored:false}})})).json();
 toast(r.ok?'已加入下载队列：'+file:r.error,r.hint||'');if(r.ok)pollDl();}
async function dlRepo(repo){
 const r=await(await fetch('/api/dl/add',{method:'POST',body:JSON.stringify({kind:'download',name:repo+'（GGUF 文件）',repo,quant:'',register:true,
  meta:{id:repo.replace(/\//g,'-'),name:repo,repo,uncensored:false}})})).json();
 toast(r.ok?'已加入下载队列：'+repo:r.error,r.hint||'');if(r.ok)pollDl();}
async function redetect(){
 $('recNote').textContent='正在重新检测硬件…';
 try{const d=await(await fetch('/api/recommend')).json();
  const top=d.ranked[0];
  $('recNote').textContent=top?`检测完成：现在最推荐 ${top.id}（${top.verdict}）。${top.reason}`
   :'检测完成：没有可启动的模型，检查模型文件是否还在。';
  await load();poll();
 }catch(e){$('recNote').textContent='检测失败：连不上 ModelHub 服务。确认 8901 在跑后刷新。';}}
async function start(id,sw,force){
 if(sw&&!confirm('切换会停掉当前模型、释放显存，Hermes 后端会短暂中断。继续？'))return;
 if(!force)toast('正在启动 '+id,'首载约 1–4 分钟，等 8080 就绪。');
 const r=await(await fetch('/api/start',{method:'POST',body:JSON.stringify({id,switch:sw,force:!!force})})).json();
 if(r.ok){toast('已启动 '+id,'等 8080 就绪后去对话页试一句。');load();return;}
 // 资源不够：不是硬拒绝——把判定和原因说清楚，让用户决定要不要仍然启动
 if(r.verdict&&!force){
  if(confirm(`${r.error}\n\n${r.hint}\n\n仍然启动吗？（引擎有弹性缓存，可能挤得进去；失败了会自动退出，不会损坏模型）`))
   return start(id,sw,true);
 }
 toast(r.error||'启动失败',r.hint||'');load();}
async function stop(){const r=await(await fetch('/api/stop',{method:'POST',body:'{}'})).json();
 toast(r.ok?'已停止，显存已释放':r.error,r.hint||'');load();}
/* 对话多会话 */
async function loadChats(){const d=await(await fetch('/api/chats')).json();
 sessions=d.sessions;if(!sessions.length)sessions=[{id:'s0',name:'会话 1',msgs:[]}];
 if(cur>=sessions.length)cur=0;renderSess();}
function renderSess(){$('sess').innerHTML=sessions.map((s,i)=>
 `<button class="${i===cur?'on':''}" onclick="cur=${i};renderSess()">${esc(s.name)}</button>`).join('')
 +'<button onclick="newSess()">＋ 新会话</button>';
 const sess=sessions[cur];
 // sessions 在 /api/chats 返回前是空数组；这里不兜底会抛异常，把同一行后面的 setInterval 全部掐掉
 const msgs=sess?sess.msgs:[];
 $('chatlog').innerHTML=msgs.length?msgs.map((m,i)=>msgHtml(m,i)).join('\n')
  :`<span class="sys">先在模型页启动一个模型，等 8080 就绪后发消息。</span>`;
 $('chatlog').scrollTop=1e9;}
function msgHtml(m,i){
 if(m.role==='user')return `<div class="msg user"><div class="mh">你
  <button onclick="editMsg(${i})">编辑</button><button onclick="delMsg(${i})">删除</button></div>${esc(m.content)}</div>`;
 return `<div class="msg assistant"><div class="mh">${esc(m.model||'模型')}
  <button onclick="regenMsg(${i})">重新生成</button><button onclick="editMsg(${i})">编辑</button><button onclick="delMsg(${i})">删除</button></div>${esc(m.content)}
  ${m.stat?`<div class="msgstat">${esc(m.stat)}</div>`:''}</div>`;}
async function newSess(){const r=await(await fetch('/api/chats',{method:'POST',body:JSON.stringify({op:'new'})})).json();
 sessions=r.sessions;cur=sessions.length-1;renderSess();}
async function delSess(){if(sessions.length===1){toast('只剩一个会话了','先新建一个再删，或用清空。');return;}
 if(!confirm('删除当前会话？'))return;
 const r=await(await fetch('/api/chats',{method:'POST',body:JSON.stringify({op:'delete',id:sessions[cur].id})})).json();
 sessions=r.sessions;cur=0;renderSess();}
async function clearChat(){if(!confirm('清空当前会话的全部消息？'))return;
 await fetch('/api/chats',{method:'POST',body:JSON.stringify({op:'clear',id:sessions[cur].id})});
 sessions[cur].msgs=[];renderSess();}
function editMsg(i){const m=sessions[cur].msgs[i];const v=prompt('编辑这条消息：',m.content);
 if(v==null)return;fetch('/api/chats/edit',{method:'POST',body:JSON.stringify({id:sessions[cur].id,idx:i,content:v})}).then(()=>loadChats());}
function delMsg(i){if(!confirm('删除这条消息？'))return;
 fetch('/api/chats/del',{method:'POST',body:JSON.stringify({id:sessions[cur].id,idx:i})}).then(()=>loadChats());}
function regenMsg(i){if(!confirm('重新生成这条回答？会删掉它和前面的提问。'))return;
 fetch('/api/chats/regen',{method:'POST',body:JSON.stringify({id:sessions[cur].id,idx:i})}).then(r=>r.json()).then(r=>{
  sessions[cur].msgs=r.context;renderSess();send();});}
async function saveSysPrompt(){const r=await(await fetch('/api/settings',{method:'POST',
 body:JSON.stringify({system_prompt:$('sysPrompt').value})})).json();
 toast(r.ok?'系统提示词已保存':r.error,r.ok?'下一轮对话生效。':r.hint);if(r.ok)SETTINGS=r.settings;}
function setChatMode(m){chatMode=m;
 document.querySelectorAll('#chatModes button').forEach(b=>b.classList.toggle('on',b.dataset.mode===m));
 $('msg').placeholder=m==='chat'?'输入消息，回车发送（Shift+回车换行）':
  m==='image'?'画图模式：描述画面就能画，可以说「竖屏」「画 4 张」；附上图片说「把背景换成海边」就能改图':
  '视频模式：描述画面就能生成视频，可以说「竖屏」「5 秒」；附上图片能让它动起来';}
function chatKey(e){if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();}}
function exportChat(){const s=sessions[cur];
 const md='# '+s.name+'\n\n'+s.msgs.map(m=>'## '+(m.role==='user'?'你':(m.model||'模型'))+'\n\n'+m.content).join('\n\n')+'\n';
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([md],{type:'text/markdown'}));
 a.download='modelhub-'+s.name+'.md';a.click();URL.revokeObjectURL(a.href);
 toast('已导出','Markdown 文件已下载。');}
async function send(){const i=$('msg'),v=i.value.trim();if(!v||streaming)return;
 const btnEl=i.nextElementSibling;
 if(chatMode!=='chat'){toast('画图/视频模式','本地画图/视频走 ComfyUI；在 设置→高级 或运行页接入对应工作流后可在这里直接出图。');return;}
 i.value='';streaming=true;btnEl.disabled=true;btnEl.textContent='生成中…';
 const msgs=sessions[cur].msgs.map(m=>({role:m.role,content:m.content}));
 const myIdx=sessions[cur].msgs.length;
 await fetch('/api/chats/append',{method:'POST',body:JSON.stringify({id:sessions[cur].id,
  msg:{role:'user',content:v}})});
 await loadChats();
 const t0=performance.now();
 const es=new EventSource('/api/chatstream?id='+encodeURIComponent(sessions[cur].id)+'&idx='+myIdx+'&msgs='+encodeURIComponent(JSON.stringify(msgs)));
 es.onmessage=ev=>{const d=JSON.parse(ev.data);
  if(d.type==='token'){$('chatlog').insertAdjacentHTML('beforeend',`<div class="msg assistant" id="streaming"><div class="mh">模型…</div>${esc(d.text)}</div>`);$('chatlog').scrollTop=1e9;}
  else if(d.type==='done'){es.close();streaming=false;btnEl.disabled=false;btnEl.textContent='发送';
   const secs=((performance.now()-t0)/1000).toFixed(1);
   const stat=`${d.usage?.completion_tokens??'?'} tokens · ${secs} 秒${d.tok_s?' · '+d.tok_s+' tok/s':''}`;
   fetch('/api/chats/append',{method:'POST',body:JSON.stringify({id:sessions[cur].id,
    msg:{role:'assistant',content:d.reply,model:d.model,stat}})}).then(()=>loadChats());}
  else if(d.type==='error'){es.close();streaming=false;btnEl.disabled=false;btnEl.textContent='发送';
   toast(d.error,d.hint);loadChats();}};
 es.onerror=()=>{es.close();streaming=false;btnEl.disabled=false;btnEl.textContent='发送';
  toast('连接断了','模型可能还在加载。看运行页日志确认 8080 在线后重试。');loadChats();};}
/* 运行页 */
async function loadLogs(){const r=await(await fetch('/api/logs')).json();
 $('logTail').textContent=r.log||'暂无日志（模型还没启动过）';$('logTail').scrollTop=1e9;}
async function loadSettings(){const s=await(await fetch('/api/settings')).json();SETTINGS=s;
 $('setCtx').value=s.ctx;$('setTemp').value=s.temperature;$('setMax').value=s.max_tokens;syncOut();
 $('setTheme').value=s.theme||'light';applyTheme(s.theme||'light');
 $('setFont').value=s.font_scale||1;applyFont(s.font_scale||1);
 $('setScroll').value=s.chat_scroll||'bottom';$('setLang').value=s.lang||'auto';
 $('setAutostart').checked=!!s.autostart;$('setTray').checked=!!s.minimize_tray;
 $('setClose').value=s.close_action||'exit';
 $('setModelDir').value=s.model_dir||'';$('setArtDir').value=s.art_dir||'';
 $('setCtxNum').value=s.ctx;$('setTempNum').value=s.temperature;$('setMaxNum').value=s.max_tokens;
 $('setApiPort').value=s.api_port;$('setGwPort').value=s.gateway_port;
 $('setCpuEngine').checked=!!s.cpu_engine;$('setAccel').value=s.accel||'auto';
 $('setHfMirror').value=s.hf_mirror||'';$('setHfToken').value=s.hf_token||'';$('setGhPrefix').value=s.github_prefix||'';
 $('setRestart').checked=!!s.restart_on_crash;$('setFlash').checked=!!s.flash_attn;
 $('setSpec').checked=!!s.spec_decode;$('setLan').checked=!!s.api_lan;
 $('sysPrompt').value=s.system_prompt||'';
 $('agentWorkInput').value=s.work_dir||'';
 const a=s.alerts||{};$('alVram').value=a.vram_pct;$('alRam').value=a.ram_free_gib;
 $('alTemp').value=a.temp_c;$('alUtil').value=a.gpu_util_pct;
 $('engineList').innerHTML=(engines.length?engines:[]).map(e=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:15px">${esc(e.name)}</span><span class="tag">${e.kind==='local'?'本地':e.kind==='remote'?'远程':'外接'}</span>
  <div class="mnote">${esc(e.desc)}</div><div class="mnote" style="font-family:var(--mono);font-size:12px">${esc(e.path||'')}</div></div>
  <span class="badge ${e.online?'':'warn'}">${e.online?'在线':'未运行'}</span></div>`).join('')
  ||'<div class="empty">引擎注册表为空，检查 engines.json。</div>';
 renderTp();renderSkills();loadPush();
 renderRunSettings();
 markPreset(s.preset);}
function renderRunSettings(){
 const rs=SETTINGS.run?.[running]||{};
 const th=rs.thinking||SETTINGS.thinking||'默认';
 document.querySelectorAll('#thinkRadio .radio').forEach(r=>{const on=r.dataset.th===th;
  r.classList.toggle('on',on);r.querySelector('input').checked=on;});
 const nm=rs.nommap||SETTINGS.nommap||'auto';
 document.querySelectorAll('#nommapRadio .radio').forEach(r=>{const on=r.dataset.nm===nm;
  r.classList.toggle('on',on);r.querySelector('input').checked=on;});
 document.querySelectorAll('#thinkRadio input,#nommapRadio input').forEach(r=>
  r.onchange=()=>{const p=r.closest('.radio');
   (r.name==='th'?document.querySelectorAll('#thinkRadio .radio'):document.querySelectorAll('#nommapRadio .radio')).forEach(x=>x.classList.toggle('on',x===p));});}
function syncOut(){$('outCtx').textContent=(+$('setCtx').value/1024)+'K';
 $('outTemp').textContent=$('setTemp').value;$('outMax').textContent=$('setMax').value;
 $('presetNote').textContent='改动滑杆后保存即为自定义档；预设：快 32K / 长 128K / 极限 24万。';}
['setCtx','setTemp','setMax'].forEach(id=>$(id).addEventListener('input',syncOut));
function markPreset(p){document.querySelectorAll('#presets .chip').forEach(c=>
 c.classList.toggle('on',c.dataset.preset===p));}
async function applyPreset(p){const r=await(await fetch('/api/settings',{method:'POST',
 body:JSON.stringify({preset:p})})).json();
 if(!r.ok){toast(r.error,r.hint);return;}
 toast('已切到「'+({fast:'快',long:'长',extreme:'极限'}[p])+'」档','下次启动模型生效。');loadSettings();}
async function saveSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 ctx:+$('setCtx').value,temperature:+$('setTemp').value,max_tokens:+$('setMax').value})})).json();
 if(r.ok){toast('参数已保存','下次启动模型时生效。');loadSettings();}
 else toast(r.error,r.hint);}
async function saveAllSettings(){
 const paths={};document.querySelectorAll('[data-engine]').forEach(i=>paths[i.dataset.engine]=i.value);
 const body={theme:$('setTheme').value,font_scale:+$('setFont').value,
  autostart:$('setAutostart').checked,api_port:+$('setApiPort').value,
  gateway_port:+$('setGwPort').value,model_dir:$('setModelDir').value,
  ctx:+$('setCtxNum').value,temperature:+$('setTempNum').value,
  max_tokens:+$('setMaxNum').value,engine_paths:paths};
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify(body)})).json();
 if(r.ok){toast('设置已保存',r.note||'API 端口等改动下次启动模型生效。');loadSettings();}
 else toast(r.error,r.hint);}
async function saveAlerts(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 alerts:{vram_pct:+$('alVram').value,ram_free_gib:+$('alRam').value,
         temp_c:+$('alTemp').value,gpu_util_pct:+$('alUtil').value}})})).json();
 if(r.ok){toast('告警阈值已保存','超过阈值监测页会红条提醒。');SETTINGS=r.settings;alertFired={};}
 else toast(r.error,r.hint);}
function setCat(c){document.querySelectorAll('#setCat button').forEach(b=>b.classList.toggle('on',b.dataset.cat===c));
 ['general','gpu','engine','member','api','adv','about'].forEach(k=>$('cat-'+k).style.display=k===c?'block':'none');}
async function saveGpuSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 model_dir:$('setModelDir').value,art_dir:$('setArtDir').value,accel:$('setAccel').value,
 ctx:+$('setCtxNum').value,temperature:+$('setTempNum').value,max_tokens:+$('setMaxNum').value})})).json();
 toast(r.ok?'已保存':r.error,r.ok?'显卡检测会自动更新。':r.hint);if(r.ok)loadSettings();}
async function saveEngineSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 api_port:+$('setApiPort').value,cpu_engine:$('setCpuEngine').checked})})).json();
 toast(r.ok?'已保存':r.error,r.ok?'API 端口下次启动模型生效。':r.hint);if(r.ok)loadSettings();}
async function saveMemberSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 hf_mirror:$('setHfMirror').value,hf_token:$('setHfToken').value,github_prefix:$('setGhPrefix').value})})).json();
 toast(r.ok?'已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function saveAdvSettings(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 gateway_port:+$('setGwPort').value})})).json();
 toast(r.ok?'已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function saveRunSettings(){
 const th=document.querySelector('#thinkRadio input:checked')?.value||'默认';
 const nm=document.querySelector('#nommapRadio input:checked')?.value||'auto';
 const r=await(await fetch('/api/runsettings',{method:'POST',body:JSON.stringify({
  model:running||'',thinking:th,nommap:nm,
  restart_on_crash:$('setRestart').checked,flash_attn:$('setFlash').checked,
  spec_decode:$('setSpec').checked,api_lan:$('setLan').checked})})).json();
 toast(r.ok?'运行参数已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function restoreRunDefaults(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({
 thinking:'默认',nommap:'auto',restart_on_crash:true,flash_attn:true,spec_decode:true,api_lan:false})})).json();
 toast(r.ok?'已恢复默认':r.error,r.hint||'');if(r.ok)loadSettings();}
/* 第三方 API */
function renderTp(){const tp=SETTINGS.third_party||[];
 $('tpList').innerHTML=tp.length?tp.map((t,i)=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:15px">${esc(t.name)}</span>
  <div class="mnote">${esc(t.model||'未填模型名')} · ${esc(t.base_url||'未填地址')}</div>
  <div class="mnote" style="font-family:var(--mono);font-size:12px">Key ${t.key?'已填（'+esc(t.key.slice(0,6))+'…）':'未填'}</div></div>
  <button class="btn stop small" onclick="tpDel(${i})">删除</button></div>`).join('')
 :'<div class="empty">还没有添加。本地模型显存不够、或者要跑 Agent 长任务时，可以接入 Claude、DeepSeek、通义千问、Kimi、智谱等大模型 API。</div>';}
function tpAdd(){const name=prompt('API 名称，如 DeepSeek：');if(!name)return;
 const base=prompt('Base URL，如 https://api.deepseek.com：','https://api.deepseek.com');
 const model=prompt('模型名，如 deepseek-chat：','deepseek-chat');
 const key=prompt('Key（只保存在这台电脑上）：');
 SETTINGS.third_party=SETTINGS.third_party||[];
 SETTINGS.third_party.push({id:'tp'+Date.now(),name,base_url:base,model,key});
 renderTp();toast('已添加（未保存）','点「保存」写入设置。');}
async function tpDel(i){SETTINGS.third_party.splice(i,1);renderTp();
 await fetch('/api/settings',{method:'POST',body:JSON.stringify({third_party:SETTINGS.third_party})});toast('已删除','');}
async function saveTp(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({third_party:SETTINGS.third_party||[]})})).json();
 toast(r.ok?'第三方 API 已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
/* 技能 */
function renderSkills(){const sk=SETTINGS.skills||[];
 $('skillList').innerHTML=sk.length?sk.map((s,i)=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:15px">${esc(s.name)}</span>
  <div class="mnote">${esc((s.content||'').slice(0,80))}${(s.content||'').length>80?'…':''}</div></div>
  <button class="btn stop small" onclick="delSkill(${i})">删除</button></div>`).join('')
 :'<div class="empty">还没有技能。添加后会随 Agent 任务一起发给模型。</div>';}
async function addSkill(){const name=$('skillName').value.trim(),content=$('skillContent').value.trim();
 if(!name||!content){toast('先填技能名和内容','比如：代码风格 / 回答代码时优先用 Python 3.12。');return;}
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({skills:[...(SETTINGS.skills||[]),{id:'sk'+Date.now(),name,content}]})})).json();
 toast(r.ok?'技能已添加':r.error,r.hint||'');if(r.ok){$('skillName').value='';$('skillContent').value='';loadSettings();}}
async function delSkill(i){const sk=[...(SETTINGS.skills||[])];sk.splice(i,1);
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({skills:sk})})).json();
 toast(r.ok?'已删除':r.error,r.hint||'');if(r.ok)loadSettings();}
/* 推送渠道 */
const PUSH_CH=[['telegram','Telegram',['telegram_token','telegram_chat']],['feishu','飞书',['feishu_webhook']],
 ['dingtalk','钉钉',['dingtalk_webhook']],['ntfy','ntfy',['ntfy_topic']],['wechat','微信',['wechat_url']],['qq','QQ',['qq_url']]];
const PUSH_LABEL={telegram_token:'Bot Token',telegram_chat:'聊天 ID',feishu_webhook:'Webhook',dingtalk_webhook:'Webhook',ntfy_topic:'话题名',wechat_url:'推送 URL',qq_url:'推送 URL'};
function loadPush(){const p=SETTINGS.push||{};
 $('pushForms').innerHTML=PUSH_CH.map(([id,name,fields])=>`<div class="formrow"><label>${name}</label>
  ${fields.map(f=>`<input type="text" data-push="${f}" placeholder="${PUSH_LABEL[f]||f}" value="${esc(p[f]||'')}" style="flex:1">`).join('')}</div>`).join('');}
async function savePush(){const p={};document.querySelectorAll('[data-push]').forEach(i=>p[i.dataset.push]=i.value);
 const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({push:p})})).json();
 toast(r.ok?'推送配置已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function testPush(){const ch=prompt('测试哪个渠道？telegram / feishu / dingtalk / ntfy / wechat / qq','telegram');
 const r=await(await fetch('/api/pushtest',{method:'POST',body:JSON.stringify({channel:ch||'telegram'})})).json();
 toast(r.ok?'测试消息已发送':r.error,r.hint||'');}
/* 定时 */
async function loadSched(){const d=await(await fetch('/api/schedules')).json();
 $('schBody').innerHTML=d.items.length?d.items.map((s,i)=>
  `<tr><td>${esc(s.when)}</td><td>${esc(s.what)}</td><td><button class="btn ghost" onclick="delSched(${i})">删除</button></td></tr>`).join('')
  :'<tr><td colspan="3" class="empty">还没有定时任务</td></tr>';}
function exampleSched(when,what){$('schWhen').value=when;$('schWhat').value=what;}
async function addSched(){const when=$('schWhen').value.trim(),what=$('schWhat').value.trim();
 if(!when||!what){toast('先填时间和任务','比如：每天 09:00 / 汇总昨天的日志');return;}
 await fetch('/api/schedules',{method:'POST',body:JSON.stringify({when,what})});
 $('schWhen').value='';$('schWhat').value='';loadSched();}
async function delSched(i){await fetch('/api/schedules',{method:'POST',body:JSON.stringify({delete:i})});loadSched();}
/* Agent */
function loadAgent(){const d=agentTasks;
 $('agentWork').textContent=SETTINGS.work_dir||'还没有选择';
 $('agentPerm').textContent=agentPerm;
 $('agentTasks').innerHTML=d.length?d.map(t=>`<div class="rowline"><div class="grow">
  <span class="mname" style="font-size:14px">${esc(t.title)}</span>
  <span class="tag ${t.status==='done'?'':'warn'}">${esc(t.status)}</span></div>
  <button class="btn stop small" onclick="agentDel('${esc(t.id)}')">删除</button></div>`).join('')
 :'<div class="empty">还没有任务。描述一个任务交给 Agent。</div>';
 $('agentLog').innerHTML=d.length?d.map(t=>`<div style="margin-bottom:14px"><b>${esc(t.title)}</b>（${esc(t.status)}）\n${t.msgs.map(m=>(m.role==='user'?'你：':'模型：')+m.content).join('\n\n')}</div>`).join('\n')
 :'<div class="empty">还没有任务</div>';}
function agentPermCycle(){agentPerm=agentPerm==='仅限工作区'?'可执行命令':'仅限工作区';
 $('agentPerm').textContent=agentPerm;toast('权限已切换','仅限工作区：只读写文件；可执行命令：模型可跑命令。');}
async function agentNew(){const title=prompt('任务标题：','整理工作文件夹');if(!title)return;
 const r=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'new',title})})).json();
 agentTasks=r.tasks;loadAgent();}
async function agentDel(id){const r=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'delete',id})})).json();
 agentTasks=r.tasks;loadAgent();}
async function saveAgentWork(){const r=await(await fetch('/api/settings',{method:'POST',body:JSON.stringify({work_dir:$('agentWorkInput').value})})).json();
 toast(r.ok?'工作文件夹已保存':r.error,r.hint||'');if(r.ok)loadSettings();}
async function agentSend(){const v=$('agentInput').value.trim();if(!v)return;
 $('agentInput').value='';
 if(!SETTINGS.work_dir){toast('先设置工作文件夹','Agent 只在工作文件夹里干活。');return;}
 if(!running){toast('模型还没启动','先在运行页启动一个模型（建议 27B 以上），再回来发任务。');return;}
 const r=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'new',title:v.slice(0,60)})})).json();
 agentTasks=r.tasks;const tid=agentTasks[agentTasks.length-1].id;loadAgent();
 toast('任务已提交','模型正在处理…');
 const rr=await(await fetch('/api/agent/run',{method:'POST',body:JSON.stringify({id:tid,task:v})})).json();
 if(rr.ok){toast('任务完成',`模型回复已记录（${rr.seconds||'?'}s）。`);}else toast(rr.error,rr.hint||'');
 const r2=await(await fetch('/api/agent',{method:'POST',body:JSON.stringify({op:'status',id:tid,status:rr.ok?'done':'error'})})).json();
 agentTasks=r2.tasks;loadAgent();}
/* ComfyUI */
async function probeComfy(){const d=await(await fetch('/api/probe')).json();
 const html=d.comfyui?`<b>ComfyUI 在线</b><p class="lede" style="margin:8px 0">打开 <a href="http://127.0.0.1:8188" target="_blank">127.0.0.1:8188</a> 用工作流画图/生成视频。注意：画图和大模型抢显存，跑之前先停本地模型。</p>`
 :`<b>还没探测到 ComfyUI</b><p class="lede" style="margin:8px 0">解决办法：装 ComfyUI 后启动它（默认 8188 端口），刷新本页就会自动连上。8G 显存选量化版模型（Z-Image Turbo / Wan2.2 480P），跑之前先停本地大模型释放显存。</p>`;
 $('comfyCard').innerHTML=html;$('comfyCard2').innerHTML=html;}
/* 下载任务 */
async function pollDl(){try{const d=await(await fetch('/api/dl')).json();dlJobs=d.jobs;}catch(e){return;}
 renderDl();}
function renderDl(){if(!dlJobs.length)return;
 let box=$('dlBox');
 if(!box){box=document.createElement('div');box.id='dlBox';
  box.style.cssText='position:fixed;left:224px;bottom:24px;max-width:420px;z-index:9';
  document.body.appendChild(box);}
 box.innerHTML=dlJobs.filter(j=>j.status==='running').map(j=>{
  const pct=j.total?Math.min(100,Math.round(j.done/j.total*100)):0;
  const gb=x=>(x/2**30).toFixed(1);
  return `<div class="jobrow" style="margin-bottom:8px"><div class="grow">
   <b>${esc(j.name)}</b>
   <span>${j.status==='running'?(j.total?`${gb(j.done)} / ${gb(j.total)} GB · ${pct}%`:'下载中…'):'失败'}</span>
   <div class="prog"><i style="width:${pct}%"></i></div></div>
   <button class="btn ghost mini" onclick="dlCancel('${esc(j.id)}')">取消</button></div>`;}).join('')
  +`<div style="font-size:11.5px;color:var(--ink3);margin-top:4px">下载任务 · <a href="javascript:dlClearDone()" style="color:var(--blue)">清除已完成</a></div>`;}
async function dlCancel(id){await fetch('/api/dl/cancel',{method:'POST',body:JSON.stringify({id})});pollDl();}
async function dlClearDone(){await fetch('/api/dl/clear',{method:'POST',body:'{}'});pollDl();}
/* 监测 */
function checkAlerts(h){const a=SETTINGS.alerts;if(!a)return;
 const vramPct=h.vram_total?h.vram_used/h.vram_total*100:null;
 const hits=[];
 if(vramPct!=null&&vramPct>=a.vram_pct)hits.push(['vram',`显存占用 ${vramPct.toFixed(0)}% ≥ ${a.vram_pct}%：先停模型或关占显存的程序。`]);
 if(h.ram_free!=null&&h.ram_free<a.ram_free_gib)hits.push(['ram',`空闲内存 ${h.ram_free} GiB < ${a.ram_free_gib} GiB：关浏览器/大程序，或换 Compact 这类轻模型。`]);
 if(h.temp!=null&&h.temp>=a.temp_c)hits.push(['temp',`GPU 温度 ${h.temp}°C ≥ ${a.temp_c}°C：检查散热，必要时停模型降温。`]);
 if(h.gpu_util!=null&&h.gpu_util>=a.gpu_util_pct)hits.push(['util',`GPU 利用率 ${h.gpu_util}% ≥ ${a.gpu_util_pct}%：有程序在抢显卡（打游戏时别跑模型）。`]);
 const box=$('alertBox');
 box.className='alertbox'+(hits.length?' on':'');
 box.innerHTML=hits.map(x=>'⚠ '+esc(x[1])).join('<br>');
 hits.forEach(([k,msg])=>{if(!alertFired[k]){alertFired[k]=1;toast('硬件告警',msg);}});
 Object.keys(alertFired).forEach(k=>{if(!hits.some(x=>x[0]===k))delete alertFired[k];});}
function drawChart(){const c=$('chart'),x=c.getContext('2d');x.clearRect(0,0,c.width,c.height);
 if(hist.length<2)return;
 const line=(key,color)=>{x.strokeStyle=color;x.lineWidth=2;x.beginPath();
  hist.forEach((h,i)=>{const px=i/(Math.max(hist.length,60)-1)*c.width,py=c.height-8-(h[key]||0)/100*(c.height-16);
   i?x.lineTo(px,py):x.moveTo(px,py);});x.stroke();};
 line('util','#bf5a36');line('vramPct','#3e6288');}
async function pollProc(){try{const d=await(await fetch('/api/modelproc')).json();
 const p=d.proc;
 if(p){const f=p.file_gib?`，权重文件 ${p.file_gib} GiB 走 mmap（按需进内存，不计入 RSS）`:'';
  $('procInfo').textContent=`${p.name}（PID ${p.pid}）：常驻内存 ${p.rss_gib} GiB，CPU ${p.cpu_pct}%${p.children?'，'+p.children+' 个子进程':''}${f}`;}
 else $('procInfo').textContent='现在没有运行模型。启动对话模型后，这里会显示它占用的资源。';}catch(e){}}
async function poll(){
 // 端口状态与硬件分开取：硬件接口慢或失败时，8080/3425 的状态不能跟着一起哑掉
 let s=null;try{s=await(await fetch('/api/status')).json();}catch(e){}
 if(s){
  $('d3425').className='dot'+(s.p3425?' on':'');$('s3425').textContent=s.p3425?'在线':'离线';
  $('d8080').className='dot'+(s.p8080?' on':'');$('s8080').textContent=s.p8080?'就绪':(s.running?'加载中':'未启动');
  $('run8080').textContent=s.p8080?'就绪':(s.running?'加载中，首载约 1–4 分钟':'未启动');
  $('run3425').textContent=s.p3425?'在线（勿停）':'离线 —— Hermes 网关没跑，飞书助手会哑';
  // 外部启动（跑 bat / 别的工具起的模型）也能在运行页显示并停止
  if(s.external&&!s.running){
   const em=models.find(m=>m.id===s.external.id);
   $('runName').textContent=em?em.name:(s.external.model||'外部模型');
   $('runSrc').textContent='外部启动（非 ModelHub）';
   $('runEngine').textContent=em?engName(em.engine):'—';
  } else if(s.running){
   $('runSrc').textContent='ModelHub 启动';
  } else if(s.p8080){
   $('runName').textContent='外部模型（清单未返回）';$('runSrc').textContent='外部启动（非 ModelHub）';$('runEngine').textContent='—';
  } else {
   $('runName').textContent='无';$('runSrc').textContent='—';
  }
  if(s.running!==running)load();}
 try{
 const h=await(await fetch('/api/hw')).json();
 $('gpu').textContent=h.gpu||'—';
 $('gpuSub').textContent=h.gpu_util!=null?`利用率 ${h.gpu_util}%`:'—';
 $('gpuBar').style.width=(h.gpu_util||0)+'%';
 $('gpuTemp').textContent=h.temp!=null?`温度 ${h.temp}°C`+(h.power!=null?` · 功耗 ${h.power}/${h.power_max} W`:''):'';
 $('vram').textContent=h.vram_used!=null?`${h.vram_used} / ${h.vram_total}`:'—';
 $('vramBar').style.width=h.vram_total?(h.vram_used/h.vram_total*100)+'%':'0';
 $('ram').textContent=h.ram_free!=null?`${h.ram_free} GiB 空闲`:'—';
 $('ramSub').textContent=h.ram_total?`共 ${h.ram_total} GiB${h.ram_used!=null?`，已用 ${h.ram_used}`:''}`:'';
 $('ramBar').style.width=h.ram_total?((h.ram_total-h.ram_free)/h.ram_total*100)+'%':'0';
 $('cpu').textContent=h.cpu_pct!=null?h.cpu_pct+'%':'—';
 $('cpuSub').textContent=h.cpu_name||'';
 $('temp').textContent=h.temp!=null?h.temp:'—';$('disk').textContent=h.d_free??'—';
 if(h.gpu)$('spGpu').textContent=h.gpu;
 if(h.vram_total)$('spVram').textContent=`${(h.vram_total/1024).toFixed(0)} GB 显存，已用 ${(h.vram_used/1024).toFixed(1)} GB`;
 if(h.ram_total){$('spRam').textContent=h.ram_total+' GB DDR5';$('spRamFree').textContent='可用 '+h.ram_free+' GB';}
 if(h.d_free!=null)$('spDisk').textContent='剩余 '+h.d_free+' GiB，固态';
 const gd=$('gpuDetect');
 if(gd){gd.textContent=h.gpu?`检测到：${h.gpu}（${(h.vram_total/1024).toFixed(1)} GB）· 推理用 ${SETTINGS.accel==='auto'?'CUDA（N 卡）':SETTINGS.accel}`:'没检测到 NVIDIA 显卡。可在「模型与显卡」手动指定加速方式。';}
 checkAlerts(h);
 hist.push({util:h.gpu_util||0,vramPct:h.vram_total?h.vram_used/h.vram_total*100:0});
 if(hist.length>120)hist.shift();drawChart();
 }catch(e){console.warn('poll hw/status 失败',e);}}
function applyTheme(t){const dark=t==='dark'||(t==='auto'&&matchMedia('(prefers-color-scheme: dark)').matches);
 document.body.classList.toggle('dark',dark);}
function applyFont(v){document.documentElement.style.fontSize=(14*v)+'px';
 const o=$('outFont');if(o)o.textContent=Math.round(v*100)+'%';}
async function openDataDir(){const r=await(await fetch('/api/openloc',{method:'POST',body:JSON.stringify({path:'D:\\ModelHub\\webui'})})).json();
 if(!r.ok)toast(r.error,r.hint);}
document.addEventListener('keydown',e=>{
 const typing=/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName||'');
 if(e.altKey&&/^[0-9]$/.test(e.key)){e.preventDefault();go((+e.key+9)%10);}
 else if(e.key==='/'&&!typing){e.preventDefault();go(1);setMtab('hf');$('hfq')?.focus();}
 else if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();go(3);$('msg').focus();}
 else if(e.key==='Escape'&&!typing){go(0);}});
// 先注册定时器，再做首次加载：任何一次加载抛错都不会让轮询停掉
setInterval(poll,3000);setInterval(pollProc,5000);setInterval(pollDl,3000);
load().then(loadSettings).catch(e=>console.error('load 失败',e));
loadChats().catch(e=>console.error('loadChats 失败',e));
poll();pollProc();pollDl();

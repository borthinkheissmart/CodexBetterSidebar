'use strict'
const $=id=>document.getElementById(id)
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const paths={
  overview:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  agents:'M9 3h6v5H9z M12 8v4 M5 16v-4h14v4 M2 16h6v5H2z M16 16h6v5h-6z',
  git:'M6 8v8 M6 16C6 11 18 14 18 8 M9 5a3 3 0 1 1 -6 0a3 3 0 1 1 6 0 M21 5a3 3 0 1 1 -6 0a3 3 0 1 1 6 0 M9 19a3 3 0 1 1 -6 0a3 3 0 1 1 6 0',
  files:'M2 6q0-2 2-2h5l2 3h9q2 0 2 2v9q0 2-2 2H4q-2 0-2-2z',
  file:'M5 2h9l5 5v15H5z M14 2v6h5 M9 13h6 M9 17h4',
  chat:'M21 11a9 9 0 0 1-12 9L3 21l1-6a9 9 0 1 1 17-4z',
  root:'M12 3v3 M5 7h14q2 0 2 2v9q0 2-2 2H5q-2 0-2-2V9q0-2 2-2z M8 12v2 M16 12v2 M10 17h4 M1 12v3 M23 12v3',
  refresh:'M20 10a8 8 0 1 0-1 7 M20 4v6h-6',
  code:'M7 7l-5 5 5 5 M17 7l5 5-5 5 M14 4l-4 16'
}
function icon(k,n=16){return `<svg aria-hidden="true" width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[k]}"/></svg>`}
const tabs={overview:'总览',agents:'代理',git:'Git',files:'文件'}
const labels={running:'运行中',waiting:'等子代理',input:'等输入',tool:'调用工具',editing:'编辑中',
  working:'处理结果',collab:'协作中',done:'已完成',stopped:'已中止',error:'执行出错',
  pending:'待同步',unavailable:'读取受限',stale:'久未更新'}
function statusLabel(n){
  if(Object.hasOwn(labels,n.status))return labels[n.status]
  const hints={'等待子代理':'等子代理','等待输入':'等输入','编辑文件':'编辑中',
    '处理工具结果':'处理结果','本轮完成':'已完成','已中止':'已中止','调用工具':'调用工具',
    '执行出错':'执行出错','长时间无更新':'久未更新'}
  return Object.hasOwn(hints,n.activity)?hints[n.activity]:'待同步'
}
const isActive=n=>['running','waiting','input','tool','editing','working','collab'].includes(n.status)
// These are lifecycle labels, not descriptions of what an agent is working on.
// Older MCP workers send them in activity even when no brief is available.
const genericActivity=new Set([...Object.keys(labels),...Object.values(labels),
  '开始执行','更新进度','处理工具结果','执行命令','运行命令','编辑文件','检查分工',
  '分派任务','追加任务','同步任务','等待子代理','等待输入','本轮完成','长时间无更新',
  '等待活动记录','等待日志同步','未能读取活动记录','正在处理','等待进度更新',
  '已收到','明白了','未知','unknown','[已隐藏]','正文未公开'])
// Translate only an unambiguous, whole task label. Never claim a named task
// as evidence that a specific action succeeded.
const taskHints={
  simulation:'模拟逻辑',physics:'物理模拟',gameplay:'玩法逻辑',rendering:'画面渲染',
  fx:'特效制作',vfx:'视觉特效',effects:'特效制作',audio:'音频处理',animation:'动画制作',
  ui:'界面开发',frontend:'前端开发',backend:'后端开发',database:'数据库',
  docs:'文档编写',tests:'测试验证',testing:'测试验证',review:'代码审查',translation:'翻译'
}
function describeTask(n){
  const specific=value=>{
    const text=typeof value==='string'?value.trim().replace(/^长时间无更新\s*·\s*/,''):''
    const key=text.toLowerCase().replace(/[。.…\s]+$/,'')
    if(!key||genericActivity.has(key.replace(/^正在/,''))||genericActivity.has(key)||
       [n.task,n.name,n.path,n.status].some(s=>typeof s==='string'&&s.trim().toLowerCase()===key))return ''
    return text
  }
  const brief=specific(n.brief),work=specific(n.work),action=work||specific(n.activity)
  if(brief&&brief!==work)return {brief,extra:brief.includes(action)?'':action}
  const key=typeof n.task==='string'?n.task.trim().toLowerCase():''
  const hint=Object.hasOwn(taskHints,key)?taskHints[key]:''
  if(hint&&!action.includes(hint)){
    if(action)return {brief:hint+' · '+action,source:'任务类型按名称推测'}
    return {brief:hint+'（按名称推测）'}
  }
  return {brief:action}
}
const missingBrief=n=>isActive(n)||n.status==='pending'?'等待任务说明':'暂无结果摘要'
const access=location.hash.slice(1)
const nativePanel=window.sidebarPanel
let session=new URLSearchParams(location.search).get('session')||'', repo='', tab='overview', sessions, git, files, page=12, epoch=0
if(nativePanel) tab=nativePanel.tab
let timer, requestId=0, errors={}, visibleCount=50
let focusedAgent='',agentFilter='chat',detailRoot=''
const stamp=t=>t?new Date(t*1000).toLocaleString('zh-CN',{hour12:false}):'—'
const fmt=t=>Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:1}).format(t||0)
const empty=s=>`<div class="empty">${esc(s)}</div>`
const delta=(a,d)=>`<span class="plus">+${a}</span> <span class="minus">−${d}</span>`
function put(id,html){
  const el=$(id)
  if(el._html!==html){el.innerHTML=html;el._html=html}
}
function picker(id,items,value){
  put(id,items.map(([key,title])=>`<option value="${esc(key)}">${esc(title)}</option>`).join(''))
  $(id).value=value
  $(id).title=$(id).selectedOptions[0]?.text||''
  $(id).parentElement.hidden=!items.length
}
async function api(kind,id='',path='',before){
  if(nativePanel)return nativePanel.read(kind,id,path,before)
  const params=new URLSearchParams({id,path})
  if(before)params.set('before',before)
  const response=await fetch('/api/'+kind+'?'+params,{headers:{'X-Sidebar':access},signal:AbortSignal.timeout(15000)})
  if(response.status===403)throw Error('请用 Start.cmd 显示的完整本地链接打开。')
  const data=await response.json()
  if(!response.ok)throw Error(data.error||'读取失败')
  return data
}
function showTree(){
  const {nodes=[],tokens=0,warning}=sessions||{}
  if(nativePanel){
    $('boundTitle').textContent=$('boundTitle').title=nodes[0]?.task||''
    $('boundTitle').hidden=!nodes.length
    $('agentLimit').hidden=nativePanel.tab!=='agents'
  }else picker('session',(sessions?.sessions||[]).map(s=>[s.id,s.title]),sessions?.selected)
  const active=nodes.filter(n=>n.parent&&isActive(n)).length
  const count=$('agentCount')
  count.textContent=nodes.length?'活跃 '+active:''
  count.setAttribute('data-active',String(active>0))
  count.title=nodes.length?`运行中或等待中的子代理 ${active} 个，历史累计 ${nodes.length-1} 个，均不含主代理`:''
  $('usage').textContent=tokens?fmt(tokens)+' tokens':''
  $('usage').title='会话树累计用量（含历史轮次） '+tokens.toLocaleString()
  const shown=window.sidebarFeatures?.project(nodes)??nodes
  const children=new Map()
  for(const n of shown){
    if(!children.has(n.parent)) children.set(n.parent,[])
    children.get(n.parent).push(n)
  }
  function render(n,level=0){
    const color=n.parent?1+((nodes.indexOf(n)-1)%4):0
    const title=n.parent?`${n.task} · ${n.name}`:n.name
    const info=n.parent?describeTask(n):{extra:n.activity}
    const brief=n.parent?(info.brief||missingBrief(n)):''
    const sub=[info.extra,n.model].filter(Boolean).join(' · ')
    const kids=(children.get(n.id)||[]).map(c=>render(c,level+1)).join('')
    return `<div class="node"><button class="row" data-agent="${esc(n.id)}" title="${esc([n.path,brief,info.source,sub].filter(Boolean).join(' · '))}">
      <span class="avatar c${color}">${icon(!n.parent?'root':paths[n.task]?n.task:'code',18)}</span>
      <span class="txt"><strong>${esc(title)}</strong>${brief?`<span class="brief">${esc(brief)}</span>`:''}${sub?`<small>${esc(sub)}</small>`:''}</span>
      <span class="nodeMetrics"><span class="status ${esc(n.status)}">${esc(statusLabel(n))}</span><small data-clock="${esc(n.id)}"></small></span></button>
      ${kids?`<div class="${level<4?'children':''}">${kids}</div>`:''}</div>`
  }
  put('tree',nodes.length?(children.get('')||[]).map(n=>render(n)).join('')+
    (nodes.length===1?empty('此会话暂无子代理'):''):empty(warning||errors.sessions||'此工作区暂无本地会话'))
  window.sidebarFeatures?.draw(shown)
  if(focusedAgent)showActivity()
}
function lines(path){
  const i=path.lastIndexOf('/')
  return `<span class="txt"><strong>${esc(path.slice(i+1))}</strong>${i>=0?`<small>${esc(path.slice(0,i))}</small>`:''}</span>`
}
function historyView(commits){
  let lanes=[]
  const colors=['#79dabb','#a8bfff','#e1aaee','#ffd187']
  return commits.map(c=>{
    if(!lanes.includes(c.id))lanes.push(c.id)
    const col=lanes.indexOf(c.id), before=lanes.slice()
    lanes.splice(col,1)
    c.parents.forEach((p,i)=>{if(!lanes.includes(p))lanes.splice(col+i,0,p)})
    const x=i=>7+i*10
    const wire=(a,b,y,z)=>`<path d="M${x(a)} ${y} C${x(a)} ${y+13},${x(b)} ${z-13},${x(b)} ${z}" stroke="${colors[a%4]}" fill="none" stroke-width="1.6"/>`
    const graph=before.map((id,i)=>(id===c.id&&c===commits[0]?'':wire(i,i,0,26))+
      (id===c.id?c.parents.map(p=>wire(i,lanes.indexOf(p),26,52)).join(''):wire(i,lanes.indexOf(id),26,52))).join('')
    return `<div class="commit" title="${esc(c.subject)} · ${stamp(c.time)}"><svg width="${x(Math.max(before.length,lanes.length))}" height="52">${graph}<circle cx="${x(col)}" cy="26" r="4" fill="${colors[col%4]}" stroke="#18191b" stroke-width="1.5"/></svg><span class="txt"><strong>${esc(c.subject)}</strong><small>${esc(c.author)} · ${esc(stamp(c.time).split(' ')[0])}</small></span><span class="hash">${esc(c.id)}</span></div>`
  }).join('')
}
function setGit(data){
  const selected=data?.selected||''
  // Two chats can use the same repository. Never retain a preview or a
  // confirmation from the previous chat, even if the path still exists.
  if(repo!==selected||git?.scope!==data?.scope){
    files=null
    page=12
    visibleCount=50
    if(nativePanel&&git){
      ++requestId
      window.sidebarFeatures?.resetGit()
      document.querySelector('dialog').close()
      $('detailTitle').textContent=$('detail').textContent=''
    }
  }
  git=data
  repo=selected
}
function showRepo(){
  const browse=tab==='files', changes=git?.files||[], history=git?.commits||[]
  if(nativePanel){
    $('boundRepo').hidden=!git?.selected
    put('boundRepo',git?.selected?`${icon('files')}<span class="txt"><strong title="${esc(git.selected)}">${esc(git.selected)}</strong><small>${esc(git.reason)}</small></span>`:'')
    $('gitGuidance').hidden=!git?.guidance
    put('gitGuidance',git?.guidance?`${icon('root')}<span>${esc(git.guidance)}</span>`:'')
  }else picker('project',(git?.repos||[]).map(r=>[r,r]),git?.selected)
  $('gitHeading').textContent=browse?'已跟踪文件':'Git 变更'
  $('changeCount').textContent=browse?(files?.length??''):(git?.selected?changes.length:'')
  put('stats',browse||!changes.length?'':delta(changes.reduce((s,f)=>s+f.added,0),changes.reduce((s,f)=>s+f.deleted,0)))
  const missing=errors.git||git?.warning||(nativePanel?'正在识别当前对话的仓库…':'工作区未找到 Git 仓库')
  put('branch',git?.selected?`${icon('git',15)}<span>${esc(git.branch)}</span><span class="hash">${esc(git.head)}</span><span class="space"></span><small>↑ ${git.ahead}　↓ ${git.behind}</small>`:esc(missing))
  $('explorer').hidden=!browse||!git?.selected
  $('changes').hidden=browse||!git?.selected
  window.sidebarFeatures?.gitControls(browse,changes)
  $('history').hidden=browse||!history.length
  if(browse){showFiles();return}
  const list=changes.slice(0,visibleCount).map(f=>{
    const status=f.status.trim(), t=status==='??'?'U':status
    const tip=status==='??'?'未跟踪':(f.status[0]!==' '?'已暂存 ':'')+(f.status[1]!==' '?'未暂存':'')
    return `<button class="file" data-diff="${esc(f.path)}" title="${tip} · ${esc(f.path)}"><span class="tag ${['??','A'].includes(status)?'new':status==='D'?'del':''}">${esc(t)}</span>${lines(f.path)}<code>${delta(f.added,f.deleted)}</code></button>`
  }).join('')
  put('changes',(list||empty('工作区干净'))+(visibleCount<changes.length?'<button class="more" data-expand="files">更多变更</button>':''))
  const count=tab==='overview'?3:page
  put('history','<h3>近期提交</h3>'+historyView(history.slice(0,count))+(history.length>count?'<button class="more" data-expand="history">查看更多提交 ↓</button>':''))
}
function showFiles(){
  if(!files)return put('paths',empty(errors.files||'正在读取文件…'))
  const term=$('search').value.toLowerCase().trim()
  const tree=()=>({dirs:new Map(),items:[]})
  const root=tree()
  for(const path of files){
    if(!path.toLowerCase().includes(term))continue
    let current=root
    for(const name of term?[]:path.split('/').slice(0,-1)){
      if(!current.dirs.has(name))current.dirs.set(name,tree())
      current=current.dirs.get(name)
    }
    current.items.push(path)
  }
  const render=t=>Array.from(t.dirs,([name,dir])=>`<details><summary>${esc(name)}</summary><div>${render(dir)}</div></details>`).join('')+
    t.items.map(path=>`<button class="file" data-file="${esc(path)}" title="${esc(path)}">${icon('file')}${lines(term?path:path.split('/').pop())}</button>`).join('')
  put('paths',render(root)||empty('没有匹配的文件'))
}
function render(){
  putNav()
  $('agents').hidden=!['overview','agents'].includes(tab)
  $('repo').hidden=tab==='agents'
  showTree()
  showRepo()
}
function putNav(){
  document.querySelectorAll('nav button').forEach(el=>{
    el.classList.toggle('active',el.dataset.tab===tab)
    el.setAttribute('aria-pressed',String(el.dataset.tab===tab))
  })
}
let webAssets='',lastWebCheck=0,checking=false
async function checkWebView(manual){
  if(!manual&&Date.now()-lastWebCheck<15000)return
  lastWebCheck=Date.now()
  const assets=await Promise.all(['/','/style.css','/app.js','/features.js'].map(async url=>{
    const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(4000)})
    if(!response.ok)throw Error('界面文件读取失败')
    return response.text()
  }))
  const snapshot=assets.join('\0')
  if(!webAssets)webAssets=snapshot
  if(webAssets!==snapshot)return ()=>{location.reload();return true}
}
async function checkUpdate(manual,readOK=true){
  if(checking||document.hidden)return
  checking=true
  const notice=$('updateNotice')
  try{
    const apply=await (nativePanel?nativePanel.checkView(manual):checkWebView(manual))
    if(apply){
      if(document.hidden||document.querySelector('dialog[open]')||document.activeElement?.matches('input,textarea')){
        notice.textContent='界面有更新，结束当前操作后自动加载。'
        notice.hidden=false
        return
      }
      if(apply()){
        ++epoch
        clearTimeout(timer)
        return
      }
    }else if(manual&&readOK){
      $('time').textContent='已刷新 '+new Date().toLocaleTimeString('zh-CN',{hour12:false})
    }
    notice.hidden=true
  }catch{
    if(manual){
      notice.textContent='无法检查界面版本。请重新加载 better_sidebar 服务。'
      notice.hidden=false
    }
  }finally{checking=false}
}
function gitStatus(code){
  switch(code){
    case 'legacy':return '待重载'
    case 'outside':return '超出范围'
    case 'no_repo':return '无仓库'
    case 'ambiguous':return '多项目'
    default:return '等待匹配'
  }
}
async function refresh(manual=false){
  if(nativePanel?.tab==='git'&&document.hidden)return
  const current=++epoch
  let reconnecting=false
  clearTimeout(timer)
  $('refresh').disabled=true
  const read=async (kind,value)=>{
    try{
      const data=await api(kind,value,kind==='sessions'?focusedAgent:'')
      if(current!==epoch)return
      delete errors[kind]
      if(kind==='sessions'){
        if(focusedAgent&&data.selected===detailRoot&&sessions?.selected===detailRoot)
          mergeChat(sessions.detail,data.detail)
        sessions=data
        if(data.warning)errors.sessions=data.warning
        if(!nativePanel&&data.selected)session=data.selected
        if(detailRoot && detailRoot!==data.selected)closeAgent()
      }else if(kind==='git')setGit(data)
      else files=data
    }catch(e){
      if(current!==epoch)return
      reconnecting=!!e.transient
      errors[kind]=e.message==='Failed to fetch'?'本地服务已断开，请运行 Start.cmd。':e.message
      if(kind==='git')setGit(null)
      if(kind==='sessions'){sessions=null;closeAgent()}
      if(kind==='files')files=null
    }
  }
  const reads=[]
  if(tab==='agents'||tab==='overview')reads.push(read('sessions',nativePanel?'':session))
  else delete errors.sessions
  if(tab!=='agents')reads.push(read('git',nativePanel?'':repo))
  else delete errors.git
  await Promise.all(reads)
  if(current!==epoch)return
  if(tab==='files'&&repo)await read('files',repo)
  else delete errors.files
  if(current!==epoch)return
  const error=Object.values(errors)[0]
  const unbound=nativePanel?.tab==='git'&&!repo&&!error
  $('live').textContent=reconnecting?'重连中':error?'读取异常':unbound?gitStatus(git?.code):'实时'
  $('live').className=reconnecting||unbound?'waiting':error?'error':'ok'
  $('live').title=error||git?.warning||'每 4 秒刷新'
  $('time').textContent='上次检查 '+new Date().toLocaleTimeString('zh-CN',{hour12:false})
  $('refresh').disabled=false
  render()
  timer=setTimeout(refresh,document.hidden||git?.code==='legacy'?30000:4000)
  if(!error||nativePanel?.tab==='git'&&manual===true)checkUpdate(manual===true,!error)
}
function switchTab(name){
  tab=name
  render()
  window.scrollTo(0,0)
  refresh()
}
function detail(title){
  $('detailTitle').textContent=title
  $('detail').textContent=''
  document.querySelector('dialog').showModal()
  $('detail').scrollTop=0
  $('detail').scrollLeft=0
  return ++requestId
}
async function preview(kind,path){
  const requestedRepo=repo
  const id=detail(path.split('/').pop())
  $('detail').innerHTML=empty('正在加载…')
  try{
    const data=await api(kind,repo,path)
    if(id!==requestId||requestedRepo!==repo)return
    const pre=document.createElement('pre')
    if(kind==='file')pre.textContent=data||'空文件'
    else pre.innerHTML=data.split('\n').map(line=>`<span class="${line.startsWith('+')?'plus':line.startsWith('-')?'minus':line.startsWith('@@')?'hash':''}">${esc(line)}</span>`).join('')
    $('detail').replaceChildren(pre)
    if(kind==='diff')window.sidebarFeatures?.fileActions(path)
  }catch(e){
    if(id===requestId)$('detail').innerHTML=empty(e.message)
  }
}
function agentInfo(id){
  const node=sessions?.nodes.find(n=>n.id===id)
  if(!node)return
  detailRoot=sessions.selected
  if(node.parent){
    focusedAgent=id
    agentFilter='chat'
    document.querySelector('dialog').classList.add('activity')
    detail(node.name+' · '+node.task)
    $('detail').innerHTML=empty('正在读取此代理的对话…')
    refresh()
    return
  }
  detail(node.name)
  const entries=[['任务',node.task],['层级',node.path],['模型',node.model||'未记录'],['状态',statusLabel(node)],['最近活动',node.activity],['本轮开始',stamp(node.started)],['最后更新',stamp(node.updated)],['累计 Tokens',node.tokens.toLocaleString()]]
  $('detail').innerHTML=entries.map(([k,v])=>`<p><small>${k}</small><br>${esc(v)}</p>`).join('')
}
function closeAgent(){
  if(!detailRoot)return
  const dialog=document.querySelector('dialog')
  dialog.close()
  dialog.classList.remove('activity')
  $('detail').replaceChildren()
  $('detail')._html=null
  detailRoot=focusedAgent=''
}
// Pages use absolute indices from the start of this one agent's conversation.
// Keep already loaded messages as the live window advances on refresh.
function mergeChat(older,newer){
  if(!older?.chat||!newer?.chat||older.id!==newer.id||
     older.earlier>=newer.earlier||older.earlier+older.chat.length<newer.earlier||
     older.chatTotal>newer.chatTotal)return
  newer.chat=older.chat.slice(0,newer.earlier-older.earlier).concat(newer.chat)
  newer.earlier=older.earlier
}
async function earlierChat(button){
  const agent=focusedAgent,root=detailRoot,view=requestId
  const before=sessions?.detail?.earlier
  if(!before||!agent||!root||button.disabled)return
  button.disabled=true
  button.textContent='正在读取…'
  try{
    const data=await api('sessions',root,agent,before)
    if(view!==requestId||agent!==focusedAgent||root!==detailRoot||
       root!==sessions?.selected||data.selected!==root||sessions.detail?.id!==agent)return
    if(data.detail?.id!==agent||!(data.detail.earlier<before))throw Error()
    mergeChat(data.detail,sessions.detail)
    if(agentFilter==='chat')showActivity(true)
  }catch{
    button.disabled=false
    button.textContent='读取失败，点击重试'
  }
}
// Render only a small, escaped subset of Markdown. Incoming HTML, links and
// images must never load resources or create interactive elements.
function chatText(text){
  const lines=[],code=[]
  let fence=''
  function closeCode(){
    lines.push(`<details class="chatCode"><summary>代码 · ${code.length} 行</summary><pre>${esc(code.join('\n'))}</pre></details>`)
    code.length=0
    fence=''
  }
  for(const line of text.split(/\r?\n/)){
    if(fence){
      if(line.trim()===fence)closeCode()
      else code.push(line)
      continue
    }
    const marker=line.match(/^\s*(`{3,}|~{3,})[^`~]*$/)
    if(marker){fence=marker[1];continue}
    const inline=esc(line.replace(/^[-*] /,'• '))
      .replace(/`([^`]+)`|\*\*([^*]+)\*\*/g,(_,literal,bold)=>
        literal?`<code>${literal}</code>`:`<strong>${bold}</strong>`)
    lines.push(inline.replace(/^#{1,6}\s+(.+)$/,'<strong>$1</strong>'))
  }
  if(fence)closeCode()
  return lines.join('\n')
}
function chatFeed(data,node){
  // The first task was stored separately by previous versions of the service.
  const messages=data.chat??data.events.filter(e=>e.kind==='message'||e.kind==='reply')
  if(!data.chat&&(data.prompt||data.summary)){
    messages.unshift({kind:'message',label:data.prompt?'主代理':'任务摘要',text:data.prompt||data.summary})
  }
  const older=data.earlier>0?'<button class="more" data-older="1">查看更早的对话</button>':''
  // A running older MCP process can still return placeholders in events after a UI refresh.
  const visible=[],hidden=[]
  for(const e of messages){
    const legacy=!data.chat&&e.kind==='message'&&['任务指令','收到协作消息'].includes(e.label)
    if(e.unavailable||!e.text?.trim()||(legacy&&['正文未公开','正文不可见','正文已加密','[已隐藏]'].includes(e.text.trim())))hidden.push(e)
    else visible.push(e)
  }
  const folded=hidden.length?`<details class="chatHidden"><summary>另有 ${hidden.length} 条协作记录</summary>
    <p>本机记录中没有可读的消息正文，仅显示收发时间和参与者。</p>${hidden.map(e=>
    `<div>${esc(e.time?new Date(e.time).toLocaleTimeString('zh-CN',{hour12:false}):'')}　${esc(e.label)}</div>`).join('')}</details>`:''
  const feed=visible.map(e=>{
    const own=e.kind==='reply'
    const name=data.chat?e.label:own?node.name:e.label==='用户消息'?'你':e.label
    const time=e.time?new Date(e.time):null
    const clock=time?`<time title="${esc(time.toLocaleString('zh-CN'))}">${esc(time.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}))}</time>`:''
    return `<article class="chatTurn ${own?'reply':'message'}">
      <div class="author"><strong>${esc(name||(own?node.name:'主代理'))}</strong>${clock}</div>
      <div class="chatBody" dir="auto">${chatText(e.text||'')}</div>
    </article>`
  }).join('')
  return older+folded+(feed||empty(isActive(node)?'正在等待 '+node.name+' 回复…':'暂无可显示的对话'))
}
function toolFeed(data){
  const feed=data.events.filter(e=>e.kind==='event'||e.kind==='tool').map(e=>{
    const t=e.time?new Date(e.time).toLocaleTimeString('zh-CN',{hour12:false}):''
    const head=`<span>${esc(e.label)}</span><small>${esc(t)}</small>`
    if(e.kind==='tool')return `<details class="op ${esc(e.status)}"><summary>${head}</summary><div class="bodyText">${esc(e.text)}</div></details>`
    return `<div class="line event">${head}</div>`
  }).join('')
  return (data.omitted?empty('已省略较早的 '+data.omitted+' 条记录'):'')+(feed||empty('暂无执行记录'))
}
function showActivity(older=false){
  const panel=$('detail'), data=sessions?.detail
  const node=sessions?.nodes.find(n=>n.id===focusedAgent)
  if(!node||!data||data.id!==focusedAgent||sessions.selected!==detailRoot){
    put('detail',empty('当前对话中没有这个子代理。'))
    return
  }
  const chatting=agentFilter==='chat'
  const filters=[['chat','对话'],['tools','执行记录']].map(([value,name])=>
    `<button data-filter="${value}" aria-pressed="${agentFilter===value}">${name}</button>`).join('')
  const html=`<div class="agentView"><div class="agentToolbar">
    <div class="agentState"><span class="status ${esc(node.status)}" title="${esc(node.activity)}">${esc(statusLabel(node))}</span>
      <small data-clock="${esc(node.id)}"></small><span class="agentModel">${esc(node.model)}</span>
      <small>${fmt(node.tokens)} tokens</small></div>
    <div class="filters">${filters}</div></div>
    <div class="agentFeed">${chatting?chatFeed(data,node):toolFeed(data)}</div>
    <div class="actionRow"><button data-order="message">发消息</button><button data-order="follow">追加任务</button>${isActive(node)?'<button data-order="stop">请求停止</button>':''}${window.sidebarFeatures?.canFold(node)?`<button data-fold-agent="${esc(node.id)}">收起</button>`:''}</div>
    </div>`
  if(panel._html===html)return
  const changed=!panel.querySelector(`[data-filter="${agentFilter}"][aria-pressed="true"]`)
  const height=panel.scrollHeight
  const scroll=panel.scrollTop
  const follow=changed?chatting:height-scroll-panel.clientHeight<32
  const expanded=new Set(Array.from(panel.querySelectorAll('details[open]'),d=>d.textContent))
  put('detail',html)
  for(const op of panel.querySelectorAll('details'))op.open=expanded.has(op.textContent)
  if(older)panel.scrollTop=scroll+panel.scrollHeight-height
  else panel.scrollTop=follow?panel.scrollHeight:changed?0:scroll
}
$('refresh').innerHTML=icon('refresh',17)
$('repoIcon').innerHTML=icon('files')
$('chatIcon').innerHTML=icon('chat')
document.querySelector('nav').innerHTML=Object.entries(tabs).map(([key,label])=>`<button data-tab="${key}">${icon(key)}${label}</button>`).join('')
if(!nativePanel)$('session').onchange=e=>{
  session=e.target.value
  const url=new URL(location.href)
  url.searchParams.set('session',session)
  history.replaceState(null,'',url)
  refresh()
}
if(!nativePanel)$('project').onchange=e=>{
  repo=e.target.value
  files=git=null
  page=12
  visibleCount=50
  $('search').value=''
  render()
  refresh()
}
$('search').oninput=showFiles
$('refresh').onclick=()=>refresh(true)
$('close').onclick=()=>document.querySelector('dialog').close()
document.querySelector('dialog').addEventListener('close',()=>{
  if(detailRoot){closeAgent();refresh()}
})
document.addEventListener('click',event=>{
  const d=event.target.closest('button')?.dataset
  if(!d)return
  if(d.tab)switchTab(d.tab)
  if(d.agent)agentInfo(d.agent)
  if(d.older)earlierChat(event.target.closest('button'))
  if(d.filter){agentFilter=d.filter;showActivity()}
  if(d.diff)preview('diff',d.diff)
  if(d.file)preview('file',d.file)
  if(d.expand==='history'){
    if(tab==='overview')switchTab('git')
    else {page+=15;showRepo()}
  }
  if(d.expand==='files'){visibleCount+=50;showRepo()}
})
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()})
if(nativePanel){
  $('session').parentElement.remove()
  $('project').parentElement.remove()
  document.querySelector('.bar strong').textContent=tabs[tab]==='代理'?'子代理':'Git'
  document.querySelector('nav').hidden=true
  $('agents').hidden=tab!=='agents'
  $('repo').hidden=tab==='agents'
}
if(nativePanel)document.addEventListener('visibilitychange',()=>{
  if(document.hidden){
    ++epoch
    clearTimeout(timer)
    if(nativePanel.tab==='git'){
      delete errors.git
      setGit(null)
      render()
      return
    }
    closeAgent()
    sessions=null
    render()
    put('tree',empty('正在同步当前对话…'))
  }
})
putNav()
refresh()

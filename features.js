'use strict'
;(()=>{
  const svg=$('map'),box=$('actionBox'),content=$('actionContent'),note=$('actionNote')
  let graph=true,root='',scale=1,ox=0,oy=0,width=1,height=1,active=null,lastNodes=[]
  const moved=new Map()
  // Keep preferences local to this panel and thread. A parent stays visible
  // while any descendant needs attention or has been explicitly restored.
  const choices=new Map()
  const settled=n=>n.status==='done'||n.status==='stopped'
  const recent=n=>n.completed||n.updated||0
  function groupAgents(nodes,prefs){
    const byId=new Map(nodes.map(n=>[n.id,n]))
    const shown=new Set()
    function show(n){
      while(n&&!shown.has(n.id)){
        shown.add(n.id)
        n=byId.get(n.parent)
      }
    }
    const ended=[]
    for(const n of nodes){
      const option=prefs.get(n.id)
      if(!n.parent||!settled(n)){
        prefs.delete(n.id)
        show(n)
        continue
      }
      if(option?.hide && option.started!==n.started)prefs.delete(n.id)
      ended.push(n)
    }
    ended.sort((a,b)=>recent(b)-recent(a))
    for(const n of ended){
      if(shown.size>=4)break
      if(!prefs.get(n.id)?.hide)show(n)
    }
    // Manual restores add to the default view, never displace another card.
    for(const n of ended)if(prefs.get(n.id)?.show)show(n)
    return {visible:nodes.filter(n=>shown.has(n.id)),hidden:ended.filter(n=>!shown.has(n.id))}
  }
  function project(nodes){
    const id=nodes[0]?.id
    const drawer=$('foldedAgents')
    if(root!==id)drawer.open=false
    if(!id){
      drawer.hidden=$('foldBar').hidden=true
      put('foldRows','')
      $('foldPreview').textContent=''
      return nodes
    }
    if(!choices.has(id))choices.set(id,new Map())
    const {visible,hidden}=groupAgents(nodes,choices.get(id))
    const parents=new Set(visible.map(n=>n.parent))
    $('foldBar').hidden=!visible.some(n=>n.parent&&settled(n)&&!parents.has(n.id))
    $('shownAgents').textContent='显示 '+(visible.length-1)+' / '+(nodes.length-1)+' 个子代理'
    drawer.hidden=!hidden.length
    if(!hidden.length)drawer.open=false
    $('foldCount').textContent='已收起 · '+hidden.length
    $('foldPreview').textContent=hidden.slice(0,3).map(n=>n.brief||n.task).join(' · ')+(hidden.length>3?' …':'')
    put('foldRows',hidden.map(n=>`<div class="foldItem">
      <button class="foldInfo txt" data-agent="${esc(n.id)}" title="${esc(n.path)}">
        <small>${esc(n.task)} · ${esc(n.name)} · ${esc(statusLabel(n))}</small>
        <span class="brief">${esc(n.brief||n.activity)}</span>
      </button>
      <div class="foldActions"><button data-show-agent="${esc(n.id)}">放回</button>
      <button data-follow-agent="${esc(n.id)}">追加任务</button></div>
    </div>`).join(''))
    return visible
  }
  $('foldDone').onclick=()=>{
    if(!root||sessions?.selected!==root)return
    const prefs=choices.get(root)
    for(const n of sessions.nodes){
      if(n.parent&&settled(n))prefs.set(n.id,{hide:true,started:n.started})
    }
    showTree()
  }
  $('foldRows').onclick=e=>{
    const d=e.target.closest('button')?.dataset
    const id=d?.showAgent||d?.followAgent
    if(!id||!root||sessions?.selected!==root||!sessions.nodes.some(n=>n.id===id))return
    if(d.followAgent){compose('follow',id);return}
    choices.get(root).set(id,{show:true})
    showTree()
  }
  function canFold(n){
    return n.parent&&settled(n)&&lastNodes.some(v=>v.id===n.id)&&!lastNodes.some(v=>v.parent===n.id)
  }
  function foldOne(id){
    const node=sessions?.nodes.find(n=>n.id===id)
    if(!root||sessions?.selected!==root||!node||!canFold(node))return
    choices.get(root).set(id,{hide:true,started:node.started})
    closeAgent()
    showTree()
  }
  const statusColor={waiting:'#efd186',input:'#efd186',stale:'#efd186',done:'#a6bdff',
    stopped:'#ffa78f',unavailable:'#ffa78f',error:'#ff9399'}
  const measure=document.createElement('canvas').getContext('2d')
  const family=getComputedStyle(svg).fontFamily
  function wrapLabel(text,lines,size,weight,limit=118){
    measure.font=weight+' '+size+'px '+family
    const width=s=>measure.measureText(s).width
    if(width(text)<=limit)return [text]
    const chars=Array.from(text),rows=[]
    if(lines===2){
      const target=Math.min(limit,width(text)/2)
      let split=1
      while(split<chars.length&&width(chars.slice(0,split+1).join(''))<=limit){
        if(width(chars.slice(0,split).join(''))>=target)break
        split++
      }
      // Keep short phrases together when a conjunction is near the midpoint.
      const join=[split,split+1,split-1,split+2,split-2].find(i=>
        i>1 && /[和与并及、]/.test(chars[i]) && width(chars.slice(0,i).join(''))<=limit &&
        width(chars.slice(i).join(''))<=limit)
      if(join)split=join
      const space=chars.slice(0,split).lastIndexOf(' ')
      if(space>split/2 && /[a-z0-9]/i.test(chars[split-1]+chars[split]) &&
         width(chars.slice(space+1).join(''))<=limit)split=space+1
      if(/[、，。；：！？]/.test(chars[split])){
        if(width(chars.slice(0,split+1).join(''))<=limit)split++
        else if(split>1)split--
      }
      rows.push(chars.splice(0,split).join('').trim())
    }
    let tail=chars.join('').trim()
    if(width(tail)>limit){
      while(chars.length && width(chars.join('')+'…')>limit)chars.pop()
      tail=chars.join('').trim()+'…'
    }
    return [...rows,tail]
  }
  function clocks(){
    const lookup=new Map((sessions?.nodes||lastNodes).map(n=>[n.id,n]))
    for(const el of document.querySelectorAll('[data-clock]')){
      const n=lookup.get(el.dataset.clock)
      if(!n?.started)continue
      if(['pending','unavailable','unknown'].includes(n.status)){el.textContent='';continue}
      const end=isActive(n)?Date.now()/1000:n.completed||n.updated
      const duration=Math.max(0,Math.floor(end-n.started))
      const formatted=[Math.floor(duration/3600),Math.floor(duration/60)%60,duration%60].map(x=>String(x).padStart(2,'0'))
      el.textContent=formatted.slice(duration<3600?1:0).join(':')
    }
  }
  const clockTimer=setInterval(clocks,1000)
  function frame(){
    svg.setAttribute('viewBox',`${ox} ${oy} ${svg.clientWidth/scale} ${svg.clientHeight/scale}`)
  }
  let autoSize=true,lastWidth=0
  function fit(){
    if(!svg.clientWidth||!lastNodes.length)return
    autoSize=true
    moved.clear()
    paint()
    lastWidth=svg.clientWidth
    scale=Math.min(1.28,svg.clientWidth/width)
    svg.style.height=Math.ceil(height*scale)+'px'
    ox=(width-svg.clientWidth/scale)/2
    oy=0
    frame()
  }
  function zoom(factor,x=svg.clientWidth/2,y=svg.clientHeight/2){
    autoSize=false
    const next=Math.max(.32,Math.min(3.5,scale*factor))
    ox+=x*(1/scale-1/next)
    oy+=y*(1/scale-1/next)
    scale=next
    frame()
  }
  const cardHeight=id=>id===root?86:110
  function verticalLayout(nodes,available){
    const kids=new Map(),coords=new Map()
    for(const n of nodes){
      if(!kids.has(n.parent))kids.set(n.parent,[])
      kids.get(n.parent).push(n)
    }
    // A central spine feeds pairs of siblings. For a narrow panel or a tree
    // branching at several levels, use indented lanes instead of shrinking text.
    const paired=available>=270&&nodes.filter(n=>kids.get(n.id)?.length>1).length===1
    let right=0
    function place(n,x,y,rail=null){
      const children=kids.get(n.id)||[]
      coords.set(n.id,{x,y,rail})
      right=Math.max(right,x+146)
      let bottom=y+cardHeight(n.id)
      if(children.length===1)return place(children[0],x,bottom+24)
      if(paired){
        for(let i=0;i<children.length;i+=2){
          const top=bottom+28
          if(!children[i+1])bottom=place(children[i],x,top)
          else bottom=Math.max(place(children[i],x-80,top),place(children[i+1],x+80,top))
        }
      }else{
        for(const child of children)bottom=place(child,x+20,bottom+20,x+6)
      }
      return bottom
    }
    const bottom=place(nodes[0],paired?88:8,12)
    return {coords,width:right,height:bottom+12}
  }
  function paint(){
    if(active||!graph||!lastNodes.length)return
    const layout=verticalLayout(lastNodes,svg.clientWidth)
    width=layout.width
    height=layout.height
    const coords=layout.coords
    for(const [id,pos] of moved)coords.set(id,pos)
    const links=[],cards=[]
    for(const n of lastNodes){
      const p=coords.get(n.parent),pos=coords.get(n.id)
      if(!pos)continue
      const {x,y}=pos, color=statusColor[n.status]||(isActive(n)?'#75dfbb':'#aaa')
      if(p){
        const from=p.x+69,to=x+69,base=p.y+cardHeight(n.parent)
        const route=moved.has(n.id)||moved.has(n.parent)
          ?`M${from} ${base} C${from} ${(base+y)/2} ${to} ${(base+y)/2} ${to} ${y}`
          :pos.rail!=null?`M${p.x+12} ${base} Q${pos.rail} ${base} ${pos.rail} ${base+8} V${y+cardHeight(n.id)/2-8} q0 8 8 8 H${x}`
          :from===to?`M${from} ${base} V${y}`
          :`M${from} ${base} V${y-14} H${to} V${y}`
        links.push(`<path d="${route}" stroke="${color}" stroke-opacity=".6" fill="none" stroke-width="1.6" stroke-linejoin="round"/>`)
      }
      const task=p?n.task||'子任务':'主代理'
      const agent=p?n.name||'子代理':'Codex'
      const status=statusLabel(n)
      const brief=p?(n.brief?.trim()||(n.activity!==status&&n.activity)||
        (settled(n)?'暂无结果摘要':'等待进度更新')):''
      const rows=brief?wrapLabel(brief,2,11,400):[]
      const title=[status,task,brief,agent,n.activity!==brief&&n.activity!==status&&n.activity].filter(Boolean).join(' · ')
      cards.push(`<g transform="translate(${x} ${y})" role="button" tabindex="0" data-node="${esc(n.id)}" aria-label="${esc(title)}">
        <title>${esc(title)}</title>
        <rect width="138" height="${cardHeight(n.id)}" rx="10" fill="${p?'#25292f':'#203530'}" stroke="${p?'#434a54':'#3a7864'}"/>
        <circle cx="13" cy="16" r="3.5" fill="${color}"/>
        <text x="23" y="20" fill="${color}" font-size="11">${esc(status)}</text>
        <text x="128" y="20" text-anchor="end" fill="#acb5c0" font-size="10.5" data-clock="${esc(n.id)}"></text>
        <text data-field="task" x="10" y="${p?41:48}" font-weight="600" fill="#f3f6f9" font-size="12">${esc(wrapLabel(task,1,12,600)[0])}</text>
        ${rows.map((line,i)=>`<text data-field="brief" x="10" y="${58+i*15}" fill="#c7cfd9" font-size="11">${esc(line)}</text>`).join('')}
        ${p?`<path d="M10 82H128" stroke="#3b424b"/>
        <path d="M18 93a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M11 101c0-5 9-5 9 0" stroke="#adb7c4" stroke-width="1.2" stroke-linecap="round" fill="none"/>`:''}
        <text data-field="agent" x="${p?26:10}" y="${p?100:75}" fill="#adb7c4" font-size="11">${esc(wrapLabel(agent,1,11,400,p?102:118)[0])}</text>
      </g>`)
    }
    put('map',links.join('')+cards.join(''))
    clocks()
  }
  let signature=''
  function draw(nodes){
    lastNodes=nodes
    const id=nodes[0]?.id||''
    if(root!==id){
      root=id
      moved.clear()
      active=null
      signature=''
      clearNotice()
      if(box.open&&box.dataset.mode==='agent')box.close()
    }
    $('viewBar').hidden=!id
    $('tree').hidden=graph&&!!id
    $('topology').hidden=!graph||!id
    $('mapView').setAttribute('aria-pressed',String(graph))
    $('listView').setAttribute('aria-pressed',String(!graph))
    if(graph&&id){
      const next=nodes.map(n=>n.id).join()
      if(signature!==next){signature=next;fit()}
      else paint()
    }
    clocks()
  }
  $('mapView').onclick=()=>{graph=true;draw(lastNodes)}
  $('listView').onclick=()=>{graph=false;draw(lastNodes)}
  $('fitMap').onclick=fit
  $('zoomIn').onclick=()=>zoom(1.2)
  $('zoomOut').onclick=()=>zoom(1/1.2)
  const resizer=new ResizeObserver(()=>{
    if(!graph||!svg.clientWidth||!lastNodes.length)return
    if(lastWidth!==svg.clientWidth&&autoSize)fit()
    else frame()
  })
  resizer.observe(svg)
  function scrollVertical(e,overMap=true){
    // Some Chromium hosts translate Shift + wheel to a horizontal wheel event.
    const delta=e.deltaY||e.deltaX
    if(!delta)return
    e.preventDefault()
    const page=document.scrollingElement||document.documentElement
    // Speed up wheel notches while keeping small trackpad deltas precise.
    // A page-mode event already moves a full screen.
    const raw=delta*(e.deltaMode===1?16:e.deltaMode===2?page.clientHeight:1)
    const pixels=e.deltaMode===2?raw:raw*(1+1.5*Math.min(1,Math.abs(raw)/40))
    const pageRange=Math.max(0,page.scrollHeight-page.clientHeight)
    let remaining=pixels
    if(overMap&&graph&&svg.clientHeight&&lastNodes.length){
      // Zoom changes the SVG viewBox, not the document's scroll height.
      const viewport=svg.clientHeight/scale
      let top=0,bottom=height
      for(const [id,pos] of moved){
        top=Math.min(top,pos.y-12)
        bottom=Math.max(bottom,pos.y+cardHeight(id)+12)
      }
      const limit=Math.max(top,bottom-viewport)
      // Even a fitted graph with little page overflow can move by half a
      // viewport (up to 180 CSS px). Reverse from the margin back to the edge.
      const travel=Math.min(180,svg.clientHeight*.5,(bottom-top)*scale*.5)
      const slack=Math.max(0,(travel-pageRange)/scale-(limit-top))
      const low=oy>limit?limit:top-slack,high=oy<top?top:limit+slack
      const shift=pixels>0?Math.min(pixels/scale,Math.max(0,high-oy)):
        Math.max(pixels/scale,Math.min(0,low-oy))
      if(Math.abs(shift*scale)>=.01){
        oy+=shift
        remaining-=shift*scale
        frame()
      }
    }
    if(pageRange&&Math.abs(remaining)>=.5)page.scrollTop+=remaining
  }
  svg.addEventListener('wheel',e=>{
    if(e.shiftKey||(!e.deltaY&&e.deltaX))return scrollVertical(e)
    if(!e.deltaY)return
    e.preventDefault()
    const rect=svg.getBoundingClientRect()
    const step=e.deltaMode===0?Math.min(1,Math.abs(e.deltaY)/80):1
    zoom(1.12**(-Math.sign(e.deltaY)*step),e.clientX-rect.left,e.clientY-rect.top)
  },{passive:false})
  $('agents').addEventListener('wheel',e=>{
    if(e.shiftKey&&!e.defaultPrevented&&!svg.contains(e.target))scrollVertical(e,false)
  },{passive:false})
  svg.onpointerdown=e=>{
    if(e.button!==0||active)return
    const node=e.target.closest('[data-node]')
    const point=node?.transform.baseVal[0].matrix
    active={pid:e.pointerId,node,id:node?.dataset.node,x:e.clientX,y:e.clientY,startX:point?.e??ox,startY:point?.f??oy}
    svg.setPointerCapture(e.pointerId)
  }
  svg.onpointermove=e=>{
    const a=active
    if(!a||a.pid!==e.pointerId)return
    const dx=(e.clientX-a.x)/scale,dy=(e.clientY-a.y)/scale
    if(!a.drag&&Math.hypot(dx,dy)*scale<4)return
    a.drag=true
    autoSize=false
    if(a.node){
      moved.set(a.id,{x:a.startX+dx,y:a.startY+dy})
      active=null;paint();active=a
    }else{ox=a.startX-dx;oy=a.startY-dy;frame()}
  }
  svg.onpointerup=e=>{
    const a=active
    if(!a||a.pid!==e.pointerId)return
    active=null
    if(!a.drag&&a.id)agentInfo(a.id)
    else paint()
  }
  svg.onpointercancel=()=>{active=null;paint()}
  svg.onkeydown=e=>{if(['Enter',' '].includes(e.key)&&e.target.dataset.node){e.preventDefault();agentInfo(e.target.dataset.node)}}

  function open(mode,title,html){
    box.dataset.mode=mode
    $('actionTitle').textContent=title
    content.innerHTML=html
    note.textContent=''
    $('actionButtons').replaceChildren()
    if(!box.open)box.showModal()
    content.scrollTop=0
  }
  let operation=0
  box.onclose=()=>{
    if(box.open)return
    operation++
    content.replaceChildren()
    $('actionButtons').replaceChildren()
  }
  $('cancelAction').onclick=()=>box.close()
  function button(label,fn,primary=false){
    const el=document.createElement('button')
    el.textContent=label
    if(primary)el.className='primary'
    el.onclick=async()=>{
      if(el.disabled||el.hidden)return
      const generation=operation
      el.disabled=true
      note.textContent=''
      try{await fn(el)}
      catch(err){if(generation===operation)note.textContent=err.message}
      finally{el.disabled=false}
    }
    $('actionButtons').append(el)
    return el
  }
  let notice=null,noticeTimer
  function clearNotice(){
    if(!notice)return
    clearTimeout(noticeTimer)
    notice.parentElement?.removeEventListener('close',clearNotice)
    notice.remove()
    notice=null
  }
  function deliveryNotice(message){
    clearNotice()
    const host=document.querySelector('dialog.activity[open]')||document.body
    notice=document.createElement('div')
    notice.setAttribute('role','status')
    notice.style.cssText='position:fixed;bottom:12px;left:10px;right:10px;z-index:5;margin:auto;max-width:380px;padding:10px 12px;background:#203832;color:var(--mint);border:1px solid #31574e;border-radius:9px;box-shadow:0 4px 18px #0005;pointer-events:none'
    notice.textContent=message
    host.append(notice)
    host.addEventListener('close',clearNotice,{once:true})
    noticeTimer=setTimeout(clearNotice,8000)
  }
  const orders={assign:'分派任务',message:'发送消息',follow:'追加任务',stop:'请求停止'}
  function compose(kind,targetId=focusedAgent){
    const n=sessions?.nodes.find(node=>node.id===(kind==='assign'?root:targetId))
    if(!n||!root||sessions.selected!==root)return
    clearNotice()
    const gen=++operation
    const target=kind==='assign'?'主代理':`${n.name} · ${n.path}`
    const context=root
    const current=()=>gen===operation&&box.open&&root===context&&sessions?.selected===context
    const prompt=kind==='assign'?'请在当前对话中创建一个子代理，分派以下任务：':
      `请仅对当前对话中路径为 ${n.path}、名称为 ${n.name} 的子代理${kind==='stop'?'停止其当前任务，保留已完成的修改并报告状态。':kind==='follow'?'追加以下任务：':'转达以下消息：'}`
    open('agent',orders[kind],`<small>目标 · ${esc(target)}</small><p>${esc(prompt)}</p>`+
      (kind==='stop'?'':'<textarea id="orderText" maxlength="3500" rows="5" placeholder="输入具体要求…" aria-label="指令内容"></textarea>')+
      '<small>主对话忙时会排队。想立即引导本轮，请复制指令后在主输入框使用单次引导快捷键。</small>')
    const input=$('orderText')
    let manualCopy,unconfirmed=false
    if(input)input.oninput=()=>{manualCopy?.remove();manualCopy=null;note.textContent=''}
    const text=()=>{
      if(!current()||!sessions.nodes.some(v=>v.id===n.id))throw Error('对话已改变，请重新选择目标。')
      const body=input?.value.trim()
      if(kind!=='stop'&&!body)throw Error('请先输入具体要求。')
      return prompt+(body?'\n'+body:'')
    }
    const guide='粘贴到主输入框，用单次引导快捷键发送（设置 → 通用 → 后续消息行为可查看）。'
    const caution='请先检查主对话和队列，避免重复发送。'
    const copy=button('复制引导',async()=>{
      const value=text()
      const hint=unconfirmed?caution:guide
      if(send)send.disabled=true
      try{
        await navigator.clipboard.writeText(value)
      }catch{
        if(!current())return
        if(send)send.disabled=false
        if(value!==text())return
        if(!manualCopy){
          manualCopy=document.createElement('textarea')
          manualCopy.readOnly=true
          manualCopy.setAttribute('aria-label','待复制的完整指令')
          content.append(manualCopy)
        }
        manualCopy.value=value
        manualCopy.focus()
        manualCopy.select()
        note.textContent='按 Ctrl+C 复制。'+hint
        return
      }
      if(!current())return
      if(send)send.disabled=false
      if(value!==text())return
      box.close()
      deliveryNotice('已复制。'+hint)
    })
    const send=nativePanel&&button('交给主对话',async el=>{
      const value=text()
      if(input)input.readOnly=true
      copy.disabled=true
      note.textContent='正在提交，请勿重复发送…'
      try{
        await nativePanel.message(value)
      }catch(err){
        if(!current())return
        copy.disabled=false
        if(err?.notSent){
          if(input)input.readOnly=false
          note.textContent=(err.message||'未发送。')+' 可重试或复制引导。'
        }else{
          unconfirmed=true
          el.hidden=true
          note.textContent='客户端未确认发送。'+caution
        }
        return
      }
      if(!current())return
      box.close()
      deliveryNotice('已交给主对话。若已排队，等「引导」按钮亮起后即可点击。请勿重复发送。')
    },true)
    input?.focus()
  }
  $('assign').onclick=()=>compose('assign')
  async function gitRequest(payload){
    const data=nativePanel?await nativePanel.operate(payload):await (await fetch('/api/git-action',{
      method:'POST',headers:{'X-Sidebar':access,'Content-Type':'application/json'},body:JSON.stringify(payload),signal:AbortSignal.timeout(50000)
    })).json()
    if(data.error||(!data.ticket&&!data.message))throw Error(data.error||'未收到操作结果，先刷新仓库状态。')
    return data
  }
  function gitControls(browse,changes){
    $('gitBar').hidden=browse||!git?.selected
    if(browse||!git?.selected)return
    const staged=changes.filter(f=>![' ','?'].includes(f.status[0])).length
    const detached=git.branch==='HEAD'
    put('gitBar',git.actions?`<div class="actionRow">
      <button data-change="commit" ${!staged||detached?'disabled':''}>提交暂存区 · ${staged}</button>
      <button data-change="push" ${detached||!git.ahead||git.behind?'disabled':''}>推送 ↑${git.ahead}</button></div>
      <small>${detached?'分离 HEAD，提交或推送前请先切换分支。':'点击变更文件可预览、暂存或还原。'}</small>`:
      '<small>当前服务仅支持查看，请重新加载 better_sidebar。</small>')
  }
  function fileActions(path){
    const file=git?.files.find(f=>f.path===path)
    if(!git?.actions||!file)return
    const bar=document.createElement('div')
    bar.className='actionRow diffTools'
    for(const [key,label,show] of [
      ['stage','暂存',file.status[1]!==' '],
      ['unstage','取消暂存',!['?',' '].includes(file.status[0])],
      ['restore','还原修改',['M','D'].includes(file.status[1])]
    ]){
      if(!show)continue
      const el=document.createElement('button')
      el.dataset.change=key
      el.dataset.path=path
      el.textContent=label
      bar.append(el)
    }
    $('detail').prepend(bar)
  }
  async function change(action,path=''){
    const selected=repo
    const gen=++operation
    const preview=async()=>{
      const message=$('subject')?.value.trim()||''
      if(action==='commit'&&!message)throw Error('请填写提交说明。')
      note.textContent='正在核对仓库…'
      const result=await gitRequest({action,repo:selected,path,message})
      if(gen!==operation||!box.open)return
      open('git',result.title,`<div class="reviewText">${esc(result.description)}</div>`+
        (result.patch?`<details ${action==='restore'?'open':''}><summary>当前文件差异</summary><pre>${esc(result.patch)}</pre></details>`:''))
      button('取消',()=>box.close())
      button('确认'+result.title,async el=>{
        if(repo!==selected)throw Error('仓库已切换，请重新预览。')
        el.hidden=true
        note.textContent='正在执行，请勿重复操作…'
        try{
          const done=await gitRequest({ticket:result.ticket})
          if(gen!==operation)return
          open('git',result.title,`<div class="reviewText plus">${esc(done.message)}</div>`)
          button('完成',()=>box.close(),true)
          document.querySelector('dialog').close()
        }finally{refresh()}
      },true)
    }
    if(action==='commit'){
      open('git','提交暂存区','<textarea rows="4" id="subject" maxlength="500" placeholder="提交说明" aria-label="提交说明"></textarea>')
      button('预览提交',preview,true)
      $('subject').focus()
    }else{
      open('git','操作预览','')
      try{await preview()}catch(e){if(gen===operation)note.textContent=e.message}
    }
  }
  document.addEventListener('click',e=>{
    const d=e.target.closest('button')?.dataset
    if(d?.order)compose(d.order)
    if(d?.foldAgent)foldOne(d.foldAgent)
    if(d?.change)change(d.change,d.path)
  })
  window.sidebarFeatures={draw,project,canFold,gitControls,fileActions,
    dispose(){clearNotice();clearInterval(clockTimer);resizer.disconnect()}}
  render()
})()

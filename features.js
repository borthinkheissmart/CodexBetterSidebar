'use strict'
;(()=>{
  const svg=$('map'),box=$('actionBox'),content=$('actionContent'),note=$('actionNote')
  let graph=true,root='',scale=1,ox=0,oy=0,height=1,active=null,lastNodes=[]
  const moved=new Map()
  // Keep preferences local to this panel and thread. A parent stays visible
  // while any descendant needs attention or has been explicitly restored.
  const choices=new Map()
  const fallback=new Map()
  function readOption(name,id){
    const key='better-sidebar.'+name+'.'+id
    if(fallback.has(key))return fallback.get(key)
    try{return window.localStorage.getItem(key)}
    catch{return null}
  }
  function storeOption(name,id,value){
    const key='better-sidebar.'+name+'.'+id
    try{
      if(value===null)window.localStorage.removeItem(key)
      else window.localStorage.setItem(key,value)
      fallback.delete(key)
      return true
    }catch{
      fallback.set(key,value)
      return false
    }
  }
  const autoFold=id=>readOption('autoFold',id)==='1'
  const settled=n=>n.status==='done'||n.status==='stopped'
  // Stale agents can resume. Only auto-fold opts them into the drawer.
  const foldable=(n,automatic)=>settled(n)||(automatic&&n.status==='stale')
  const recent=n=>n.completed||n.updated||0
  function groupAgents(nodes,prefs,automatic){
    const byId=new Map(nodes.map(n=>[n.id,n]))
    const shown=new Set()
    function show(n){
      while(n&&!shown.has(n.id)){
        shown.add(n.id)
        n=byId.get(n.parent)
      }
    }
    const candidates=[]
    for(const n of nodes){
      const option=prefs.get(n.id)
      if(!n.parent||!foldable(n,automatic)){
        prefs.delete(n.id)
        show(n)
        continue
      }
      if(option && option.started!==n.started)prefs.delete(n.id)
      candidates.push(n)
    }
    candidates.sort((a,b)=>recent(b)-recent(a))
    for(const n of candidates){
      if(automatic||shown.size>=4)break
      if(!prefs.get(n.id)?.hide)show(n)
    }
    // Manual restores add to the default view, never displace another card.
    for(const n of candidates)if(prefs.get(n.id)?.show)show(n)
    return {visible:nodes.filter(n=>shown.has(n.id)),hidden:candidates.filter(n=>!shown.has(n.id))}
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
    const automatic=autoFold(id)
    const {visible,hidden}=groupAgents(nodes,choices.get(id),automatic)
    const parents=new Set(visible.map(n=>n.parent))
    $('foldBar').hidden=false
    $('foldDone').disabled=!visible.some(n=>n.parent&&settled(n)&&!parents.has(n.id))
    $('autoFold').setAttribute('aria-pressed',String(automatic))
    $('autoFold').title=automatic?'已开启自动收起，子代理恢复活动时会自动放回':'自动收起本对话中已结束或久未更新的子代理'
    $('shownAgents').textContent='已显示 '+(visible.length-1)+' / '+(nodes.length-1)
    $('shownAgents').title='当前显示的子代理数 / 该对话累计子代理数（含已结束，不含主代理）'
    drawer.hidden=!hidden.length
    if(!hidden.length)drawer.open=false
    $('foldCount').textContent='已收起 · '+hidden.length
    const folded=hidden.map(n=>({n,...describeTask(n)}))
    const summaries=folded.map(info=>info.brief).filter(Boolean)
    $('foldPreview').textContent=summaries.slice(0,3).join(' · ')+(summaries.length>3?' …':'')
    put('foldRows',folded.map(({n,brief,extra,source})=>`<div class="foldItem">
      <button class="foldInfo txt" data-agent="${esc(n.id)}" title="${esc([n.path,brief,source,extra].filter(Boolean).join(' · '))}">
        <small>${esc(n.task)} · ${esc(n.name)} · ${esc(statusLabel(n))}</small>
        <span class="brief">${esc(brief||missingBrief(n))}</span>
      </button>
      <div class="foldActions"><button data-show-agent="${esc(n.id)}">放回</button>
      <button data-follow-agent="${esc(n.id)}">追加任务</button></div>
    </div>`).join(''))
    return visible
  }
  $('autoFold').onclick=()=>{
    if(!root||sessions?.selected!==root)return
    storeOption('autoFold',root,autoFold(root)?null:'1')
    showTree()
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
    if(!id||!root||sessions?.selected!==root)return
    const node=sessions.nodes.find(n=>n.id===id)
    if(!node)return
    if(d.followAgent){compose('follow',id);return}
    choices.get(root).set(id,{show:true,started:node.started})
    showTree()
  }
  function canFold(n){
    return n.parent&&foldable(n,autoFold(root))&&lastNodes.some(v=>v.id===n.id)&&!lastNodes.some(v=>v.parent===n.id)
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
  function elapsed(seconds){
    const parts=[Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60]
    return parts.slice(seconds<3600?1:0).map(x=>String(x).padStart(2,'0')).join(':')
  }
  function clocks(){
    const lookup=new Map((sessions?.nodes||lastNodes).map(n=>[n.id,n]))
    for(const el of document.querySelectorAll('[data-clock]')){
      const n=lookup.get(el.dataset.clock)
      if(!n?.started)continue
      if(['pending','unavailable','unknown'].includes(n.status)){el.textContent='';continue}
      const end=isActive(n)?Date.now()/1000:n.completed||n.updated
      el.textContent=elapsed(Math.max(0,Math.floor(end-n.started)))
    }
  }
  const clockTimer=setInterval(clocks,1000)
  function frame(){
    svg.setAttribute('viewBox',`${ox} ${oy} ${svg.clientWidth/scale} ${svg.clientHeight/scale}`)
  }
  let autoSize=true,fitAll=false,lastWidth=0,lastHeight=0,minScale=.32
  const regular={root:86,child:110,gap:28,statusY:20,taskY:41,briefY:58,font:11}
  const compact={root:44,child:80,gap:14,statusY:15,taskY:31,briefY:45,font:12}
  let sizes=regular
  const widthScale=layout=>Math.min(1.28,svg.clientWidth/layout.width)
  function fit(){
    if(!svg.clientWidth||!lastNodes.length)return
    autoSize=true
    moved.clear()
    sizes=regular
    let layout=verticalLayout(lastNodes,svg.clientWidth)
    // Size for readability first, then measure the actual CSS-capped viewport.
    svg.style.height=Math.ceil(layout.height*widthScale(layout))+'px'
    lastWidth=svg.clientWidth
    lastHeight=svg.clientHeight
    if(!lastHeight)return
    if(fitAll&&lastHeight/layout.height<Math.min(.8,widthScale(layout))){
      sizes=compact
      layout=verticalLayout(lastNodes,lastWidth)
    }
    scale=fitAll?Math.min(widthScale(layout),lastHeight/layout.height):widthScale(layout)
    minScale=Math.min(.32,scale)
    ox=(layout.width-lastWidth/scale)/2
    // Leave a fractional pixel of height rounding at the bottom. A negative
    // offset of even half a pixel would start panning outside the top edge.
    const spare=lastHeight-layout.height*scale
    oy=fitAll&&spare>1?-spare/(2*scale):0
    paint(layout)
    frame()
  }
  function zoom(factor,x=svg.clientWidth/2,y=svg.clientHeight/2){
    autoSize=false
    const next=Math.max(minScale,Math.min(3.5,scale*factor))
    ox+=x*(1/scale-1/next)
    oy+=y*(1/scale-1/next)
    scale=next
    frame()
  }
  const cardHeight=id=>id===root?sizes.root:sizes.child
  function verticalLayout(nodes,available){
    const kids=new Map(),coords=new Map()
    for(const n of nodes){
      if(!kids.has(n.parent))kids.set(n.parent,[])
      kids.get(n.parent).push(n)
    }
    // A central spine feeds pairs of siblings. For a narrow panel or a tree
    // branching at several levels, use indented lanes instead of shrinking text.
    const paired=(available>=270||sizes===compact)&&nodes.filter(n=>kids.get(n.id)?.length>1).length===1
    let right=0
    function place(n,x,y,rail=null){
      const children=kids.get(n.id)||[]
      coords.set(n.id,{x,y,rail})
      right=Math.max(right,x+146)
      let bottom=y+cardHeight(n.id)
      if(children.length===1)return place(children[0],x,bottom+Math.min(24,sizes.gap))
      if(paired){
        for(let i=0;i<children.length;i+=2){
          const top=bottom+sizes.gap
          if(!children[i+1])bottom=place(children[i],x,top)
          else bottom=Math.max(place(children[i],x-80,top),place(children[i+1],x+80,top))
        }
      }else{
        for(const child of children)bottom=place(child,x+20,bottom+Math.min(20,sizes.gap),x+6)
      }
      return bottom
    }
    const bottom=place(nodes[0],paired?88:8,12)
    return {coords,width:right,height:bottom+12}
  }
  function paint(layout){
    if(active||!graph||!lastNodes.length)return
    layout??=verticalLayout(lastNodes,svg.clientWidth)
    const dense=sizes===compact
    const {statusY,taskY,briefY,font}=sizes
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
          :`M${from} ${base} V${y-sizes.gap/2} H${to} V${y}`
        links.push(`<path d="${route}" stroke="${color}" stroke-opacity=".6" fill="none" stroke-width="1.6" stroke-linejoin="round"/>`)
      }
      const task=p?n.task||'子任务':'主代理'
      const agent=p?n.name||'子代理':'Codex'
      const status=statusLabel(n)
      const info=p?describeTask(n):{extra:n.activity!==status&&n.activity}
      const brief=p?(info.brief||missingBrief(n)):''
      const rows=brief?wrapLabel(brief,2,font,400):[]
      const nameX=p?(dense?10:26):(dense?87:10)
      const nameY=p?sizes.child-(dense?6:10):(dense?35:75)
      const title=[status,task,brief,agent,info.source,info.extra].filter(Boolean).join(' · ')
      cards.push(`<g transform="translate(${x} ${y})" role="button" tabindex="0" data-node="${esc(n.id)}" aria-label="${esc(title)}">
        <title>${esc(title)}</title>
        <rect width="138" height="${cardHeight(n.id)}" rx="10" fill="${p?'#25292f':'#203530'}" stroke="${p?'#434a54':'#3a7864'}"/>
        <circle cx="13" cy="${statusY-4}" r="3.5" fill="${color}"/>
        <text x="23" y="${statusY}" fill="${color}" font-size="${font}">${esc(status)}</text>
        <text x="128" y="${statusY}" text-anchor="end" fill="#acb5c0" font-size="10.5" data-clock="${esc(n.id)}"></text>
        <text data-field="task" x="10" y="${p?taskY:dense?35:48}" font-weight="600" fill="#f3f6f9" font-size="${font+1}">${esc(wrapLabel(task,1,font+1,600)[0])}</text>
        ${rows.map((line,i)=>`<text data-field="brief" x="10" y="${briefY+i*(dense?14:15)}" fill="#c7cfd9" font-size="${font}">${esc(line)}</text>`).join('')}
        ${p&&!dense?`<path d="M10 82H128" stroke="#3b424b"/>
        <path d="M18 93a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M11 101c0-5 9-5 9 0" stroke="#adb7c4" stroke-width="1.2" stroke-linecap="round" fill="none"/>`:''}
        <text data-field="agent" x="${nameX}" y="${nameY}" fill="#adb7c4" font-size="11">${esc(wrapLabel(agent,1,11,400,128-nameX)[0])}</text>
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
      savingPlan=null
      planError=''
      $('smartDelegation').open=false
      $('recentUsage').open=false
      fitAll=false
      moved.clear()
      active=null
      signature=''
      clearNotice()
      if(box.open&&['agent','limit'].includes(box.dataset.mode))box.close()
    }
    if(nativePanel?.tab==='agents')renderLimit()
    $('viewBar').hidden=!id
    $('tree').hidden=graph&&!!id
    $('topology').hidden=!graph||!id
    $('mapView').setAttribute('aria-pressed',String(graph))
    $('listView').setAttribute('aria-pressed',String(!graph))
    if(graph&&id){
      const next=nodes.map(n=>n.id+':'+n.parent).join()
      if(signature!==next){signature=next;fit()}
      else paint()
    }
    clocks()
  }
  $('mapView').onclick=()=>{graph=true;draw(lastNodes)}
  $('listView').onclick=()=>{graph=false;draw(lastNodes)}
  $('fitMap').onclick=()=>{fitAll=true;fit()}
  $('zoomIn').onclick=()=>zoom(1.2)
  $('zoomOut').onclick=()=>zoom(1/1.2)
  const resizer=new ResizeObserver(()=>{
    if(!graph||!svg.clientWidth||!svg.clientHeight||!lastNodes.length)return
    if(autoSize&&(lastWidth!==svg.clientWidth||lastHeight!==svg.clientHeight))fit()
    else frame()
  })
  resizer.observe(svg)
  function wheelPixels(e,viewportHeight){
    // Some Chromium hosts translate Shift + wheel to a horizontal wheel event.
    const delta=e.deltaY||e.deltaX
    // Speed up wheel notches while keeping small trackpad deltas precise.
    if(e.deltaMode===2)return delta*viewportHeight
    const raw=delta*(e.deltaMode===1?16:1)
    return raw*(1+1.5*Math.min(1,Math.abs(raw)/40))
  }
  function panVertical(pixels){
    const viewport=svg.clientHeight/scale
    let top=0,bottom=height
    for(const [id,pos] of moved){
      top=Math.min(top,pos.y-12)
      bottom=Math.max(bottom,pos.y+cardHeight(id)+12)
    }
    const limit=Math.max(top,bottom-viewport)
    // Short graphs can pan independently of any content below the map.
    const travel=Math.min(180/scale,viewport*.5,(bottom-top)*.5)
    const slack=Math.max(0,travel-(limit-top))
    const low=oy>limit?limit:top-slack,high=oy<top?top:limit+slack
    const shift=pixels>0?Math.min(pixels/scale,Math.max(0,high-oy)):
      Math.max(pixels/scale,Math.min(0,low-oy))
    if(Math.abs(shift*scale)>=.01){
      oy+=shift
      frame()
    }
  }
  const topology=$('topology')
  topology.addEventListener('wheel',e=>{
    // Consume the entire gesture, including at pan/zoom limits and over controls.
    e.preventDefault()
    e.stopPropagation()
    if(!graph||!svg.clientHeight||!lastNodes.length)return
    if(e.shiftKey||(!e.deltaY&&e.deltaX))return panVertical(wheelPixels(e,svg.clientHeight))
    if(!e.deltaY)return
    const step=e.deltaMode===0?Math.min(1,Math.abs(e.deltaY)/80):1
    const factor=1.12**(-Math.sign(e.deltaY)*step)
    if(!svg.contains(e.target))return zoom(factor)
    const rect=svg.getBoundingClientRect()
    zoom(factor,e.clientX-rect.left,e.clientY-rect.top)
  },{passive:false})
  $('agents').addEventListener('wheel',e=>{
    if(!e.shiftKey||e.defaultPrevented||topology.contains(e.target))return
    e.preventDefault()
    const page=document.scrollingElement||document.documentElement
    page.scrollTop+=wheelPixels(e,page.clientHeight)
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
  let operation=0,refreshLimitEditor=null
  box.onclose=()=>{
    if(box.open)return
    operation++
    refreshLimitEditor=null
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
  // The host's reported capacity can lag behind settings. Never use it as
  // a default or as a validator for a conversation's local preference.
  const ceiling=10,initialDefault=5
  const allowed=n=>Number.isInteger(n)&&n>=1&&n<=ceiling
  const globalDefault=limit=>allowed(limit?.default)?limit.default:initialDefault
  const modes={save:'节省',balanced:'均衡',speed:'性能'}
  const modeButtons={save:$('modeSave'),balanced:$('modeBalanced'),speed:$('modeSpeed')}
  let savingPlan=null,planError=''
  const canSync=()=>!!sessions?.delegation&&typeof nativePanel?.setDelegation==='function'
  function chatMode(){
    const plan=sessions?.delegation
    const mode=(!plan?.saved&&readOption('mode',root))||plan?.mode
    return Object.hasOwn(modes,mode)?mode:'balanced'
  }
  function chatLimit(id){
    const plan=sessions?.selected===id?sessions.delegation:null
    const value=plan?.saved?plan.limit:Number(readOption('limit',id))
    return allowed(value)?value:null
  }
  function allocation(){
    const personal=chatLimit(root)
    const reported=sessions?.delegation?.max
    const max=personal??(allowed(reported)?reported:globalDefault(sessions?.agentLimit))
    return {label:(personal?'对话 ':'默认 ')+max+' · 最高 '+ceiling,max}
  }
  function needsSync(){
    return canSync()&&!sessions.delegation.saved&&(chatLimit(root)!==null||chatMode()!=='balanced')
  }
  // Keep only observed counts while a turn is in flight. A missing assessment
  // means the tool was not observed, not that the user delegated by hand.
  const observations=new Map()
  const validKey=k=>typeof k==='string'&&/^[A-Za-z0-9_.-]{1,128}$/.test(k)
  const validCount=n=>Number.isSafeInteger(n)&&n>=0
  function usageHistory(raw){
    try{
      const rows=JSON.parse(raw)
      if(!Array.isArray(rows))return []
      return rows.filter(r=>validKey(r?.turnKey)&&[r.duration,r.peak,r.main,r.agents].every(validCount)
        &&typeof r.partial==='boolean'&&typeof r.assessed==='boolean'&&Object.keys(r).length===7).slice(0,8)
    }catch{return []}
  }
  function renderHistory(){
    const {turnKey,usage,nodes,delegation}=sessions
    const main=nodes[0],raw=readOption('usage',root)
    let rows=usageHistory(raw)
    if(main?.id===root&&validKey(turnKey)&&usage&&[usage.main,usage.agents].every(validCount)){
      let seen=observations.get(root)
      if(seen?.turnKey!==turnKey){
        seen={turnKey,peak:0,assessed:false}
        observations.set(root,seen)
      }
      seen.assessed||=allowed(delegation?.count)||delegation?.count===0
      const old=rows.find(r=>r.turnKey===turnKey)
      if(!old)seen.peak=Math.max(seen.peak,nodes.filter(n=>n.parent&&isActive(n)).length)
      if((settled(main)||main.status==='error')&&validCount(main.started)&&main.started>0&&
          validCount(main.completed)&&main.completed>=main.started&&validCount(usage.total)&&usage.total===usage.main+usage.agents){
        const record={turnKey,duration:main.completed-main.started,peak:Math.max(old?.peak||0,seen.peak),
          main:usage.main,agents:usage.agents,partial:usage.partial!==false,assessed:seen.assessed||!!old?.assessed}
        // The index can catch up after completion. Update the same row without
        // letting an older snapshot reduce its counters or change the order.
        if(!old)rows=[record,...rows].slice(0,8)
        else if(record.main>=old.main&&record.agents>=old.agents)Object.assign(old,record)
        const next=JSON.stringify(rows)
        if(next!==raw)storeOption('usage',root,next)
      }
    }
    $('recentUsage').hidden=!rows.length
    $('recentUsageCount').textContent=rows.length+' 轮'
    put('usageRows',rows.map(r=>`<li>${elapsed(r.duration)} · 观测峰值 ${r.peak} · ${r.assessed?'已评估':'未见评估'}
      <small>${r.partial?'<span>自监测起</span> · ':''}主 +${fmt(r.main)} · 子 +${fmt(r.agents)} · 合计 +${fmt(r.main+r.agents)} Tokens</small></li>`).join(''))
  }
  function renderDelegation(){
    const panel=$('smartDelegation')
    panel.hidden=!root||sessions?.selected!==root
    if(panel.hidden)return
    const plan=sessions.delegation,mode=chatMode(),local=needsSync()
    const count=local?null:plan?.count
    $('delegationMode').textContent=modes[mode]
    $('delegationCount').textContent=local?'待同步':allowed(count)||count===0?'建议 '+count+' 个':'待评估'
    $('delegationParallel').textContent=!local&&plan?.parallelism?'并行性'+plan.parallelism:''
    $('delegationReason').textContent=local?'':plan?.reason||'等待主代理评估本轮任务。建议人数包含已在工作的子代理。'
    for(const [key,el] of Object.entries(modeButtons)){
      el.setAttribute('aria-pressed',String(key===mode))
      el.disabled=!!savingPlan
    }
    const usage=sessions.usage
    $('delegationUsage').textContent=usage&&[usage.main,usage.agents,usage.total].every(Number.isFinite)
      ?(usage.partial?'自监测起':'本轮')+' · 主 +'+fmt(usage.main)+' · 子 +'+fmt(usage.agents)+' · 合计 +'+fmt(usage.total)+' Tokens'
      :'暂无本轮 Token 统计'
    renderHistory()
    const message=planError||(savingPlan?'正在同步…':!canSync()?'仅本地生效。请在 MCP 设置里重载 better_sidebar 以同步给主代理。':
      local?'沿用本地偏好。点击模式或保存本对话上限后同步。':'')
    $('delegationNotice').textContent=message
    $('delegationNotice').hidden=!message
  }
  // Existing browser-only preferences are migrated only by an explicit save.
  async function savePlan(mode,limit){
    if(savingPlan||!root||sessions?.selected!==root||document.hidden)return false
    const token=savingPlan={id:root}
    const current=()=>savingPlan===token&&root===token.id&&sessions?.selected===root&&!document.hidden
    planError=''
    renderDelegation()
    const remote=canSync()
    try{
      if(remote){
        const plan=await nativePanel.setDelegation(root,mode,limit)
        if(!current())return false
        if(plan?.mode!==mode||plan.limit!==limit||plan.saved!==true)throw Error('保存结果未确认，请刷新核实。')
        sessions.delegation=plan
      }
      const stored=storeOption('limit',root,limit===null?null:String(limit))
      const modeStored=storeOption('mode',root,mode==='balanced'?null:mode)
      if(!remote&&(!stored||!modeStored))planError='本地存储不可用，仅本次打开有效。'
      return true
    }catch(error){
      if(current())planError='同步失败。'+error.message
      return false
    }finally{
      if(savingPlan===token){
        savingPlan=null
        renderLimit()
        if(remote&&!planError)refresh()
      }
    }
  }
  for(const [mode,el] of Object.entries(modeButtons)){
    el.onclick=()=>savePlan(mode,chatLimit(root))
  }
  function renderLimit(){
    $('limitLabel').textContent=allocation().label
    renderDelegation()
    $('agentLimit').disabled=!!savingPlan
    if(box.open&&box.dataset.mode==='limit')refreshLimitEditor?.(sessions?.agentLimit)
    if(box.open&&box.dataset.mode==='agent'&&$('orderPrompt'))updateEstimate()
  }
  $('agentLimit').onclick=()=>{
    if(nativePanel?.tab!=='agents')return
    const gen=++operation,id=root,original=chatLimit(id)
    let limit=sessions?.agentLimit,chat=!!id,busy=false,follow=false
    const current=()=>gen===operation&&box.open&&id===root&&!document.hidden
    clearNotice()
    open('limit','子代理分工数量',`
      <div class="limitTabs"><button id="limitChat">当前对话</button><button id="limitGlobal">全局默认</button></div>
      <div class="line"><label for="limitValue" id="limitCaption"></label><small class="space" id="limitRange">最高 10 个</small></div>
      <div class="limitStep">
        <button id="limitDown" aria-label="减少一个">−</button>
        <input id="limitValue" type="number" inputmode="numeric" min="1" max="10" step="1" aria-describedby="limitHelp">
        <button id="limitUp" aria-label="增加一个">＋</button>
      </div>
      <button id="limitDefault"></button>
      <label class="rememberLimit" id="rememberRow"><input type="checkbox" id="rememberLimit">让新对话也记住分工偏好</label>
      <small id="limitHelp"></small>
      <small id="limitNotice" hidden></small>`)
    const input=$('limitValue'),down=$('limitDown'),up=$('limitUp'),reset=$('limitDefault')
    const globalTab=$('limitGlobal'),chatTab=$('limitChat'),remember=$('rememberLimit')
    const currentDefault=()=>globalDefault(limit)
    const supported=(state=limit)=>allowed(state?.default)&&!state.error
    const hasPreference=()=>!!limit?.preference&&!limit.preference.error
    const draft=()=>chat&&follow?null:input.valueAsNumber
    const sync=()=>{
      const value=draft()
      const persist=!chat&&hasPreference()&&remember.checked
      const changed=chat?original!==value||needsSync():
        persist||value!==currentDefault()||limit?.value!==ceiling||
        (hasPreference()&&limit.preference.value!==(persist?value:null))
      const locked=busy||(!chat&&!supported())
      input.disabled=locked
      input.max=ceiling
      cancel.disabled=globalTab.disabled=busy
      chatTab.disabled=busy||!id
      down.disabled=locked||!Number.isFinite(input.valueAsNumber)||input.valueAsNumber<=1
      up.disabled=locked||input.valueAsNumber>=ceiling
      reset.disabled=locked||(chat?follow:value===initialDefault)
      remember.disabled=locked
      save.disabled=locked||!allowed(input.valueAsNumber)||!changed
      save.textContent=busy?'保存中…':persist?'保存并记住':'保存'
    }
    const describe=()=>{
      $('limitCaption').textContent=chat?'本对话的子代理上限':'未单独设置的对话'
      reset.textContent=chat?'跟随全局默认（'+currentDefault()+' 个）':'恢复默认（'+initialDefault+' 个）'
      $('rememberRow').hidden=chat||!hasPreference()||!supported()
      $('limitHelp').textContent=chat
        ?(canSync()?'保存后主代理可读取本对话的偏好。':'仅用于本地侧栏分派。')+'上限可高于或低于全局默认值，实际按需分工。'
        :'只影响跟随默认值的对话。单独设置的数量保持不变。'+(hasPreference()?'勾选并保存可更新 '+limit.preference.file+' 中的分工偏好，数量不变时也可更新。':'')
      let warning=''
      if(!chat&&!supported())warning=limit?.error||'请在 MCP 设置中重载 better_sidebar 后修改全局默认。当前对话可直接设置。'
      else if(!chat&&limit.preference?.error)warning=limit.preference.error
      else if(!chat&&limit.value!==ceiling)warning='保存时会将 Codex 并发上限设为 10，已有对话可能沿用原上限。'
      else if(chat&&allowed(limit?.value)&&limit.value<ceiling)warning='可保存到 10 个。Codex 当前配置为 '+limit.value+' 个，实际并发可能受限。'
      $('limitNotice').textContent=warning
      $('limitNotice').hidden=!warning
    }
    const select=value=>{
      follow=chat&&value===null
      input.value=follow?currentDefault():value
      note.textContent=''
      sync()
    }
    // Refresh only inherited values. Keep a local draft and a global
    // editor's original snapshot until the user chooses to save or cancel.
    refreshLimitEditor=next=>{
      if(!current()||busy||!next)return
      if(!chat){
        // An old worker or read error left this editor locked, with no draft.
        if(!supported()&&supported(next))choose(false)
        return
      }
      const old=currentDefault(),oldCap=limit?.value
      limit=next
      if(currentDefault()===old&&limit.value===oldCap)return
      if(follow)input.value=currentDefault()
      describe()
      sync()
    }
    const choose=local=>{
      chat=local
      limit=sessions?.agentLimit
      globalTab.setAttribute('aria-pressed',String(!chat))
      chatTab.setAttribute('aria-pressed',String(chat))
      remember.checked=allowed(limit?.preference?.value)
      describe()
      select(chat?original:currentDefault())
      input.focus()
      input.select()
    }
    const cancel=button('取消',()=>box.close())
    const save=button('保存',async()=>{
      if(busy||!current()||!allowed(input.valueAsNumber))return
      const value=draft()
      if(chat){
        if(!id||sessions?.selected!==id||chatLimit(id)!==original)
          throw Error('对话设置已变化，请重新打开弹窗。')
        busy=true
        sync()
        try{
          const saved=await savePlan(chatMode(),value)
          if(!current())return
          if(!saved)throw Error(planError||'同步失败，请刷新后重试。')
          box.close()
          showTree()
          deliveryNotice((follow?'已跟随全局默认，当前为 '+currentDefault()+' 个。':'已为本对话保存 '+value+' 个，其他对话不变。')+planError)
        }finally{
          busy=false
          if(current())sync()
        }
        return
      }
      if(!supported())return
      busy=true
      sync()
      try{
        const settings={expectedDefault:currentDefault(),default:value}
        if(hasPreference())Object.assign(settings,{preference:limit.preference,remember:remember.checked})
        const result=await nativePanel.setAgentLimit(limit.value,ceiling,settings)
        if(!current())return
        sessions.agentLimit=result
        if(sessions.delegation&&chatLimit(id)===null)sessions.delegation.max=result.default
        box.close()
        showTree()
        deliveryNotice('全局默认已设为 '+value+' 个，最高仍为 10 个。'+(result.warning||''))
        refresh()
      }finally{
        busy=false
        if(current())sync()
      }
    },true)
    globalTab.onclick=()=>choose(false)
    chatTab.onclick=()=>choose(true)
    remember.onchange=sync
    down.onclick=()=>select(Math.min(ceiling,Math.ceil(input.valueAsNumber)-1))
    up.onclick=()=>select(allowed(input.valueAsNumber)?input.valueAsNumber+1:1)
    reset.onclick=()=>select(chat?null:initialDefault)
    input.oninput=()=>{
      follow=false
      note.textContent=allowed(input.valueAsNumber)?'':'请输入 1 到 10 之间的整数。'
      sync()
    }
    input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)save.click()}
    choose(chat)
  }
  const orders={assign:'分派任务',message:'发送消息',follow:'追加任务',stop:'请求停止'}
  function assignPrompt(){
    return '请按'+modes[chatMode()]+'模式先评估独立任务、并行收益与上下文成本。'+
      (canSync()?'复杂任务先用 delegation_plan 评估。':'')+
      '用户本轮明确人数优先，否则最多同时使用 '+allocation().max+' 个子代理（含活跃子代理，主代理不占名额）。'+
      '在上限和可用名额内选能提效的最少人数，简单或串行任务由主代理完成。优先复用空闲代理，只传必要上下文，避免重复工作，简短汇报结果。'
  }
  // Local drafting aid only. The main agent evaluates the actual dependencies.
  function draftEstimate(text){
    if(!text)return '输入任务后在本地预估分工。'
    if(/(?:不要|不用|无需|禁止|不使用|不开)(?:使用|调用|开)?(?:子代理|分工)|主代理独立完成/.test(text))
      return '建议 0 个 · 按要求由主代理完成'
    const request=text.match(/(\d+|[零一二两三四五六七八九十])\s*[个名位]?\s*(?:子代理|sub[ -]?agents?)/i)
    let maximum=allocation().max
    if(request){
      const digits='零一二三四五六七八九十'
      const value=request[1].replace('两','二')
      const number=digits.includes(value)?digits.indexOf(value):Number(value)
      if(!/(最多|至多|上限|不超过|不多于|up to|at most)[^，。；\n]{0,8}$/i.test(text.slice(0,request.index)))
        return '建议 '+Math.min(number,ceiling)+' 个 · '+(number>ceiling?'已达全局上限':'按本轮指定人数')
      maximum=Math.min(maximum,number)
    }
    if(/串行|按顺序|依次|高度重叠|修改同一文件|错别字/.test(text))return '建议 0 个 · 适合主代理直接完成'
    const items=text.split(/\n|[、；;]|以及|同时|与|和|\band\b/i).filter(s=>s.trim().length>1).length
    const mode=chatMode(),large=items>=5
    const cap=large?(mode==='save'?2:ceiling):{save:1,balanced:2,speed:4}[mode]
    let count=Math.min(cap,maximum,Math.max(0,items-1))
    if(mode!=='speed'&&/部分重叠|相互依赖/.test(text))count=Math.floor(count/2)
    return '建议 '+count+' 个 · '+(count?'按可分项预估，主代理负责一项':'暂未识别出可并行的独立分项')
  }
  function updateEstimate(){
    $('orderPrompt').textContent=assignPrompt()
    $('orderHint').textContent=draftEstimate($('orderText').value?.trim())
  }
  function compose(kind,targetId=focusedAgent){
    const n=sessions?.nodes.find(node=>node.id===(kind==='assign'?root:targetId))
    if(!n||!root||sessions.selected!==root)return
    clearNotice()
    const gen=++operation
    const target=kind==='assign'?'主代理':`${n.name} · ${n.path}`
    const context=root
    const current=()=>gen===operation&&box.open&&root===context&&sessions?.selected===context
    const prompt=kind==='assign'?assignPrompt():
      `请仅对当前对话中路径为 ${n.path}、名称为 ${n.name} 的子代理${kind==='stop'?'停止其当前任务，保留已完成的修改并报告状态。':kind==='follow'?'追加以下任务：':'转达以下消息：'}`
    open('agent',orders[kind],`<small>目标 · ${esc(target)}</small>`+
      (kind==='assign'?`<details class="orderRules"><summary>随任务发送的分工规则</summary><p id="orderPrompt">${esc(prompt)}</p></details>`:`<p>${esc(prompt)}</p>`)+
      (kind==='stop'?'':'<textarea id="orderText" maxlength="3500" rows="5" placeholder="输入具体要求…" aria-label="指令内容"></textarea>')+
      (kind==='assign'?'<small id="orderHint" role="status"></small>':'')+
      '<small>主对话忙时会排队。想立即引导本轮，请复制指令后在主输入框使用单次引导快捷键。</small>')
    const input=$('orderText')
    let manualCopy,unconfirmed=false
    if(kind==='assign')updateEstimate()
    if(input)input.oninput=()=>{
      manualCopy?.remove()
      manualCopy=null
      note.textContent=''
      if(kind==='assign')updateEstimate()
    }
    const text=()=>{
      if(!current()||!sessions.nodes.some(v=>v.id===n.id))throw Error('对话已改变，请重新选择目标。')
      const body=input?.value.trim()
      if(kind!=='stop'&&!body)throw Error('请先输入具体要求。')
      return (kind==='assign'?assignPrompt():prompt)+(body?'\n'+body:'')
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
  function resetGit(){
    if(box.dataset.mode!=='git')return
    ++operation
    box.close()
    $('actionTitle').textContent=note.textContent=''
    content.replaceChildren()
    $('actionButtons').replaceChildren()
  }
  function gitControls(browse,changes){
    $('gitBar').hidden=browse||!git?.selected
    if(browse||!git?.selected)return put('gitBar','')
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
    if(!repo||!git?.actions)return
    const selected=repo,scope=git.scope
    const gen=++operation
    const current=()=>gen===operation&&box.open&&repo===selected&&git?.scope===scope
    const preview=async()=>{
      if(!current())return
      const message=$('subject')?.value.trim()||''
      if(action==='commit'&&!message)throw Error('请填写提交说明。')
      note.textContent='正在核对仓库…'
      const result=await gitRequest({action,repo:selected,path,message})
      if(!current())return
      open('git',result.title,`<div class="reviewText">${esc(result.description)}</div>`+
        (result.patch?`<details ${action==='restore'?'open':''}><summary>当前文件差异</summary><pre>${esc(result.patch)}</pre></details>`:''))
      button('取消',()=>box.close())
      button('确认'+result.title,async el=>{
        if(!current())return
        el.hidden=true
        note.textContent='正在执行，请勿重复操作…'
        try{
          const done=await gitRequest({ticket:result.ticket})
          if(!current())return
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
      try{await preview()}catch(e){if(current())note.textContent=e.message}
    }
  }
  document.addEventListener('click',e=>{
    const d=e.target.closest('button')?.dataset
    if(d?.order)compose(d.order)
    if(d?.foldAgent)foldOne(d.foldAgent)
    if(d?.change)change(d.change,d.path)
  })
  window.sidebarFeatures={draw,project,canFold,gitControls,fileActions,resetGit,
    dispose(){clearNotice();clearInterval(clockTimer);resizer.disconnect()}}
  render()
})()

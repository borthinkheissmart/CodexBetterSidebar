const test = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const path = require('node:path')

const source = fs.readFileSync(path.join(__dirname,'panel.js'),'utf8')
const closed = {code:-32603,message:'tool call failed for `better_sidebar/show_agents`: Transport closed'}

function bridge(respond, panel='agents'){
  const calls=[]
  const window={addEventListener(type,fn){if(type==='message')this.receive=fn}}
  const parent={postMessage(request){
    if(!request.id)return
    calls.push(request)
    const response=respond(request,calls.length)
    queueMicrotask(()=>window.receive({source:parent,data:{jsonrpc:'2.0',id:request.id,...response}}))
  }}
  vm.runInNewContext(source,{
    window,parent,document:{body:{dataset:{panel}},hidden:false},
    setTimeout(fn,ms){return setTimeout(fn,ms<2000?0:ms)},clearTimeout
  })
  return {api:window.sidebarPanel,calls}
}

test('lost handshake and dropped read recover with the original agent filter',async()=>{
  const {api,calls}=bridge((req,n)=>{
    if(n===1||n===3)return {error:closed}
    if(req.method==='ui/initialize')return {result:{}}
    return {result:{_meta:{sidebar:{value:{selected:'current',nodes:[]}}}}}
  })
  const data=await api.read('sessions','ignored','child')
  assert.equal(data.selected,'current')
  assert.deepEqual(calls.map(c=>c.method),['ui/initialize','ui/initialize','tools/call','tools/call'])
  for(const c of calls.slice(2))assert.equal(JSON.stringify(c.params.arguments),'{"kind":"sessions","agent":"child"}')
})

test('read retries are bounded and distinguish permission errors',async()=>{
  for(const [message,count] of [['Transport closed',3],['Permission denied',1]]){
    const {api,calls}=bridge(req=>req.method==='ui/initialize'?{result:{}}:{error:{code:-32603,message}})
    await assert.rejects(api.read('sessions'),count===3?/连接暂时中断/:/权限/)
    assert.equal(calls.length,1+count)
  }
})

test('writes and chat messages are never replayed',async()=>{
  for(const panel of ['git','agents']){
    const {api,calls}=bridge(req=>req.method==='ui/initialize'?{result:{}}:{error:closed},panel)
    await assert.rejects(panel==='git'?api.operate({ticket:'example'}):api.message('example'))
    assert.equal(calls.length,2)
  }
})

test('limit changes are app-only, carry defaults and never replay writes',async()=>{
  const args=[5,10,{expectedDefault:5,default:7}]
  const {api,calls}=bridge(req=>req.method==='ui/initialize'?{result:{}}:{error:closed})
  await assert.rejects(api.setAgentLimit(...args),/未确认/)
  assert.equal(calls.length,2)
  assert.equal(calls[1].params.name,'set_agent_limit')
  const success=bridge(()=>({result:{_meta:{sidebar:{value:{value:10,default:7}}}}}))
  assert.equal((await success.api.setAgentLimit(...args)).default,7)
  assert.deepEqual({...success.calls[1].params.arguments},{expected:5,value:10,expectedDefault:5,default:7})
  const git=bridge(()=>assert.fail('must not call from Git'),'git')
  await assert.rejects(git.api.setAgentLimit(...args),/子代理面板/)
})

test('message rejection is distinct from ambiguous delivery and never replayed',async()=>{
  for(const [reply,safe] of [[{result:{isError:true}},true],
    [{error:{message:'Permission denied'}},true],[{error:closed},false]]){
    const {api,calls}=bridge(req=>req.method==='ui/initialize'?{result:{}}:reply)
    await assert.rejects(api.message('test'),err=>Boolean(err.notSent)===safe)
    assert.equal(calls.filter(c=>c.method==='ui/message').length,1)
  }
})

test('chat preserves loaded pages and separates code and tool output from replies',()=>{
  const code=fs.readFileSync(path.join(__dirname,'app.js'),'utf8')
  const core=code.slice(code.indexOf('const esc='),code.indexOf('const paths='))
  const view=code.slice(code.indexOf('function mergeChat'),code.indexOf('function showActivity'))
  const {chatFeed,mergeChat}=vm.runInNewContext(core+view+'\n;({chatFeed,mergeChat})')
  const old={id:'1',chatTotal:3,earlier:0,chat:[{kind:'message',label:'主代理',text:'<img> **检查**'}]}
  const page={id:'1',chatTotal:3,earlier:1,events:[{kind:'tool',text:'PRIVATE'}],chat:[
    {kind:'reply',label:'Example',text:'完成\n~~~\nexample\n~~~'},
    {kind:'message',unavailable:true,text:'正文不可见'}]}
  mergeChat(old,page)
  assert.equal(page.chat.length,3)
  const next={...page,chatTotal:4,earlier:2,chat:[page.chat[2],{kind:'reply',text:'Later'}]}
  mergeChat(page,next)
  assert.equal(next.chat.length,4)
  const html=chatFeed(next,{name:'Test'})
  assert.match(html,/&lt;img&gt; <strong>检查/)
  assert.match(html,/details class="chatCode"/)
  assert.match(html,/details class="chatHidden"/)
  assert.doesNotMatch(html,/PRIVATE|<img>|data-older|正文不可见/)
  const legacy=chatFeed({events:[
    ...Array(5).fill({kind:'message',label:'收到协作消息',text:'正文未公开'}),
    {kind:'message',label:'任务指令',text:'检查布局'},
    {kind:'reply',label:'最终回复',text:'已完成'}
  ]},{name:'Test'})
  assert.match(legacy,/另有 5 条协作记录/)
  assert.doesNotMatch(legacy,/正文未公开/)
  assert.equal(legacy.match(/<article/g).length,2)
  assert.match(legacy,/检查布局[\s\S]+已完成/)
  assert.match(chatFeed({events:[{kind:'message',label:'用户消息',text:'正文未公开'}]},{}),/正文未公开/)
})

function panelFixture(width=295,maxMapHeight=Infinity){
  const elements=new Map()
  const page={scrollTop:0,clientHeight:700,scrollHeight:700}
  function $(id){
    if(!elements.has(id))elements.set(id,{
      clientWidth:width,get clientHeight(){return Math.min(parseInt(this.style.height)||500,maxMapHeight)},style:{},
      contains(target){return target===this},
      setAttribute(name,value){this[name]=value},
      addEventListener(name,fn,options){this[name]=fn;this[name+'Options']=options},
      getBoundingClientRect(){return {left:10,top:65}},
      getContext(){return {measureText:s=>({width:s.length*10})}}
    })
    return elements.get(id)
  }
  const context={
    $,window:{},sessions:null,focusedAgent:'',nativePanel:true,fmt:String,
    put:(id,html)=>{$(id).html=html},render(){},getComputedStyle:()=>({fontFamily:'sans-serif'}),
    document:{scrollingElement:page,addEventListener(){},querySelectorAll:()=>[],createElement:$},
    setInterval(){},ResizeObserver:class{
      constructor(callback){this.callback=callback}
      observe(target){target.notifyResize=this.callback}
    }
  }
  const app=fs.readFileSync(path.join(__dirname,'app.js'),'utf8')
  vm.runInNewContext(app.slice(app.indexOf('const esc='),app.indexOf('const access='))+
    app.slice(app.indexOf('function showTree'),app.indexOf('function lines(')),context)
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'features.js'),'utf8'),context)
  const topology=$('topology')
  const map=$('map')
  topology.contains=target=>[topology,map,$('fitMap')].includes(target)
  function wheel(event,target=map){
    const e={deltaMode:0,deltaX:0,deltaY:0,...event,target,
      preventDefault(){this.defaultPrevented=true},
      stopPropagation(){this.cancelBubble=true}}
    if(topology.contains(target)){
      assert.equal(topology.wheelOptions.passive,false)
      topology.wheel(e)
      assert.ok(e.defaultPrevented&&e.cancelBubble)
    }
    if(!e.cancelBubble)$('agents').wheel(e)
    return e
  }
  map.wheel=wheel
  const {project,draw}=context.window.sidebarFeatures
  const display=nodes=>{
    context.sessions={selected:nodes[0].id,nodes}
    const visible=project(nodes)
    draw(visible)
    return Array.from(visible,n=>n.id)
  }
  function resize(w,h){
    map.clientWidth=w
    maxMapHeight=h
    map.notifyResize()
  }
  return {$,display,page,wheel,showTree:context.showTree,context,resize}
}
const agent=(id,parent='',status='done',updated=1)=>({id,parent,status,updated,task:id,name:id,brief:id})

test('header separates active subagents from the global limit and folded history',()=>{
  const {$,context,display,showTree}=panelFixture()
  context.nativePanel={tab:'agents'}
  const nodes=[agent('root','','running'),...Array.from({length:10},(_,i)=>agent('child'+i,'root'))]
  display(nodes)
  context.sessions.agentLimit={value:10,default:5}
  $('autoFold').onclick()
  assert.equal($('agentCount').textContent,'活跃 0')
  assert.match($('agentCount').title,/10/)
  assert.equal($('limitLabel').textContent,'默认 5 · 最高 10')
  assert.equal($('shownAgents').textContent,'已显示 0 / 10')
  nodes[1].status='waiting'
  nodes[2].status='tool'
  nodes[3].status='error'
  showTree()
  assert.equal($('agentCount').textContent,'活跃 2')
  assert.equal($('limitLabel').textContent,'默认 5 · 最高 10')
  assert.equal($('shownAgents').textContent,'已显示 3 / 10')
})

function limitFixture(agentLimit={value:5,default:5}){
  const {context,$,display,showTree}=panelFixture()
  const writes=[],buttons=[],updates=[],sent=[]
  const box=$('actionBox'),input=$('limitValue')
  Object.assign(box,{dataset:{},showModal(){this.open=true},close(){this.open=false;this.onclose()}})
  Object.assign(input,{focus(){},select(){}})
  Object.defineProperty(input,'valueAsNumber',{get:()=>input.value===''?NaN:Number(input.value)})
  $('actionContent').replaceChildren=()=>{}
  $('actionButtons').replaceChildren=()=>{buttons.length=0}
  $('actionButtons').append=el=>buttons.push(el)
  Object.assign(context.document,{querySelector:()=>null,body:{append(){},addEventListener(){}},
    createElement:()=>({style:{},setAttribute(){},remove(){}})})
  Object.assign(context,{empty:String,refresh(){},setTimeout(){},clearTimeout(){},nativePanel:{
    tab:'agents',
    async updateLimitContext(text){updates.push(text);return true},
    async message(text){sent.push(text)},
    async setAgentLimit(expected,value,guidance){
      writes.push([expected,value,{...guidance}])
      const result={value,default:guidance.default}
      if(guidance.preference)result.preference={...guidance.preference,value:guidance.remember?guidance.default:null}
      return result
    }
  }})
  $('orderText').focus=()=>{}
  const storage=new Map()
  context.window.localStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)}
  display([agent('root')])
  context.sessions.agentLimit=agentLimit
  showTree()
  $('agentLimit').onclick()
  return {context,$,writes,buttons,input,box,updates,sent,storage}
}

test('the global tab edits a default from one to ten and only writes on Save',async()=>{
  const {context,$,writes,buttons,input,box,updates,sent}=limitFixture()
  assert.equal($('limitLabel').textContent,'默认 5 · 最高 10')
  $('limitGlobal').onclick()
  assert.equal(input.valueAsNumber,5)
  $('limitUp').onclick()
  assert.equal(input.valueAsNumber,6)
  context.showTree()
  assert.equal(input.valueAsNumber,6)
  $('limitDown').onclick()
  for(const invalid of ['','0','1.5','11']){
    input.value=invalid
    input.oninput()
    assert.ok(buttons.at(-1).disabled)
  }
  input.value='10'
  input.oninput()
  assert.ok($('limitUp').disabled)
  assert.equal(buttons.at(-1).disabled,false)
  input.value='1'
  input.oninput()
  assert.ok($('limitDown').disabled)
  assert.deepEqual(writes,[])
  await buttons.at(-1).onclick()
  assert.deepEqual(writes,[[5,10,{expectedDefault:5,default:1}]])
  assert.equal($('limitLabel').textContent,'默认 1 · 最高 10')
  assert.equal(box.open,false)
  assert.deepEqual(updates,[])
  assert.deepEqual(sent,[])
})

test('cancel discards a limit change and errors preserve the editor',async()=>{
  const {context,$,writes,buttons,input,box}=limitFixture()
  $('limitGlobal').onclick()
  $('limitUp').onclick()
  await buttons[0].onclick()
  assert.deepEqual(writes,[])
  $('agentLimit').onclick()
  $('limitGlobal').onclick()
  assert.equal(input.valueAsNumber,5)
  $('limitUp').onclick()
  context.nativePanel.setAgentLimit=async()=>{throw Error('配置已更改')}
  await buttons.at(-1).onclick()
  assert.equal($('actionNote').textContent,'配置已更改')
  assert.equal(input.valueAsNumber,6)
  assert.equal(box.open,true)
  assert.equal($('limitLabel').textContent,'默认 5 · 最高 10')
})

test('reading and saving a limit never queues a message or adds composer context',async()=>{
  const {api,calls}=bridge(req=>{
    if(req.method==='ui/initialize')return {result:{}}
    const value=req.params.name==='set_agent_limit'?{value:10,default:2}:{nodes:[],agentLimit:{value:5,default:5}}
    return {result:{_meta:{sidebar:{value}}}}
  })
  await api.read('sessions')
  await api.read('sessions')
  await api.setAgentLimit(5,10,{expectedDefault:5,default:2})
  assert.deepEqual(calls.map(r=>r.method),['ui/initialize','tools/call','tools/call','tools/call'])
  assert.deepEqual(calls.slice(1).map(r=>r.params.name),['show_agents','show_agents','set_agent_limit'])
})

test('an unbound panel only offers global settings',()=>{
  const {context,$,box,updates,sent}=limitFixture()
  box.close()
  context.sessions={selected:'',nodes:[],warning:'等待会话',agentLimit:{value:10,default:5}}
  context.showTree()
  $('agentLimit').onclick()
  assert.equal($('limitGlobal')['aria-pressed'],'true')
  assert.equal($('limitChat').disabled,true)
  assert.deepEqual(updates,[])
  assert.deepEqual(sent,[])
})

test('a chat starts on the current default and overrides it independently until reset',async()=>{
  const {context,$,writes,buttons,input,storage,updates,sent}=limitFixture()
  assert.equal($('limitChat')['aria-pressed'],'true')
  assert.equal(input.valueAsNumber,5)
  assert.equal($('limitLabel').textContent,'默认 5 · 最高 10')
  for(let n=6;n<=10;n++){
    assert.equal($('limitUp').disabled,false)
    $('limitUp').onclick()
    assert.equal(input.valueAsNumber,n)
  }
  assert.equal($('limitUp').disabled,true)
  for(const invalid of ['0','1.5','11']){
    input.value=invalid
    input.oninput()
    assert.ok(buttons.at(-1).disabled)
  }
  input.value='10'
  input.oninput()
  assert.equal(buttons.at(-1).disabled,false)
  await buttons.at(-1).onclick()
  assert.equal($('limitLabel').textContent,'对话 10 · 最高 10')
  assert.deepEqual(writes,[])
  $('agentLimit').onclick()
  $('limitGlobal').onclick()
  assert.equal(input.valueAsNumber,5)
  input.value='2'
  input.oninput()
  await buttons.at(-1).onclick()
  assert.deepEqual(writes,[[5,10,{expectedDefault:5,default:2}]])
  assert.equal($('limitLabel').textContent,'对话 10 · 最高 10')
  const first=context.sessions
  context.sessions={selected:'other',nodes:[agent('other')],agentLimit:first.agentLimit}
  context.showTree()
  assert.equal($('limitLabel').textContent,'默认 2 · 最高 10')
  context.sessions=first
  context.showTree()
  $('agentLimit').onclick()
  assert.equal(input.valueAsNumber,10)
  $('limitDefault').onclick()
  assert.equal(input.valueAsNumber,2)
  await buttons.at(-1).onclick()
  assert.equal(storage.size,0)
  assert.equal($('limitLabel').textContent,'默认 2 · 最高 10')
  context.sessions.agentLimit={value:10,default:8}
  context.showTree()
  assert.equal($('limitLabel').textContent,'默认 8 · 最高 10')
  assert.equal(writes.length,1)
  assert.deepEqual(updates,[])
  assert.deepEqual(sent,[])
})

test('polling updates an inherited default but preserves an edited chat draft',async()=>{
  const {context,$,writes,buttons,input,box,updates,sent}=limitFixture()
  context.sessions.agentLimit={value:10,default:3}
  context.showTree()
  assert.equal(input.valueAsNumber,3)
  input.value='10'
  input.oninput()
  const save=buttons.at(-1)
  for(const value of [5,10,5]){
    context.sessions.agentLimit={value,default:2}
    context.showTree()
    assert.ok(box.open)
    assert.equal(input.valueAsNumber,10)
    assert.equal(Number(input.max),10)
    assert.equal(save.disabled,false)
    assert.equal($('actionNote').textContent,'')
  }
  await save.onclick()
  assert.equal(box.open,false)
  assert.equal($('limitLabel').textContent,'对话 10 · 最高 10')
  assert.deepEqual(writes,[])
  assert.deepEqual(updates,[])
  assert.deepEqual(sent,[])
})

test('legacy snapshots permit a local ten-agent assignment without rewriting old settings',async()=>{
  for(const agentLimit of [{value:5},{value:10},{value:5,preference:{file:'AGENTS.md',value:10}}]){
    const {context,$,writes,buttons,input,updates,sent}=limitFixture(agentLimit)
    assert.equal($('limitLabel').textContent,'默认 5 · 最高 10')
    assert.equal(input.valueAsNumber,5)
    input.value='10'
    input.oninput()
    context.showTree()
    context.showTree()
    assert.equal(buttons.at(-1).disabled,false)
    await buttons.at(-1).onclick()
    assert.equal($('limitLabel').textContent,'对话 10 · 最高 10')
    assert.deepEqual(sent,[])
    $('assign').onclick()
    $('orderText').value='核对测试'
    await buttons.at(-1).onclick()
    assert.equal(sent.length,1)
    assert.match(sent[0],/10 个子代理.*\n核对测试/)
    assert.deepEqual(writes,[])
    assert.deepEqual(updates,[])
  }
})

test('an open read-only global tab unlocks when the upgraded service reports defaults',()=>{
  const {context,$,input,writes}=limitFixture({value:5})
  $('limitGlobal').onclick()
  assert.equal(input.disabled,true)
  context.sessions.agentLimit={value:10,default:2}
  context.showTree()
  assert.equal(input.disabled,false)
  assert.equal(input.valueAsNumber,2)
  assert.equal($('limitNotice').hidden,true)
  assert.deepEqual(writes,[])
})

test('only explicit assignment uses a chat override or the latest inherited default',async()=>{
  const {context,$,buttons,box,input,sent,updates}=limitFixture()
  async function dispatch(n){
    $('assign').onclick()
    $('orderText').value='核对测试'
    assert.match($('actionContent').innerHTML,new RegExp(n+' 个子代理'))
    const previous=sent.length
    await buttons.at(-1).onclick()
    assert.equal(sent.length,previous+1)
    assert.match(sent.at(-1),new RegExp(n+' 个子代理.*\\n核对测试'))
  }
  box.close()
  assert.deepEqual(sent,[])
  await dispatch(5)
  $('agentLimit').onclick()
  input.value='10'
  input.oninput()
  await buttons.at(-1).onclick()
  assert.equal(sent.length,1)
  context.sessions.agentLimit={value:10,default:2}
  context.showTree()
  await dispatch(10)
  context.sessions={selected:'other',nodes:[agent('other')],agentLimit:{value:10,default:2}}
  context.showTree()
  await dispatch(2)
  $('assign').onclick()
  $('orderText').value='复查'
  context.sessions.agentLimit={value:10,default:3}
  context.showTree()
  assert.match($('orderPrompt').textContent,/3 个子代理/)
  await buttons.at(-1).onclick()
  assert.equal(sent.length,4)
  assert.match(sent.at(-1),/3 个子代理.*\n复查/)
  context.sessions.nodes.push({...agent('child','other'),path:'/root/child'})
  $('foldRows').onclick({target:{closest:()=>({dataset:{followAgent:'child'}})}})
  assert.match($('actionContent').innerHTML,/追加以下任务/)
  assert.doesNotMatch($('actionContent').innerHTML,/分工|并发/)
  assert.deepEqual(updates,[])
})

test('saving a global preference carries its snapshot and leaves the composer untouched',async()=>{
  for(const remember of [true,false]){
    const preference={file:'AGENTS.md',value:5}
    const {writes,$,buttons,input,updates,sent}=limitFixture({value:10,default:5,preference})
    $('limitGlobal').onclick()
    assert.equal(input.valueAsNumber,5)
    assert.equal($('rememberLimit').checked,true)
    input.value='2'
    input.oninput()
    $('rememberLimit').checked=remember
    $('rememberLimit').onchange()
    await buttons.at(-1).onclick()
    assert.deepEqual(writes,[[10,10,{expectedDefault:5,default:2,preference,remember}]])
    assert.equal($('limitLabel').textContent,'默认 2 · 最高 10')
    $('agentLimit').onclick()
    $('limitGlobal').onclick()
    assert.equal(input.valueAsNumber,2)
    assert.equal($('rememberLimit').checked,remember)
    assert.deepEqual(updates,[])
    assert.deepEqual(sent,[])
  }
})

test('a failed save or a switch during save never publishes the draft',async()=>{
  for(const switched of [true,false]){
    const {context,$,buttons,updates,sent}=limitFixture()
    $('limitGlobal').onclick()
    context.nativePanel.setAgentLimit=async()=>{
      if(!switched)throw Error('failure')
      context.sessions={selected:'new',nodes:[agent('new')],agentLimit:{value:10,default:4}}
      context.showTree()
      return {value:10,default:6}
    }
    $('limitUp').onclick()
    await buttons.at(-1).onclick()
    assert.deepEqual(updates,[])
    assert.deepEqual(sent,[])
    assert.equal(context.sessions.agentLimit.default,switched?4:5)
  }
})

test('plain wheel zooms around pointer and Shift scrolls without changing scale',()=>{
  const {display,$,page}=panelFixture()
  display([agent('root'),agent('a','root','running')])
  const map=$('map')
  const view=()=>map.viewBox.split(' ').map(Number)
  const wheel={clientX:83,clientY:165,deltaMode:0,deltaY:-100,preventDefault(){}}
  const before=view()
  map.wheel(wheel)
  const after=view()
  assert.ok(after[2]<before[2])
  for(const [axis,ratio] of [[0,73/map.clientWidth],[1,100/map.clientHeight]]){
    assert.ok(Math.abs(after[axis]-before[axis]+ratio*(after[axis+2]-before[axis+2]))<1e-8)
  }
  map.wheel({...wheel,shiftKey:true,deltaY:0,deltaX:6})
  assert.ok(view()[1]>after[1])
  assert.equal(view()[2],after[2])
  assert.equal(page.scrollTop,0)
  map.wheel({...wheel,shiftKey:true,deltaY:-6})
  assert.ok(Math.abs(view()[1]-after[1])<1e-8)
  map.wheel({...wheel,deltaY:100})
  assert.ok(Math.abs(view()[2]-before[2])<1e-8)
})

test('a short graph pans without moving the panel even when the panel can scroll',()=>{
  const {display,$,page}=panelFixture()
  display([agent('root'),agent('a','root','running')])
  const map=$('map')
  const wheel={shiftKey:true,deltaMode:0,deltaY:120,preventDefault(){}}
  const y=()=>Number(map.viewBox.split(' ')[1])
  const scale=map.clientWidth/Number(map.viewBox.split(' ')[2])
  map.wheel(wheel)
  assert.ok(y()*scale>120&&y()*scale<=180)
  map.wheel({...wheel,deltaY:-120})
  assert.ok(Math.abs(y())<1e-8)
  $('fitMap').onclick()
  page.scrollHeight=1200
  page.scrollTop=123
  map.wheel(wheel)
  const edge=y()
  assert.ok(edge*scale>120)
  map.wheel(wheel)
  map.wheel({...wheel,shiftKey:false,deltaY:0,deltaX:20})
  assert.equal(y(),edge)
  assert.equal(page.scrollTop,123)
  $('agents').wheel({...wheel,target:map,deltaMode:1,deltaY:3})
  assert.equal(page.scrollTop,123)
  $('agents').wheel({...wheel,target:$('foldBar'),deltaMode:1,deltaY:3})
  assert.equal(page.scrollTop,243)
})

test('Shift wheel accelerates horizontal notches but preserves fine deltas and page units',()=>{
  const {display,$,page}=panelFixture(295,320)
  display([agent('r'),...Array.from({length:18},(_,i)=>agent(String(i),'r','running'))])
  page.scrollHeight=3000
  const map=$('map')
  const y=()=>Number(map.viewBox.split(' ')[1])*map.clientWidth/Number(map.viewBox.split(' ')[2])
  const wheel={shiftKey:true,deltaMode:0,deltaX:100,deltaY:0,preventDefault(){}}
  map.wheel(wheel)
  assert.ok(Math.abs(y()-250)<.001)
  map.wheel({...wheel,deltaX:2})
  assert.ok(y()>252&&y()<253)
  map.wheel({...wheel,deltaX:-2})
  assert.ok(Math.abs(y()-250)<.001)
  map.wheel({...wheel,deltaMode:2,deltaX:1})
  assert.ok(Math.abs(y()-250-map.clientHeight)<.001)
  assert.equal(page.scrollTop,0)
})

test('zoomed graph keeps wheel events inside both boundaries and over controls',()=>{
  const {display,$,page,wheel}=panelFixture(295,320)
  display([agent('r'),...Array.from({length:12},(_,i)=>agent(String(i),'r','running'))])
  page.scrollHeight=1800
  page.scrollTop=160
  const map=$('map')
  const view=()=>map.viewBox.split(' ').map(Number)
  const full=parseInt(map.style.height)*view()[2]/map.clientWidth
  $('zoomIn').onclick()
  const before=view()
  wheel({shiftKey:true,deltaY:1200})
  const after=view()
  assert.ok(after[1]>before[1]&&Math.abs(after[1]+after[3]-full)<2)
  assert.equal(after[2],before[2])
  wheel({shiftKey:true,deltaY:1200},$('fitMap'))
  assert.deepEqual(view(),after)
  wheel({shiftKey:true,deltaY:-1200})
  wheel({shiftKey:true,deltaY:-1200})
  assert.ok(Math.abs(view()[1])<.001)
  for(let i=0;i<30;i++)wheel({deltaY:-120},$('fitMap'))
  assert.ok(view()[2]<before[2])
  assert.equal(page.scrollTop,160)
  assert.equal(wheel({deltaY:100},$('foldBar')).defaultPrevented,undefined)
})

test('default grouping only folds settled agents, keeping live, errored and waiting branches visible',()=>{
  const {display,$}=panelFixture()
  const nodes=[agent('r'),agent('a','r'),agent('b','a','waiting'),agent('c','r','error'),
    agent('d','r','running'),agent('e','r','stopped'),agent('f','r','input')]
  assert.deepEqual(display(nodes),['r','a','b','c','d','f'])
  assert.match($('foldRows').html,/data-follow-agent="e"/)
  nodes[5].status='running'
  assert.equal(display(nodes).length,nodes.length)
  assert.equal($('foldedAgents').hidden,true)
})

test('fold controls retain the selected agent, isolate conversations and release on a new turn',()=>{
  const {display,$}=panelFixture()
  const nodes=[agent('r'),...['a','b','c','d','e'].map((id,i)=>agent(id,'r','done',i))]
  assert.deepEqual(display(nodes),['r','c','d','e'])
  $('foldRows').onclick({target:{closest:()=>({dataset:{showAgent:'a'}})}})
  assert.deepEqual(display(nodes),['r','a','c','d','e'])
  $('foldDone').onclick()
  assert.deepEqual(display(nodes),['r'])
  $('foldRows').onclick({target:{closest:()=>({dataset:{showAgent:'a'}})}})
  assert.deepEqual(display(nodes),['r','a'])
  assert.deepEqual(display([agent('other'),agent('b','other')]),['other','b'])
  nodes[2].status='tool'
  assert.deepEqual(display(nodes),['r','a','b'])
})

test('child cards keep status, task, progress and nickname separate across updates',()=>{
  const {display,$}=panelFixture()
  const child={...agent('a','r','running'),task:'bindings',name:'Curie',brief:'检查分组代码'}
  const card=()=>{
    display([agent('r'),child])
    return $('map').html.split('data-node="a"')[1]
  }
  const lines=()=>Array.from(card().matchAll(/<text [^>]*>([^<]+)<\/text>/g),m=>m[1])
  assert.deepEqual(lines(),['运行中','bindings','检查分组代码','Curie'])
  child.brief='只读对照编辑器选区、分组代码和游戏日志，检查问题'
  assert.ok(card().includes(child.brief))
  const text=lines()
  assert.equal(text.length,5)
  assert.equal(text[1],'bindings')
  assert.match(text[3],/…$/)
  assert.equal(text[4],'Curie')
  child.brief=''
  child.activity='执行命令'
  assert.deepEqual(lines(),['运行中','bindings','等待任务说明','Curie'])
  child.activity='测试分组快捷键'
  assert.equal(lines()[2],'测试分组快捷键')
  child.activity=''
  child.status='done'
  assert.equal(lines()[2],'暂无结果摘要')
})

test('summary uses concrete work, marks name hints, and never repeats generic tool labels',()=>{
  const {display,$,showTree}=panelFixture()
  const child={...agent('a','r','working'),task:'simulation',name:'DemoAgent',brief:'',activity:'处理工具结果'}
  display([agent('r'),child])
  const summary=()=>{
    showTree()
    const card=$('map').html.split('data-node="a"')[1]
    const lines=Array.from(card.matchAll(/data-field="brief"[^>]*>([^<]+)<\/text>/g),m=>m[1])
    assert.ok(lines.length<=2)
    return lines.join('')
  }
  assert.equal(summary(),'模拟逻辑（按名称推测）')
  assert.match($('tree').html,/模拟逻辑（按名称推测）/)
  assert.doesNotMatch($('tree').html+$('map').html,/处理工具结果/)
  child.task='fx'
  child.brief='处理结果'
  assert.equal(summary(),'特效制作（按名称推测）')
  child.brief=child.work='已修改 effects.js'
  assert.match(summary(),/特效制作.*已修改.*effects.js/)
  assert.match($('map').html,/任务类型按名称推测/)
  child.brief='制作爆炸烟尘'
  assert.equal(summary(),child.brief)
  assert.match($('tree').html,/制作爆炸烟尘.*已修改 effects.js/)
  assert.doesNotMatch($('map').html,/推测/)
  child.task='prefix_fx'
  child.brief='PREFIX_FX'
  assert.equal(summary(),child.work)
  child.work=''
  for(const placeholder of ['处理工具结果','正在调用工具…','执行命令','开始执行','更新进度','运行中','编辑文件','长时间无更新 · 处理工具结果','prefix_fx','DemoAgent']){
    child.activity=child.brief=placeholder
    assert.equal(summary(),'等待任务说明')
  }
})

test('folded summaries preserve concrete work and escape text without stale status echoes',()=>{
  const {display,$,showTree}=panelFixture()
  const child={...agent('a','r','done'),task:'tests',brief:'本轮完成',work:'已测试 <demo>',activity:'更新进度'}
  display([agent('r'),child])
  $('foldDone').onclick()
  assert.equal($('foldPreview').textContent,'测试验证 · 已测试 <demo>')
  assert.match($('foldRows').html,/已测试 &lt;demo&gt;/)
  assert.doesNotMatch($('foldRows').html,/本轮完成|更新进度|<demo>/)
  child.brief='完成回归测试'
  showTree()
  assert.equal($('foldPreview').textContent,'完成回归测试')
  assert.match($('foldRows').html,/class="brief">完成回归测试</)
})

test('top-down layout wraps siblings and reserves room for nested descendants',()=>{
  for(const width of [230,295]){
    const {display,$}=panelFixture(width)
    const nodes=[agent('r'),agent('a','r','running'),agent('b','r','running'),
      agent('c','r','running'),agent('d','a','running')]
    display(nodes)
    const points=new Map(Array.from($('map').html.matchAll(/translate\((\d+) (\d+)\).*?data-node="(\w+)"/g),
      ([,x,y,id])=>[id,[+x,+y]]))
    assert.equal(points.size,nodes.length)
    const height=id=>id==='r'?86:110
    for(const n of nodes.slice(1))assert.ok(points.get(n.id)[1]>points.get(n.parent)[1]+height(n.parent))
    assert.equal(points.get('a')[1]===points.get('b')[1],width>=270)
    for(const [a,[x,y]] of points)for(const [b,[u,v]] of points){
      if(a!==b)assert.ok(Math.abs(x-u)>=138||y+height(a)<=v||v+height(b)<=y)
    }
  }
})

function assertCardsInView(map,nodes){
  const [left,top,width,height]=map.viewBox.split(/\s+/).map(Number)
  assert.ok([left,top,width,height].every(Number.isFinite)&&width>0&&height>0)
  const cards=Array.from(map.html.matchAll(/<g [^>]*translate\(([-.\d]+)[ ,]+([-.\d]+)\)[^>]*data-node="([^"]+)"[^>]*>[\s\S]*?<rect ([^>]+)>/g))
  assert.deepEqual(cards.map(m=>m[3]).sort(),nodes.map(n=>n.id).sort())
  for(const [,tx,ty,id,rect] of cards){
    const attrs=Object.fromEntries(Array.from(rect.matchAll(/(\w+)="([^"]+)"/g),([,k,v])=>[k,Number(v)]))
    const x=+tx+(attrs.x??0),y=+ty+(attrs.y??0)
    assert.ok(attrs.width>0&&attrs.height>0)
    assert.ok(x>=left&&y>=top&&x+attrs.width<=left+width&&y+attrs.height<=top+height,
      id+' bounds '+[x,y,x+attrs.width,y+attrs.height]+' outside viewBox '+map.viewBox)
  }
}

for(const [width,height,count,nested] of [[288,410,5],[288,410,9],[288,410,10],[230,280,10],[288,320,9,true]]){
  test('fit shows all '+count+' active agents at '+width+'x'+height+(nested?' across multiple levels':''),()=>{
    const {display,$,wheel,showTree}=panelFixture(width,height)
    const nodes=[agent('root','','running')]
    for(let i=1;i<=count;i++){
      const parent=nested&&i>2?'child'+Math.floor(i/2):'root'
      nodes.push(agent('child'+i,parent,'running'))
    }
    display(nodes)
    wheel({clientX:90,clientY:180,deltaY:-120})
    wheel({shiftKey:true,deltaY:120})
    $('fitMap').onclick()
    assertCardsInView($('map'),nodes)
    showTree()
    assertCardsInView($('map'),nodes)
  })
}

test('fit follows height changes and new rows, then respects manual zoom on data refresh',()=>{
  const {display,$,showTree,resize}=panelFixture(288,410)
  const nodes=[agent('root','','running'),...Array.from({length:8},(_,i)=>agent('child'+i,'root','running'))]
  const map=$('map')
  display(nodes)
  $('fitMap').onclick()
  resize(288,230)
  assertCardsInView(map,nodes)
  nodes.push(agent('new','root','running'))
  showTree()
  assertCardsInView(map,nodes)
  resize(230,160)
  assertCardsInView(map,nodes)
  const fitted=map.viewBox
  $('zoomOut').onclick()
  assertCardsInView(map,nodes)
  $('zoomIn').onclick()
  const manual=map.viewBox
  assert.notEqual(manual,fitted)
  nodes[2].status='tool'
  showTree()
  assert.equal(map.viewBox,manual)
  $('fitMap').onclick()
  assertCardsInView(map,nodes)
})

test('status labels stay readable for old and unexpected states',()=>{
  const app=fs.readFileSync(path.join(__dirname,'app.js'),'utf8')
  const label=vm.runInNewContext(app.slice(app.indexOf('const labels='),app.indexOf('const isActive='))+'\nstatusLabel')
  assert.equal(label({status:'working'}),'处理结果')
  assert.equal(label({status:'unknown',activity:'编辑文件'}),'编辑中')
  for(const status of [undefined,null,'','new_status','constructor'])assert.equal(label({status}),'待同步')
})

test('automatic folding can be preset, follows a thread across reloads and restores normal grouping when off',()=>{
  const saved=new Map()
  const storage={getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v),removeItem:k=>saved.delete(k)}
  const panel=panelFixture()
  panel.context.window.localStorage=storage
  panel.context.empty=String
  const {$,display}=panel
  display([agent('r')])
  assert.equal($('foldBar').hidden,false)
  assert.equal($('foldDone').disabled,true)
  assert.equal($('autoFold')['aria-pressed'],'false')
  $('autoFold').onclick()
  const nodes=[agent('r'),agent('a','r'),agent('b','r','stopped')]
  assert.deepEqual(display(nodes),['r'])
  assert.equal($('autoFold')['aria-pressed'],'true')
  assert.equal($('foldBar').hidden,false)
  assert.equal($('foldDone').disabled,true)
  assert.deepEqual(display([agent('other'),agent('a','other')]),['other','a'])
  assert.equal($('autoFold')['aria-pressed'],'false')
  const reload=panelFixture()
  reload.context.window.localStorage=storage
  assert.deepEqual(reload.display(nodes),['r'])
  reload.$('autoFold').onclick()
  assert.deepEqual(display(nodes),['r','a','b'])
  assert.equal($('foldDone').disabled,false)
  assert.equal(saved.size,0)
})

test('auto-fold hides stale agents without marking them done and restores only the agent that resumes',()=>{
  const {$,display,showTree}=panelFixture()
  const nodes=[agent('r','','tool'),agent('research','r','stale'),agent('reserve','r','stale'),
    ...Array.from({length:12},(_,i)=>agent('past'+i,'r'))]
  display(nodes)
  $('foldDone').onclick()
  assert.equal($('shownAgents').textContent,'已显示 2 / 14')
  $('autoFold').onclick()
  assert.equal($('agentCount').textContent,'活跃 0')
  assert.equal($('shownAgents').textContent,'已显示 0 / 14')
  assert.equal($('foldCount').textContent,'已收起 · 14')
  assert.equal($('foldRows').html.match(/久未更新/g).length,2)
  assert.doesNotMatch($('map').html+$('tree').html,/research|reserve/)
  nodes[1].status='editing'
  showTree()
  assert.equal($('agentCount').textContent,'活跃 1')
  assert.equal($('shownAgents').textContent,'已显示 1 / 14')
  assert.match($('map').html,/data-node="research"/)
  assert.match($('tree').html,/data-agent="research"/)
  assert.doesNotMatch($('foldRows').html,/research/)
  assert.match($('foldRows').html,/reserve · reserve · 久未更新/)
  $('autoFold').onclick()
  assert.deepEqual(display(nodes),['r','research','reserve'])
})

test('stale ancestors stay with visible descendants and manual restores last for one turn',()=>{
  const {$,display,context}=panelFixture()
  const nodes=[agent('r','','stale'),agent('p','r','stale'),{...agent('a','p','stale'),started:1}]
  display(nodes)
  $('autoFold').onclick()
  assert.deepEqual(display(nodes),['r'])
  $('foldRows').onclick({target:{closest:()=>({dataset:{showAgent:'a'}})}})
  assert.deepEqual(display(nodes),['r','p','a'])
  assert.ok(context.window.sidebarFeatures.canFold(nodes[2]))
  assert.equal($('foldDone').disabled,true)
  nodes[2].started=2
  assert.deepEqual(display(nodes),['r'])
  for(const status of ['running','input','waiting','error','pending','unavailable']){
    nodes[2].status=status
    assert.deepEqual(display(nodes),['r','p','a'])
  }
})

test('auto-fold keeps active branches, respects manual restores and works when storage is blocked',()=>{
  const {context,$,display}=panelFixture()
  Object.defineProperty(context.window,'localStorage',{get(){throw Error('blocked')}})
  const nodes=[agent('r'),agent('p','r'),agent('a','p','running'),agent('e','r','error'),
    {...agent('b','r'),started:1}]
  display(nodes)
  $('autoFold').onclick()
  assert.deepEqual(display(nodes),['r','p','a','e'])
  nodes[2].status='done'
  assert.deepEqual(display(nodes),['r','e'])
  $('foldRows').onclick({target:{closest:()=>({dataset:{showAgent:'a'}})}})
  assert.deepEqual(display(nodes),['r','p','a','e'])
  $('foldDone').onclick()
  assert.deepEqual(display(nodes),['r','e'])
  nodes[2].status='tool'
  assert.deepEqual(display(nodes),['r','p','a','e'])
  $('foldRows').onclick({target:{closest:()=>({dataset:{showAgent:'b'}})}})
  assert.deepEqual(display(nodes),['r','p','a','e','b'])
  nodes[4].started=2
  assert.deepEqual(display(nodes),['r','p','a','e'])
  assert.deepEqual(display([agent('other'),agent('b','other')]),['other','b'])
  assert.deepEqual(display(nodes),['r','p','a','e'])
  $('autoFold').onclick()
  assert.equal($('autoFold')['aria-pressed'],'false')
})

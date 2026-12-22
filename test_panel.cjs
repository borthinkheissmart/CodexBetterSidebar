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

function panelFixture(width=295){
  const elements=new Map()
  const page={scrollTop:0,clientHeight:700,scrollHeight:700}
  function $(id){
    if(!elements.has(id))elements.set(id,{
      clientWidth:width,get clientHeight(){return parseInt(this.style.height)||500},style:{},
      contains(target){return target===this},
      setAttribute(name,value){this[name]=value},
      addEventListener(name,fn){this[name]=fn},
      getBoundingClientRect(){return {left:10,top:65}},
      getContext(){return {measureText:s=>({width:s.length*10})}}
    })
    return elements.get(id)
  }
  const context={
    $,window:{},sessions:null,focusedAgent:'',esc:String,statusLabel:n=>n.status,isActive:()=>false,
    put:(id,html)=>{$(id).html=html},render(){},getComputedStyle:()=>({fontFamily:'sans-serif'}),
    document:{scrollingElement:page,addEventListener(){},querySelectorAll:()=>[],createElement:$},
    setInterval(){},ResizeObserver:class{observe(){}}
  }
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'features.js'),'utf8'),context)
  const {project,draw}=context.window.sidebarFeatures
  const display=nodes=>{
    context.sessions={selected:nodes[0].id,nodes}
    context.showTree=()=>display(nodes)
    const visible=project(nodes)
    draw(visible)
    return Array.from(visible,n=>n.id)
  }
  return {$,display,page}
}
const agent=(id,parent='',status='done',updated=1)=>({id,parent,status,updated,task:id,name:id,brief:id})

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

test('Shift wheel scrolls the panel past the map edge and pans a short graph',()=>{
  const {display,$,page}=panelFixture()
  display([agent('root'),agent('a','root','running')])
  const map=$('map')
  const wheel={shiftKey:true,deltaMode:0,deltaY:120,preventDefault(){}}
  const y=()=>Number(map.viewBox.split(' ')[1])
  map.wheel(wheel)
  assert.ok(y()>0)
  map.wheel({...wheel,deltaY:-60})
  assert.ok(Math.abs(y())<1e-8)
  $('fitMap').onclick()
  page.scrollHeight=1200
  map.wheel(wheel)
  assert.equal(page.scrollTop,120)
  $('agents').wheel({...wheel,deltaMode:1,deltaY:3})
  assert.equal(page.scrollTop,168)
  map.wheel({...wheel,shiftKey:false,deltaY:0,deltaX:20})
  assert.equal(page.scrollTop,188)
})

test('only settled agents fold, keeping live, errored and waiting branches visible',()=>{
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
  assert.deepEqual(lines(),['running','bindings','检查分组代码','Curie'])
  child.brief='只读对照编辑器选区、分组代码和游戏日志，检查问题'
  assert.ok(card().includes(child.brief))
  const text=lines()
  assert.equal(text.length,5)
  assert.equal(text[1],'bindings')
  assert.match(text[3],/…$/)
  assert.equal(text[4],'Curie')
  child.brief=''
  child.activity='执行命令'
  assert.deepEqual(lines(),['running','bindings','执行命令','Curie'])
  child.activity=''
  assert.equal(lines()[2],'等待进度更新')
  child.status='done'
  assert.equal(lines()[2],'暂无结果摘要')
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

test('status labels stay readable for old and unexpected states',()=>{
  const app=fs.readFileSync(path.join(__dirname,'app.js'),'utf8')
  const label=vm.runInNewContext(app.slice(app.indexOf('const labels='),app.indexOf('const isActive='))+'\nstatusLabel')
  assert.equal(label({status:'working'}),'处理结果')
  assert.equal(label({status:'unknown',activity:'编辑文件'}),'编辑中')
  for(const status of [undefined,null,'','new_status','constructor'])assert.equal(label({status}),'待同步')
})

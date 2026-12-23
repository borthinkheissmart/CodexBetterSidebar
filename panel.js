// MCP Apps bridge. Runs only in the embedded view, without any loopback credentials.
;(() => {
  const tab = document.body.dataset.panel
  const tool = tab === 'agents' ? 'show_agents' : 'show_git'
  const bundle=window.sidebarOriginalBundle||document.currentScript?.textContent
  let sequence = window.sidebarSequence||0
  let revision='',lastProbe=0,queued=null
  const pending = new Map()
  function post(msg) {
    parent.postMessage({jsonrpc:'2.0', ...msg}, '*')
  }
  function connectionError(){
    return Object.assign(Error('连接暂时中断，正在自动重试。若持续无响应，请关闭此标签并重新打开。'),{transient:true})
  }
  function rpcError(error){
    const reason=String(error.message||'')
    if(/denied|forbidden|not allowed|permission|unauthori[zs]ed|cancelled|canceled|拒绝|权限|取消/i.test(reason))
      return Object.assign(Error('客户端未允许本次请求，请检查 MCP 权限。'),{notSent:true})
    if(/transport closed|connection (?:closed|lost|reset)|disconnected|timed? ?out|not (?:yet )?ready|server (?:starting|restarting)|连接已断开/i.test(reason))
      return connectionError()
    if(/unknown MCP server/i.test(reason))return Error('未找到 better_sidebar，请在 Codex 的 MCP 设置中检查是否已启用。')
    return Error('客户端调用工具失败'+(Number.isInteger(error.code)?'（'+error.code+'）':'')+'，请重新打开此标签。')
  }
  function rpc(method,params) {
    return new Promise((resolve,reject)=>{
      const id=++sequence
      const timeout=setTimeout(()=>{
        pending.delete(id)
        reject(params?.name==='git_action'||params?.name==='set_agent_limit'||method==='ui/message'
          ?Error('请求结果未确认，请先核实执行情况。'):connectionError())
      },params?.name==='git_action'?55000:12000)
      pending.set(id,{resolve,reject,timeout})
      post({id,method,params})
    })
  }
  let gitRead=0, gitScope='', gitRepo=''
  function currentScope(repo){
    if(tab!=='git'||!gitScope||repo!==gitRepo)
      throw Error('当前对话尚未匹配此仓库，请刷新 Git 面板。')
    return gitScope
  }
  window.addEventListener('message',({source,data})=>{
    if(source!==parent||data?.jsonrpc!=='2.0')return
    const p=pending.get(data.id)
    if(!p||data.method)return
    clearTimeout(p.timeout)
    pending.delete(data.id)
    if(data.error)p.reject(rpcError(data.error))
    else p.resolve(data.result)
  })
  let handshake=window.sidebarSequence?Promise.resolve():null
  function ready(){
    if(!handshake)handshake=rpc('ui/initialize',{
      appInfo:{name:'Better Sidebar',version:'2.4.0'},
      appCapabilities:{},protocolVersion:'2026-01-26'
    }).then(()=>{
      post({method:'ui/notifications/initialized'})
    }).catch(error=>{
      handshake=null
      throw error
    })
    return handshake
  }
  // Never replay a message, Git write or confirmation after a lost response.
  async function readTool(args){
    const delays=[500,1500]
    for(let attempt=0;;attempt++){
      try{
        await ready()
        return await rpc('tools/call',{name:tool,arguments:args})
      }catch(error){
        if(!error.transient||attempt>=delays.length||document.hidden)throw error
        await new Promise(resolve=>setTimeout(resolve,delays[attempt]))
        if(document.hidden)throw error
      }
    }
  }
  async function checkView(manual){
    if(pending.size||document.hidden)return ''
    const current=document.body.dataset.build
    if(current&&revision===current){queued=null;return ''}
    if(revision&&queued?.revision===revision)return queued.apply
    if(!revision&&!manual&&Date.now()-lastProbe<30000)return ''
    lastProbe=Date.now()
    // Only request the bundled view for this card from the parent MCP bridge.
    // No external URLs, command output, chat or Git data are used as a view.
    let view
    if(revision){
      view=(await readTool({kind:'view'}))?._meta?.sidebarView
    }else{
      // Older, still-running stdio workers also serve live resources from disk.
      const uri='ui://better-sidebar/'+tool+'.html'
      const result=await rpc('resources/read',{uri})
      view=result?.contents?.find(item=>item.uri===uri)
    }
    if(!view||view.mimeType!=='text/html;profile=mcp-app'||typeof view.text!=='string'||
       !['ui://better-sidebar/'+tool+'.html','ui://better-sidebar/v2.1.0/'+tool+'.html'].includes(view.uri))
      throw Error('无法验证界面版本')
    const page=new DOMParser().parseFromString(view.text,'text/html')
    const script=page.scripts[0]
    if(page.body.dataset.panel!==tab||page.scripts.length!==1||script.src||
       (revision&&page.body.dataset.build!==revision))throw Error('界面版本不匹配')
    if(!revision&&script.textContent===bundle&&
        page.querySelector('style')?.textContent===document.querySelector('style')?.textContent&&
        page.querySelector('footer span')?.textContent===document.querySelector('footer span')?.textContent)return ''
    const expected=revision
    const apply=()=>{
      if(pending.size||revision!==expected)return false
      window.sidebarSequence=sequence
      window.sidebarOriginalBundle=script.textContent
      window.sidebarFeatures?.dispose()
      window.sidebarFeatures=null
      // document.open removes the previous document's handlers. Scope the new
      // bundle so its top-level constants cannot collide with the previous UI.
      script.textContent=';(()=>{\n'+script.textContent+'\n})()'
      document.open()
      document.write('<!doctype html>'+page.documentElement.outerHTML)
      document.close()
      return true
    }
    queued={revision,apply}
    return apply
  }
  window.sidebarPanel={tab,checkView,async message(text){
    try{await ready()}catch(error){throw Object.assign(error,{notSent:true})}
    const result=await rpc('ui/message',{role:'user',content:[{type:'text',text}]})
    if(result?.isError)throw Object.assign(Error('客户端未接受请求'),{notSent:true})
  },async setDelegation(thread,mode,limit){
    if(tab!=='agents')throw Error('请在子代理面板设置分工模式。')
    await ready()
    const uncertain='分工设置未确认，请刷新后核对。'
    let result
    try{result=await rpc('tools/call',{name:'set_delegation',arguments:{thread,mode,limit}})}
    catch(error){throw error.notSent?error:Error(uncertain)}
    const data=(result?._meta?.sidebar||result?.structuredContent?.sidebar)?.value
    if(data?.error)throw Error(data.error)
    if(result?.isError||data?.saved!==true||data.mode!==mode||data.limit!==limit)throw Error(uncertain)
    return data
  },async setAgentLimit(expected,value,guidance={}){
    if(tab!=='agents')throw Error('请在子代理面板修改默认数量。')
    await ready()
    const uncertain='保存结果未确认，请关闭弹窗并刷新查看全局默认值。'
    let result
    try{result=await rpc('tools/call',{name:'set_agent_limit',arguments:{expected,value,...guidance}})}
    catch(error){throw error.notSent?error:Error(uncertain)}
    const data=(result?._meta?.sidebar||result?.structuredContent?.sidebar)?.value
    if(data?.error)throw Error(data.error)
    if(result?.isError||data?.value!==value||data?.default!==guidance.default)throw Error(uncertain)
    return data
  },async operate(args){
    const scope=currentScope(args.ticket?gitRepo:args.repo)
    await ready()
    if(scope!==gitScope)throw Error('仓库已变化，请重新预览。')
    let result
    try{result=await rpc('tools/call',{name:'git_action',arguments:{...args,scope}})}
    catch(error){
      if(error.transient)throw Error('连接已中断，Git 操作结果未确认。请先核实仓库状态。')
      throw error
    }
    if(scope!==gitScope)throw Error('当前对话已变化，请回原仓库核实操作结果。')
    const data=(result?._meta?.sidebar||result?.structuredContent?.sidebar)?.value
    if(!data||result.isError)throw Error('Git 操作未确认，请检查服务和仓库状态。')
    return data
  },async read(kind,id,path,before){
    // Always request a fresh host-scoped result for this iframe. No persisted ID.
    if(kind==='sessions'){
      const result=await readTool(path?{kind,agent:path,...(before?{before}:{})}:{kind})
      const payload=result?._meta?.sidebar||result?.structuredContent?.sidebar
      const value=payload?.value
      if(result?.isError)throw Error('子代理工具读取失败，请重试。')
      if(value?.sessions)throw Error('当前对话仍在使用旧版服务。请在 MCP 设置里关闭再开启 better_sidebar，然后重新打开此标签。')
      if(!Array.isArray(value?.nodes))throw Error('没有收到子代理数据，请关闭此标签并重新打开。')
      revision=payload.revision||''
      return value
    }
    if(kind==='diff'){
      const scope=currentScope(id)
      const result=await readTool({kind,id,path,scope})
      const payload=result?._meta?.sidebar||result?.structuredContent?.sidebar
      if(scope!==gitScope||result?.isError||payload?.kind!==kind||typeof payload.value!=='string')
        throw Error('无法核对当前仓库或文件，请刷新后重新预览。')
      return payload.value
    }
    const generation=++gitRead
    try{
      const result=await readTool({kind:'git'})
      if(generation!==gitRead)throw Error('已忽略过期的 Git 数据。')
      const payload=result?._meta?.sidebar||result?.structuredContent?.sidebar
      if(result?.isError||payload?.kind!=='git')throw Error('Git 读取失败，请检查服务和仓库。')
      const value=payload.value
      // Older workers serve the new UI from disk, but their repository picker
      // can return a different project's data. Never render or reuse that data.
      if(value?.binding===undefined&&Array.isArray(value?.repos)&&typeof value.selected==='string'){
        gitRepo=gitScope=''
        revision=payload.revision||''
        return {code:'legacy',selected:'',repos:[],files:[],commits:[],actions:false,
          warning:'此对话仍连接旧版服务。请在 Codex 设置 → MCP 中重新加载 better_sidebar，再打开 Git 面板。',
          guidance:'旧服务无法识别当前对话，已暂停显示仓库和执行 Git 操作。'}
      }
      if(value?.binding!=='thread'||typeof value.selected!=='string'||
          (value.selected&&(!value.scope||typeof value.scope!=='string')))
        throw Error('Git 服务返回的数据不完整，请刷新后重试。')
      gitRepo=value.selected
      gitScope=gitRepo?value.scope:''
      revision=payload.revision||''
      return value
    }catch(error){
      if(generation===gitRead)gitRepo=gitScope=revision=''
      throw error
    }
  }}
})()

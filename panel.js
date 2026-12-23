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
  let initial
  window.addEventListener('message',({source,data})=>{
    if(source!==parent||data?.jsonrpc!=='2.0')return
    if(tab==='git'&&data.method==='ui/notifications/tool-result')initial=data.params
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
      appInfo:{name:'Better Sidebar',version:'2.3.1'},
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
    await ready()
    let result
    try{result=await rpc('tools/call',{name:'git_action',arguments:args})}
    catch(error){
      if(error.transient)throw Error('连接已中断，Git 操作结果未确认。请先核实仓库状态。')
      throw error
    }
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
    let result=initial
    initial=null
    let payload=result?._meta?.sidebar||result?.structuredContent?.sidebar
    if(!payload||payload.kind!==kind||path||(id&&id!==payload.value?.selected)){
      result=await readTool({kind,id,path})
      payload=result?._meta?.sidebar||result?.structuredContent?.sidebar
    }
    if(!payload||result.isError)throw Error('面板读取失败，请检查会话或仓库。')
    revision=payload.revision||''
    return payload.value
  }}
})()

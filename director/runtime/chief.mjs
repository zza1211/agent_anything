/** One isolated OpenCode V2 conversation turn. All I/O crosses the parent's pipes. */
import { createInterface } from 'node:readline'
import { OpenCode } from '@opencode/sdk'
import { Plugin } from '@opencode/plugin'
import path from 'node:path'

const input = createInterface({ input:process.stdin, crlfDelay:Infinity })
const pending = new Map()
let seq = 0
function rpc(op, data={}) {
  const id = ++seq
  return new Promise((resolve,reject) => {
    pending.set(id,{resolve,reject})
    process.stdout.write(JSON.stringify({id,op,...data})+'\n')
  })
}
input.on('line', line => {
  const {id,value,error} = JSON.parse(line)
  const waiter=pending.get(id)
  pending.delete(id)
  if (error) waiter?.reject(new Error('Director rejected request'))
  else waiter?.resolve(value)
})
input.on('close',()=>process.exit(0))

// Adapt one non-streaming OpenAI Chat response to the SDK's streaming transport.
// OpenCode alone dispatches calls, maintains message order, and decides when to finish.
const endpoint='http://127.0.0.1:1/v1'
async function transport(input, init) {
  const req=new Request(input,init)
  if (req.url!==endpoint+'/chat/completions' || req.method!=='POST') throw Error('Forbidden transport')
  const result=await rpc('completion',{body:await req.json()})
  const {content,tool_calls}=result.message
  const delta={role:'assistant',content:content||''}
  if (tool_calls?.length) delta.tool_calls=tool_calls.map((t,index)=>({...t,index}))
  const frame=(choices,usage)=>'data: '+JSON.stringify({
    id:'chatcmpl-'+seq,model:'director',object:'chat.completion.chunk',
    created:Math.floor(Date.now()/1000),choices,usage
  })+'\n\n'
  const stream=frame([{index:0,delta,finish_reason:null}])+
    frame([{index:0,delta:{},finish_reason:delta.tool_calls?'tool_calls':'stop'}])+
    frame([],result.usage)+'data: [DONE]\n\n'
  return new Response(stream,{headers:{'Content-Type':'text/event-stream'}})
}

const {policy,tools,prompt}=await rpc('init')
const plugin=Plugin.define({id:'director-tools',async setup(ctx){
  await ctx.tool.transform(editor=>{
    for(const t of editor.list())editor.remove(t.id)
    for(const t of tools)editor.add({
      name:t.name,description:t.description,input:t.parameters,options:{codemode:false},
      async execute(args){
        const value=await rpc('tool',{name:t.name,args})
        return {content:JSON.stringify(value)}
      }
    })
  })
}})
const config={
  model:'local/director',
  providers:{local:{name:'Director',env:['DIRECTOR_PIPE'],package:'@opencode/ai/providers/openai-compatible',
    settings:{baseURL:endpoint},models:{director:{name:'director'}}}},
  agents:{chief:{mode:'primary',system:policy,permissions:[
    {action:'*',resource:'*',effect:'deny'},
    ...tools.map(t=>({action:t.name,resource:'*',effect:'allow'}))
  ]}}
}
const cwd=process.cwd()
const host=await OpenCode.create({
  plugins:[plugin], database:{path:path.join(cwd,'runtime.db')},models:{fetch:false},
  fs:{filewatcher:false,fff:false},config:{content:JSON.stringify(config),project:false,claude:false},
  fetch:transport, log:{level:'warn',emit:()=>{}}
})
try {
  const {id:sessionID}=await host.session.create({location:{directory:cwd},title:'工作调查',
    agent:'chief',model:{id:'director',providerID:'local'}})
  let text=prompt
  while(text){
    await host.session.prompt({sessionID,text})
    await host.session.wait({sessionID})
    const messages=(await host.message.list({sessionID,limit:12})).data
    const msg=messages.find(m=>m.type==='assistant')
    if(!msg || msg.error)throw Error('OpenCode session failed')
    const answer=msg.content.filter(c=>c.type==='text').map(c=>c.text).join('\n')
    text=await rpc('answer',{answer})
  }
} finally {
  await host.close()
  input.close()
}

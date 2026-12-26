// Runs inside a fresh Docker namespace. Only loopback. No host credentials.
import {createServer} from 'node:http'
import {spawn} from 'node:child_process'
import {mkdirSync,readFileSync,writeFileSync,existsSync,realpathSync} from 'node:fs'
import {once} from 'node:events'
import {networkInterfaces} from 'node:os'
import {createInterface} from 'node:readline'
import assert from 'node:assert/strict'
assert.deepEqual(Object.keys(networkInterfaces()).filter(x=>x!=='lo'),[])
const lines=createInterface({input:process.stdin,crlfDelay:Infinity})
const send=x=>process.stdout.write(JSON.stringify(x)+'\n')
async function mcp(){
 for await(const line of lines){
  const {id,method,params}=JSON.parse(line)
  if(id===undefined)continue
  const reply={jsonrpc:'2.0',id}
  if(method==='initialize')reply.result={protocolVersion:params.protocolVersion,capabilities:{tools:{}},serverInfo:{name:'local-input',version:'1'}}
  else if(method==='ping')reply.result={}
  else if(method==='tools/list')reply.result={tools:[{name:'read_material',description:'Read a local text file in /input. Use the absolute path supplied in the task.',
     annotations:{readOnlyHint:true,destructiveHint:false,openWorldHint:false},
     inputSchema:{type:'object',properties:{file_path:{type:'string'}},required:['file_path'],additionalProperties:false}}]}
  else if(method==='tools/call'&&params.name==='read_material'){
   let value
   try{
    const path=params.arguments.file_path
    if((path==='/input/prompt.txt'||path.startsWith('/input/materials/')) &&
       realpathSync(path)===path) value=readFileSync(path,'utf8')
   }catch{}
   reply.result={content:[{type:'text',text:value??'File not found'}],isError:value===undefined}
  }else reply.error={code:-32601,message:'Unsupported local request'}
  send(reply)
 }
}
if(process.argv[2]==='--mcp'){await mcp();process.exit(0)}
const upstream=new Map()
let seq=0,started=false,completed=false,activeChild
const server=createServer(async(req,res)=>{
 try{
  let raw=''
  req.setEncoding('utf8')
  for await(const b of req)raw+=b
  if(req.method!=='POST'||!raw){res.writeHead(404);res.end('{}');return}
  const id=++seq
  upstream.set(id,res)
  send({type:'request',id,path:req.url.split('?')[0],beta:req.headers['anthropic-beta'],body:JSON.parse(raw)})
 }catch{res.writeHead(400);res.end('{}')}
})
server.listen(0,'127.0.0.1')
await once(server,'listening')
const endpoint='http://127.0.0.1:'+server.address().port,api=endpoint+'/v1'
async function launch({client,model,prompt}){
 const root='/clients/node_modules/',home='/home/node/session'
 mkdirSync(home,{recursive:true})
 const quiet={PATH:process.env.PATH,HOME:home,LOCAL_TOKEN:'local-only-placeholder',
   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:'1',DISABLE_AUTOUPDATER:'1',DSH_TELEMETRY_MODE:'OFF',
   DO_NOT_TRACK:'1',NO_COLOR:'1',TERM:'dumb'}
 const cfg=[
  {id:'llm-pi-ai',config:{providers:{gateway:{apiKeyEnv:'LOCAL_TOKEN',api:'openai-completions',baseURL:api,
   compat:{thinkingFormat:'deepseek',maxTokensField:'max_tokens',supportsStore:false,supportsDeveloperRole:false},
   models:[{id:model,reasoningEfforts:{off:null,high:'high'}}]}}}},
  {id:'agent-default-model',config:{provider:'gateway',model}},
  ...['tool-fs-search','tool-web','tool-bash','tool-pwsh','tool-jobs','tool-skill','tool-subagent',
   'tool-subagent-fork','tool-subagent-control','tool-agent-team','tool-workflow','tool-goal','tool-todo','session-title-llm'].map(id=>({id,disabled:true}))]
 const plans={
  claude:[root+'@anthropic-ai/claude-code-linux-'+process.arch+'/claude',['--bare','-p','--model',model,'--tools','Read','--allowedTools','Read','--no-session-persistence','--output-format','json'],
     {ANTHROPIC_API_KEY:quiet.LOCAL_TOKEN,ANTHROPIC_BASE_URL:endpoint,CLAUDE_CONFIG_DIR:home+'/settings',CLAUDE_CODE_MAX_RETRIES:'0'}],
  codex:[root+'.bin/codex',['exec','--ignore-user-config','--ignore-rules','--ephemeral','--skip-git-repo-check','--sandbox','read-only',
    '--disable','shell_tool','--disable','unified_exec','--disable','apps','-c','web_search="disabled"',
    '-c','mcp_servers.handoff.command="node"','-c','mcp_servers.handoff.args=["/client.mjs","--mcp"]','-c','mcp_servers.handoff.required=true',
    '-c','model_provider="local"','-c','model_providers.local.name="Local"','-c','model_providers.local.base_url="'+api+'"',
    '-c','model_providers.local.env_key="LOCAL_TOKEN"','-c','model_providers.local.wire_api="responses"',
    '-c','model_providers.local.request_max_retries=0','-c','model_providers.local.stream_max_retries=0',
    '-m',model,'--json','-o',home+'/receipt','-'],{CODEX_HOME:home}],
  dsh:[root+'.bin/dsh',['--profile','headless','--patch',home+'/patch.yml','--permission-mode','read-only','--approval-policy','never','--json','-'],{DSH_HOME:home+'/settings'}]}
 if(client==='dsh')writeFileSync(home+'/patch.yml',JSON.stringify(cfg))
 const [cmd,args,env]=plans[client]
 const child=spawn(cmd,args,{cwd:'/input',env:{...quiet,...env}})
 activeChild=child
 child.stdout.setEncoding('utf8')
 child.stderr.setEncoding('utf8')
 let output='',err=''
 child.stdout.on('data',b=>output+=b)
 child.stderr.on('data',b=>err+=b)
 child.stdin.on('error',()=>{})
 child.stdin.end(prompt+'\n')
 const [code,signal]=await once(child,'close')
 const events=output.trim().split('\n').flatMap(s=>{try{return [JSON.parse(s)]}catch{return []}})
 const last=events.at(-1)
 const session=events.map(e=>e.sessionId||e.session_id||e.session?.id||e.session).find(s=>typeof s==='string')
 const answer=client==='codex'?code===0&&existsSync(home+'/receipt')&&readFileSync(home+'/receipt','utf8').trim():
       client==='claude'?last?.type==='result'&&!last.is_error&&last.result:
       last?.type==='final'&&last.reason?.kind==='completed'&&last.text
 completed=true
 send({type:'done',code,signal,answer:answer||null,last:last?.type,events:events.length,usage:last?.usage,session,
      schema:session?undefined:events.slice(0,4).map(e=>[e.type,Object.keys(e)]),
      error:answer?undefined:(err.slice(-500)||JSON.stringify(last)?.slice(-500))})
 server.closeAllConnections()
 server.close()
 lines.close()
 process.stdin.destroy()
}
for await(const s of lines){
 const msg=JSON.parse(s)
 if(msg.type==='launch'&&!started){started=true;launch(msg).catch(e=>{send({type:'error',error:e.name});process.exit(1)});continue}
 const res=upstream.get(msg.id)
 if(!res)continue
 if(msg.type==='headers')res.writeHead(msg.status,{'content-type':msg.mime,'cache-control':'no-store'})
 if(msg.type==='chunk')res.write(Buffer.from(msg.b64,'base64'))
 if(msg.type==='end'){res.end();upstream.delete(msg.id)}
}
if(!completed){
 activeChild?.kill()
 server.closeAllConnections()
 server.close()
 process.exit(2)
}

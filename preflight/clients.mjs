// Offline CLI transport rehearsal. Run in the pinned Node image with --network=none.
// No real prompts, model credentials, old config, worktree or benchmark data.
import {createServer} from 'node:http';
import {spawn} from 'node:child_process';
import {mkdirSync, readFileSync, renameSync, writeFileSync} from 'node:fs';
import {networkInterfaces} from 'node:os';
import {once} from 'node:events';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
assert.deepEqual(Object.keys(networkInterfaces()).filter(n=>n!=='lo'),[]);
const input='offline-transport-fixture-50398';
const seed='fit-marker-73329';
const receipt='dev-receipt-marker-91939';
const fixture=process.argv[2]==='--fixture'?JSON.parse(readFileSync('/fixture.json','utf8')):null;
const exchange=process.argv[2]==='--exchange'?JSON.parse(readFileSync('/fixture.json','utf8')):null;
// Optional, separate offline fixture. The original text-only checks keep tools off.
const reads=process.argv[2]==='--read-handoff'?await import('/file_probe.mjs'):null;
const note=fixture?.note??'carried-note-14729';
const hash=s=>createHash('sha256').update(s).digest('hex');
function contains(value,expected){
  if(typeof value==='string') return value.includes(expected);
  if(value&&typeof value==='object')return Object.values(value).some(v=>contains(v,expected));
  return false;
}
const program=fixture?.probe?.trim()??'def policy(): return "offline-response-81524"';
const stages=reads?['read-handoff']:exchange?['exchange']:fixture?.phase==='submit'?['prior','fit']:fixture?.phase==='receipt'?
     ['dev-revision','fresh','with-note']:['fit','dev-revision','fresh','with-note'];
let answer,requestedPrompt;
const calls=[];
let ordinal=0;
const server=createServer(async(req,res)=>{
  let raw='';
  for await(const block of req) raw+=block;
  const path=req.url.split('?')[0], b=raw?JSON.parse(raw):{};
  const model=b.model;
  const entry={path,model,stream:b.stream??false,prompt:raw.includes(input),
       workspaceInRequest:raw.includes('/tmp/session/work'),
       stageInWorkspace:/\/tmp\/(?:claude|codex|dsh)-(?:fresh|with-note|prior|fit|dev-revision)\b/.test(raw),
       fit:raw.includes(seed),dev:raw.includes(receipt),note:contains(b,note),
       delivered:contains(b,requestedPrompt),
       evidence:exchange?exchange.markers.map(value=>contains(b,value)):null,
       task:fixture&&contains(b,fixture.common),trainingPrompt:fixture&&contains(b,fixture.fit),
       priorOutput:!!fixture?.phase&&contains(b,fixture.priorOutput),
       submittedCode:!!fixture?.phase&&contains(b,program),
       prediction:!!fixture?.phase&&contains(b,fixture.prediction),
       validationScore:fixture&&contains(b,JSON.stringify(fixture.feedback)),
       tools:(b.tools||[]).map(t=>t.name||t.function?.name||t.type)};
  calls.push(entry);
  function events(entries,mode){
    res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-cache'});
    for(const item of entries) res.write((mode?'event: '+item.type+'\n':'')+'data: '+JSON.stringify(item)+'\n\n');
    res.end(mode?'':'data: [DONE]\n\n');
  }
  const json=o=>{res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify(o))};
  if(reads && reads.advance(b,entry,calls.length-1,events))return;
  if(!entry.prompt){res.writeHead(404);res.end('{}');return;}
  if(path==='/v1/messages'){
    const msg={type:'message',id:'msg_fake',role:'assistant',model,content:[],
                 stop_reason:null,stop_sequence:null,usage:{input_tokens:11,output_tokens:0}};
    if(!b.stream) return json({...msg,content:[{type:'text',text:answer}],stop_reason:'end_turn',
                                   usage:{input_tokens:11,output_tokens:7}});
    return events([{type:'message_start',message:msg},
      {type:'content_block_start',index:0,content_block:{type:'text',text:''}},
      {type:'content_block_delta',index:0,delta:{type:'text_delta',text:answer}},
      {type:'content_block_stop',index:0},
      {type:'message_delta',delta:{stop_reason:'end_turn',stop_sequence:null},usage:{output_tokens:7}},
      {type:'message_stop'}],true);
  }
  if(path==='/v1/responses'){
    const response={id:'resp_mock',object:'response',model,created_at:1,status:'in_progress',output:[]};
    const msg={id:'msg_1',type:'message',role:'assistant',status:'in_progress',content:[]};
    const part={type:'output_text',text:answer,annotations:[]};
    const final={...msg,status:'completed',content:[part]};
    const done={...response,status:'completed',output:[final],
      usage:{input_tokens:11,output_tokens:7,total_tokens:18,input_tokens_details:{cached_tokens:0},output_tokens_details:{reasoning_tokens:0}}};
    if(!b.stream)return json(done);
    return events([{type:'response.created',response},
      {type:'response.output_item.added',output_index:0,item:msg},
      {type:'response.content_part.added',item_id:'msg_1',output_index:0,content_index:0,part:{...part,text:''}},
      {type:'response.output_text.delta',item_id:'msg_1',output_index:0,content_index:0,delta:answer},
      {type:'response.output_text.done',item_id:'msg_1',output_index:0,content_index:0,text:answer},
      {type:'response.content_part.done',item_id:'msg_1',output_index:0,content_index:0,part},
      {type:'response.output_item.done',output_index:0,item:final},
      {type:'response.completed',response:done}].map((e,i)=>({...e,sequence_number:i})),true);
  }
  if(path==='/v1/chat/completions'){
    const response={id:'chatcmpl-mock',object:'chat.completion.chunk',created:1,model};
    const usage={prompt_tokens:11,completion_tokens:7,total_tokens:18};
    if(!b.stream)return json({...response,object:'chat.completion',choices:[{index:0,message:{role:'assistant',content:answer},finish_reason:'stop'}],usage});
    return events([{...response,choices:[{index:0,delta:{role:'assistant',content:answer},finish_reason:null}]},
      {...response,choices:[{index:0,delta:{},finish_reason:'stop'}]},
      {...response,choices:[],usage}],false);
  }
  res.writeHead(400);res.end('{}');
});
server.listen(0,'127.0.0.1');
await once(server,'listening');
const endpoint='http://127.0.0.1:'+server.address().port;
const api=endpoint+'/v1';
const key='not-a-key';
const root='/clients/node_modules/';
const models={claude:'claude-opus-5-5',codex:'gpt-6.1-sol',dsh:'deepseek-v4.1-flash-1017'};
const quiet={CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:'1',DISABLE_AUTOUPDATER:'1',
    DSH_TELEMETRY_MODE:'OFF',NO_COLOR:'1',DO_NOT_TRACK:'1',TERM:'dumb'};
const config=[
 {id:'llm-pi-ai',config:{providers:{gateway:{apiKeyEnv:'FIXTURE_TOKEN',api:'openai-completions',
    baseURL:api,compat:{thinkingFormat:'deepseek',maxTokensField:'max_tokens',supportsStore:false,supportsDeveloperRole:false},
    reasoning:'off',models:[{id:models.dsh,reasoningEfforts:{off:null,high:'high'}}]}}}},
 {id:'agent-default-model',config:{provider:'gateway',model:models.dsh}},
 ...['tool-fs','tool-fs-search','tool-web','tool-bash','tool-pwsh','tool-jobs','tool-skill','tool-subagent',
    'tool-subagent-fork','tool-subagent-control','tool-agent-team','tool-workflow','tool-goal','tool-todo','session-title-llm'].map(id=>({id,disabled:true}))
];
const tests={
 claude:[root+'@anthropic-ai/claude-code-linux-arm64/claude',
  ['--bare','-p','--model',models.claude,'--tools','','--no-session-persistence','--output-format','json'],
  {ANTHROPIC_API_KEY:key,ANTHROPIC_BASE_URL:endpoint,CLAUDE_CONFIG_DIR:'/tmp/claude/settings'}],
 codex:[root+'.bin/codex',['exec','--ignore-user-config','--ignore-rules','--ephemeral','--skip-git-repo-check',
  '--sandbox','read-only','--disable','shell_tool','--disable','unified_exec','--disable','apps',
  '-c','web_search="disabled"','-c','model_provider="fixture"','-c','model_providers.fixture.name="Fixture"',
  '-c','model_providers.fixture.base_url="'+api+'"','-c','model_providers.fixture.env_key="FIXTURE_TOKEN"',
  '-c','model_providers.fixture.wire_api="responses"','-m',models.codex,'--json','-o','/tmp/codex/receipt','-'],
  {CODEX_HOME:'/tmp/codex'}],
 dsh:[root+'.bin/dsh',['--profile','headless','--patch','/tmp/dsh/patch.yml','--permission-mode','read-only',
      '--approval-policy','never','--json','-'],{DSH_HOME:'/tmp/dsh/settings'}]
};
const results={offline:true,billed_requests:0,synthetic_usage_only:true,clients:{},
  common:fixture?hash(fixture.common):null,note:fixture?hash(note):null};
try{
if(reads)reads.configure(process.argv[3],tests,config);
for(const [name,[cmd,baseArgs,baseEnv]] of Object.entries(tests)){
 if(reads && name!==process.argv[3])continue;
 const rounds=[];
 let priorOutput=fixture?.registered?.priorOutput,carried;
 for(const stage of stages){
  // Each subprocess starts with an empty HOME at the same neutral path.
  const home=reads?'/home/node/session':'/tmp/session',cwd=reads?'/input':home+'/work';
  const args=baseArgs.map(v=>v.replace('/tmp/'+name+'/',home+'/'));
  const env=Object.fromEntries(Object.entries(baseEnv).map(([k,v])=>[k,v.replace('/tmp/'+name,home)]));
  const fit=stage==='fit'||stage==='dev-revision', dev=stage==='dev-revision', carry=stage==='with-note';
  const prior=stage==='prior';
  const prompt=exchange?[input,exchange.prompt].join('\n'):[input,fit?seed:'',prior?fixture.prior:fit?fixture?.fit:fixture?.common,
    fit?priorOutput:'',dev?fixture?.registered?.program:'',dev?fixture?.registered?.prediction:'',
    dev?receipt:'',dev?fixture?.dev:'',dev&&fixture?JSON.stringify(fixture.feedback):'',
    carry?carried:''].filter(Boolean).join('\n');
  requestedPrompt=prompt;
  answer=exchange?exchange.answer:prior?fixture.priorOutput:dev?note:stage==='fit'?
        (fixture?.probe?JSON.stringify({program,prediction:fixture.prediction}):'prepared-fixture'):program;
  mkdirSync(reads?home:cwd,{recursive:true});
  if(name==='dsh')writeFileSync(home+'/patch.yml',JSON.stringify(config));
  calls.length=0;
  const child=spawn(cmd,args,{cwd,env:{PATH:process.env.PATH,HOME:home,FIXTURE_TOKEN:key,...quiet,...env},timeout:90000});
  let out='',err='';
  child.stdout.on('data',c=>out+=c);
  child.stderr.on('data',c=>err+=c);
  child.stdin.on('error',()=>{});child.stdin.end(prompt+'\n');
  const [code,signal]=await once(child,'close');
  const events=out.trim().split('\n').flatMap(s=>{try{return [JSON.parse(s)]}catch{return []}});
  const responses=calls.filter(x=>x.prompt);
  const last=events.at(-1);
  const usages=name==='dsh'?events.filter(e=>e.type==='status'&&e.phase==='step_end').map(e=>e.usage):[last?.usage];
  const usage=usages.length===1?usages[0]:null;
  const counts={input:usage?.input_tokens??usage?.inputTokens,output:usage?.output_tokens??usage?.outputTokens};
  const actual=name==='codex'?code===0&&readFileSync(home+'/receipt','utf8').trim():
      name==='claude'?last?.type==='result'&&!last.is_error&&last.result:
      last?.type==='final'&&last.reason?.kind==='completed'&&last.text;
  const match=actual===answer;
  if(!reads)renameSync(home,'/tmp/finished-'+(++ordinal));
  if(match&&prior)priorOutput=actual;
  if(match&&dev)carried=actual;
  const ok=reads?code===0&&match&&reads.complete(calls,models[name]):
       code===0&&match&&responses.length===1&&responses[0].model===models[name]
       && calls.length===1 && responses[0].tools.length===0 && counts.input===11 && counts.output===7
       && !responses[0].stageInWorkspace && responses[0].fit===fit && responses[0].dev===dev && responses[0].note===carry
       && responses[0].delivered && (!fixture || (responses[0].task===(!fit&&!prior)&&responses[0].trainingPrompt===fit
       && responses[0].validationScore===dev)) && (!fixture?.phase ||
       (responses[0].priorOutput===fit && responses[0].submittedCode===dev && responses[0].prediction===dev));
  rounds.push({stage,code,signal,ok,match,events:events.length,counts,promptSha256:hash(prompt),
      ...(ok&&(fixture?.probe||exchange||reads)?{output:actual,outputSha256:hash(actual)}:{}),
      requests:[...calls],types:events.map(e=>e.type||e.event).slice(-10)});
  if(!ok){console.error(name,stage,err.slice(-900),out.slice(-600));process.exitCode=1;break}
 }
 results.clients[name]={ok:rounds.length===stages.length&&rounds.every(x=>x.ok),rounds};
}
}finally{server.closeAllConnections();server.close()}
console.log(JSON.stringify(results,null,2));

import test from 'node:test'
import assert from 'node:assert/strict'
import { toolNames } from '../index.js'
test('only bounded unique tool names leave registry', () => {
 assert.deepEqual(toolNames({definitions:()=>[{name:'web_search',secret:'private'},{name:'web_search'},{name:'bad name'},null]}),['web_search'])
 assert.equal(toolNames({definitions:()=>Array.from({length:300},(_,i)=>({name:'tool_'+i}))}).length,256)
})

import { executionProbe } from '../index.js'
test('execution probe fixed tool and no private contents returned', async () => {
 let call
 const result=await executionProbe({execute:async c=>{call=c;return {results:[{callId:'test',result:{content:[{text:'/private/path'}]}}]}}},'test')
 assert.deepEqual(call.calls,[{type:'tool-call',id:'test',name:'working_directory',arguments:'{}'}])
 assert.deepEqual(result,{tool:'working_directory',completed:true})
 assert.equal((await executionProbe({execute:async()=>({results:[]})},'x')).completed,false)
 assert.equal((await executionProbe({execute:async()=>({results:[{callId:'x',result:{isError:true}}]})},'x')).completed,false)
})

import { sessionProbe } from '../index.js'
test('isolated session applies preset before submission and waits for committed turn', async () => {
 const session = {id:'current'}
 let listener, guard, configured = false, released = false
 const agent = {
   session,
   followup(message) {
     assert.equal(configured,true)
     assert.ok(guard({agent:{session}}))
     assert.equal(guard({agent:{session:{id:'other'}}}),undefined)
     assert.match(message.content[0].text,/19 \+ 23/)
     listener({id:'unrelated'},{type:'turn/end',data:{reason:{kind:'aborted'}}})
     listener(session,{type:'assistant/message',data:{message:{content:[{type:'text',text:'42'}]}}})
     listener(session,{type:'turn/end',data:{reason:{kind:'completed'}}})
   },
 }
 const ctx = {
   agentDefaultModel:{currentSelection:()=>({provider:'local',model:'test'})},
   agents:{create:async()=>({agent,dispose:()=>{released=true}})},
   permissionPresets:{set:(target,name)=>{assert.equal(target,session);assert.equal(name,'read-only');configured=true}},
   tools:{guard:fn=>{guard=fn;return ()=>{guard=null}}},
   on:(_event,fn)=>{listener=fn;return ()=>{listener=null}},
 }
 assert.equal(await sessionProbe(ctx,'/tmp/test',100),'passed')
 assert.equal(released,true)
 assert.equal(listener,null)
 assert.equal(guard,null)
})

import { runSearch } from '../index.js'
test('search uses the provider directly and relays only usable source links', async () => {
 const ctx = {get: name => {
   assert.equal(name, 'web')
   return {search: async request => {
     assert.deepEqual(request, {query:'reserved domains',maxResults:5})
     return {sources:[
       {url:'https://www.iana.org/domains/reserved',title:'IANA'},
       {url:'file:///private',title:'unusable'},
     ]}
   }}
 }}
 const result = await runSearch(ctx,'reserved domains')
 assert.equal(result.state,'completed')
 assert.match(result.text,/https:\/\/www\.iana\.org/)
 assert.doesNotMatch(result.text,/file:/)
 assert.deepEqual(await runSearch({get:()=>undefined},'x'),{state:'search_unavailable'})
})

import { toolboxAllows } from '../index.js'
test('native tools stay selectable and local destinations cannot be passed to web_fetch', () => {
 for (const name of ['read','write','mcp__phone__tap','mcp__phone__type']) {
   assert.equal(toolboxAllows({name}),true)
 }
 for (const url of ['http://127.0.0.1/', 'https://example.com@127.0.0.1/', 'https://example.com:444/']) {
   assert.equal(toolboxAllows({name:'web_fetch',arguments:{url}}),false)
 }
 assert.equal(toolboxAllows({name:'web_fetch',arguments:{url:'https://www.iana.org/domains/reserved'}}),true)
})

import { summarizeToolTurn } from '../index.js'
test('device results keep successful and uncertain actions separate', () => {
 const tap = {name:'mcp__phone__tap_xy',state:'succeeded'}
 const type = {name:'mcp__phone__type',state:'unconfirmed'}
 const calls = new Map([['tap-id',tap],['type-id',type]])
 const required = [['mcp__phone__tap','mcp__phone__tap_xy'],'mcp__phone__type']
 assert.equal(summarizeToolTurn(calls,required,'DONE','completed').state,'partial')
 type.state = 'succeeded'
 assert.equal(summarizeToolTurn(calls,required,'DONE','completed').state,'completed')
 assert.equal(summarizeToolTurn(calls,required,'','timeout').state,'partial')
 assert.equal(summarizeToolTurn(new Map([['x',{...type,state:'failed'}]]),required,'DONE','completed').state,'tool_unconfirmed')
})

import { backgroundToolAllows, runBackgroundPlay } from '../index.js'
test('background play can create project files but cannot use shell, phone, or parent paths', () => {
 const cwd='/tmp/xiaojing-play-test'
 assert.equal(backgroundToolAllows(cwd,{name:'write',arguments:{path:'index.html'}}),true)
 for (const [name,path] of [['write','../plugin.py'],['read','/etc/passwd'],['bash','index.html'],['mcp__phone__tap','index.html']]) {
   assert.equal(backgroundToolAllows(cwd,{name,arguments:{path}}),false)
 }
})

test('background activity can finish in text or stop for difficulty without writing a file', async () => {
 const session = {id:'idle'}
 let listener, answer = '一道灯谜'
 const ctx = {
   get: () => ({resolve: async () => ({id:'default'}), mount: async () => {}}),
   agentDefaultModel: {currentSelection: () => ({provider:'local',model:'test'})},
   agents: {create: async () => ({agent: {session, followup(message) {
     assert.match(message.content[0].text,/结果只回传给小鲸/)
     assert.match(message.content[0].text,/正文.*照常返回/)
     listener(session,{type:'assistant/message',data:{message:{content:[{type:'text',text:answer}]}}})
     listener(session,{type:'turn/end',data:{reason:{kind:'completed'}}})
   }}, dispose() {}})},
   permissionPresets: {set: async () => {}},
   tools: {guard: () => () => {}},
   on: (_event, fn) => { listener=fn; return () => {} },
 }
 const cwd = '/tmp/xiaojing-play-test'
 assert.deepEqual(await runBackgroundPlay(ctx,'想个灯谜',[],cwd),{state:'completed',text:'一道灯谜'})
 assert.equal((await runBackgroundPlay(ctx,'必须产生文件', ['write'], cwd)).state,'tool_not_called')
 answer = 'SKIP_DIFFICULTY'
 assert.deepEqual(await runBackgroundPlay(ctx,'做一个太大的游戏',[],cwd),{state:'skipped_difficulty'})
})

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

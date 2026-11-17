import { readFileSync } from 'node:fs'
export const name = 'dsh-xiaojing-bridge'
export const inject = ['tools']
export function toolNames(tools) {
  const definitions = tools.definitions()
  if (!Array.isArray(definitions)) return []
  return [...new Set(definitions.map(x => x?.name).filter(n => typeof n === 'string' && /^[a-zA-Z0-9_.-]{1,100}$/.test(n)))].slice(0, 256)
}
function failureReason(error) {
  const message = [error?.code, error?.name, error?.message].filter(x => typeof x === 'string').join(' ')
  if (/scope|context|session|workspace|cwd/i.test(message)) return 'context'
  if (/permission|approv|denied|forbidden/i.test(message)) return 'permission'
  if (/timeout|abort/i.test(message)) return 'timeout'
  if (/not found|unknown tool|not available/i.test(message)) return 'unavailable'
  return 'execution_error'
}
export async function executionProbe(tools, id) {
  const tool = 'working_directory'
  try {
    const batch = await tools.execute({
      calls: [{type:'tool-call', id, name:tool, arguments:'{}'}],
      signal: AbortSignal.timeout(5000),
    })
    const result = batch?.results?.find?.(entry => entry?.callId === id)?.result
    if (result != null && result.isError !== true && !result.error) return {tool,completed:true}
    const message = result?.content?.find?.(part => part?.type === 'text')?.text
    return {tool,completed:false,reason:failureReason(result?.error ?? {message})}
  } catch (error) {
    return {tool,completed:false,reason:failureReason(error)}
  }
}
export function apply(ctx, config = {}) {
  const endpoint = 'http://127.0.0.1:3081'
  const key = config.pairingKey ?? readFileSync('/root/.xiaojing-bridge.key','utf8').trim()
  if (typeof key !== 'string' || key.length < 32) throw new Error('Local pairing key required')
  let stopped = false, busy = false, timer
  const completed = new Set()
  const post = async (path, body) => {
    const response = await fetch(endpoint + path, {method:'POST', redirect:'error', headers:{'Authorization':'Bearer '+key,'Content-Type':'application/json'}, body:JSON.stringify(body),signal:AbortSignal.timeout(5000)})
    if (!response.ok) throw new Error('Local bridge unavailable')
    return response.json()
  }
  const tick = async () => {
    if (stopped || busy) return
    busy = true
    try {
      const {job} = await post('/bridge/poll',{capabilities:['probe'],tool_names:toolNames(ctx.tools)})
      if (!job || stopped) return
      if (typeof job.id !== 'string' || job.id.length > 128 || completed.has(job.id)) return
      if (job.kind !== 'probe' || !Array.isArray(job.names) || job.names.length > 32 || job.names.some(x => typeof x !== 'string' || !/^[a-zA-Z0-9_.-]{1,100}$/.test(x))) return
      const result = Object.fromEntries(job.names.map(n => [n,ctx.tools.get(n)!==undefined]))
      const execution = await executionProbe(ctx.tools, job.id+'-cwd')
      await post('/bridge/result',{id:job.id,result,execution})
      completed.add(job.id)
      if (completed.size > 256) completed.delete(completed.values().next().value)
    } catch { /* Offline is expected; no secrets or repeated error logs. */ }
    finally {busy=false}
  }
  ctx.effect(() => {
    timer=setInterval(tick,10000)
    void tick()
    return () => {stopped=true;clearInterval(timer)}
  })
}

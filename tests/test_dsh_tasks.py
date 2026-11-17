import pytest
from astrbot_plugin_fish_capabilities.services.dsh_tasks import DshTasks,DshRpcError

@pytest.mark.asyncio
async def test_acceptance_not_completion():
    calls=[]
    async def transport(path,body):
        calls.append((path,body))
        return 200,{'type':'server-response','rpcId':body['rpcId'],'result':{'ok':True}}
    client=DshTasks(transport)
    result=await client.prompt('isolated','hello','stable')
    assert result['completed'] is False
    assert calls[0][1]['payload']['args']['request']['requestId']=='stable'
    await client.cancel('isolated')
    assert calls[-1][0]=='/api/session/cancel'

@pytest.mark.asyncio
@pytest.mark.parametrize('status,reply',[(401,{}),(200,{}),(200,{'type':'server-response','rpcId':'stale'})])
async def test_refusal_no_retry(status,reply):
    calls=[]
    async def transport(*args):
        calls.append(args);return status,reply
    with pytest.raises(DshRpcError):await DshTasks(transport).create()
    assert len(calls)==1

def test_result_requires_matching_request_and_durable_completion():
    from astrbot_plugin_fish_capabilities.services.dsh_tasks import task_result

    def event(kind, **data):
        return {'event': {'type': kind, 'data': data}}

    rows = [
        event('turn/start', turn=1),
        event('user/message', message={'source': {'kind': 'user', 'rpcId': 'requested'}}),
        event('assistant/message', turn=1, message={'content': [
            {'type': 'reasoning', 'text': 'private reasoning'},
            {'type': 'text', 'text': 'Final answer'},
        ]}),
    ]
    assert task_result(rows, 'requested') == {'state': 'pending'}
    completed = rows + [event('turn/end', turn=1, reason={'kind': 'completed'})]
    assert task_result(completed, 'another') == {'state': 'pending'}
    assert task_result(completed, 'requested') == {'state': 'completed', 'text': 'Final answer'}
    failed = rows + [event('turn/end', turn=1, reason={'kind': 'aborted'})]
    assert task_result(failed, 'requested') == {'state': 'failed'}

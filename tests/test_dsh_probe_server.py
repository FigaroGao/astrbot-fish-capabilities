from tools.dsh_probe_server import ProbeState

def test_auth_and_unknown_routes():
    s=ProbeState('x'*32,['web_search'])
    assert s.handle('/bridge/poll','wrong',{})[0]==401
    assert s.last_seen==0
    assert s.handle('/execute','Bearer '+'x'*32,{})[0]==404

def test_probe_receipt_and_duplicate():
    s=ProbeState('x'*32,['web_search']);auth='Bearer '+'x'*32
    job=s.handle('/bridge/poll',auth,{})[1]['job']
    assert s.handle('/bridge/result',auth,{'id':'wrong','result':{'web_search':True}})[0]==400
    assert s.handle('/bridge/result',auth,{'id':job['id'],'result':{'web_search':'yes'}})[0]==400
    receipt={'id':job['id'],'result':{'web_search':True}}
    assert s.handle('/bridge/result',auth,receipt)[0]==200
    assert s.handle('/bridge/result',auth,receipt)[0]==200
    assert s.handle('/bridge/poll',auth,{})[1]['job'] is None

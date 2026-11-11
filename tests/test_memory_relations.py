import pytest
from test_cold_memory import archive,S
from astrbot_plugin_fish_capabilities.services.memory_relations import link,expand


def source(c,text,key,scope=S):
    c.capture(scope,'p','user',text,key)
    with c.db() as db:return db.execute('SELECT id FROM chunks WHERE source=?',(key,)).fetchone()[0]


def test_scoped_relation_rank_and_no_reinforcement(tmp_path):
    c,clock=archive(tmp_path)
    a=source(c,'面试结束后一起吃火锅，我答应了','a')
    b=source(c,'面试准备材料','b')
    link(c,S,'p',a,['面试','火锅'],'commitment')
    link(c,S,'p',b,['面试'])
    out=expand(c,S,'p','面试',[])
    assert out[0]['id']==a and out[0]['current_validity']=='unverified'
    assert out==expand(c,S,'p','面试',[])
    assert not expand(c,S,'other','面试',[])
    assert not expand(c,'other:FriendMessage:2','p','面试',[])
    with pytest.raises(ValueError):link(c,S,'other',a,['面试'])
    with pytest.raises(ValueError):link(c,S,'p',a,['香菜'])


def test_one_hop_no_automatic_fact_creation_or_deletion(tmp_path):
    c,clock=archive(tmp_path)
    a=source(c,'面试之后吃火锅','a');b=source(c,'火锅不放香菜','b')
    link(c,S,'p',a,['面试','火锅']);link(c,S,'p',b,['火锅','香菜'])
    assert [x['id'] for x in expand(c,S,'p','面试',[])]==[a]
    clock[0]+=86400*365
    assert expand(c,S,'p','面试',[])
    with c.db() as db:assert db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]==2


def test_corrupt_original_is_not_recalled(tmp_path):
    c,_=archive(tmp_path);a=source(c,'面试原文','a');link(c,S,'p',a,['面试'])
    with c.db() as db:r=db.execute('SELECT * FROM chunks').fetchone()
    p=c.root/r['file'];p.chmod(0o600);p.write_text('{}')
    assert not expand(c,S,'p','面试',[])

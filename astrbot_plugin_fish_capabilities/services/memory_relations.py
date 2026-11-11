"""Evidence-bound relation index over existing immutable private archives."""
from .policy import CapabilityError
import math


def setup(db):
    db.execute('CREATE TABLE IF NOT EXISTS memory_links(scope TEXT,persona TEXT,source_id TEXT,entity TEXT,importance REAL,PRIMARY KEY(scope,persona,source_id,entity))')


def link(cold,scope,persona,source_id,entities,importance='ordinary'):
    if importance not in ('ordinary','preference','commitment'):
        raise ValueError('unknown importance category')
    if not isinstance(entities,list) or not 1<=len(entities)<=6:
        raise ValueError('need 1 to 6 literal entities')
    with cold.db() as db:
        setup(db)
        row=db.execute('SELECT * FROM chunks WHERE id=? AND scope=? AND persona=?',(source_id,scope,persona)).fetchone()
        if not row:raise ValueError('source not in this scope')
        original=cold.excerpt(row)
        labels=[]
        for entity in entities:
            if not isinstance(entity,str) or not 2<=len(entity.strip())<=40 or entity.strip() not in original['text']:
                raise ValueError('entity must occur literally in verified source')
            labels.append(entity.strip())
        # Importance is a retrieval hint, never confidence, validity or proof.
        score={'ordinary':.4,'preference':.6,'commitment':.85}[importance]
        for entity in labels:
            db.execute('INSERT INTO memory_links VALUES(?,?,?,?,?) ON CONFLICT(scope,persona,source_id,entity) DO UPDATE SET importance=excluded.importance',(scope,persona,source_id,entity,score))
    return {'indexed':True,'source_id':source_id,'entities':labels,'importance':score,'facts_created':False}


def expand(cold,scope,persona,query,excerpts,limit=2):
    """One hop only; no recall reinforcement, no destructive decay."""
    with cold.db() as db:
        setup(db)
        seeds=db.execute('SELECT entity,source_id FROM memory_links WHERE scope=? AND persona=? ORDER BY source_id,entity LIMIT 2000',(scope,persona)).fetchall()
        ids={x['id'] for x in excerpts}
        labels={r['entity'] for r in seeds if r['entity'] in query or r['source_id'] in ids}
        if not labels:return []
        labels=sorted(labels)[:6]
        marks=','.join('?' for _ in labels)
        rows=db.execute(f'SELECT c.*,MAX(l.importance) AS importance,COUNT(DISTINCT l.entity) AS overlap FROM chunks c JOIN memory_links l ON c.id=l.source_id AND c.scope=l.scope AND c.persona=l.persona WHERE c.scope=? AND c.persona=? AND l.entity IN ({marks}) GROUP BY c.id ORDER BY overlap DESC,importance DESC,c.stamp DESC LIMIT 30',(scope,persona,*labels)).fetchall()
    ranked=[]
    for row in rows:
        if row['id'] in ids:continue
        age=max(0,cold.clock()-row['stamp'])/86400
        score=.65*min(1,row['overlap']/len(labels))+.20*math.exp(-age/30)+.15*row['importance']
        try:item=cold.excerpt(row)
        except (ValueError,OSError,RuntimeError,CapabilityError):continue
        item.update(relation_basis='shared_literal_entity',importance=row['importance'],retrieval_score=round(score,4),current_validity='unverified')
        ranked.append(item)
    return sorted(ranked,key=lambda x:(-x['retrieval_score'],x['id']))[:limit]


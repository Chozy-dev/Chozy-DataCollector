"""Supply home snapshot writes and completed-batch reads."""
from product_data_collector.domain.scoring import VERSION

# Match the existing read_supply_home SQL contract. Keep every score for re-ranking.
HOME_LIMIT = 1000


def publish(conn, run):
    """Single SQL transaction: rank snapshot + completion; no mutable master joins on reads."""
    # Serialize direct callers as well as the normal run_scoring session lock.
    state=conn.execute('SELECT * FROM scoring_runs WHERE run_id=%s FOR UPDATE',(run['run_id'],)).fetchone()
    existing = conn.execute('SELECT completed_at FROM supply_home_batches WHERE batch_id=%s', (run['run_id'],)).fetchone()
    if existing and existing['completed_at']:
        return
    if state is None or (state['mode']=='initial' and not state['scanned']):
        raise RuntimeError('Initial scan is incomplete')
    if existing and conn.execute('SELECT 1 FROM supply_home_items WHERE batch_id=%s LIMIT 1', (run['run_id'],)).fetchone():
        raise RuntimeError('Incomplete publication contains rows; review batch integrity')
    pending=conn.execute('SELECT 1 FROM scoring_queue WHERE platform=%s AND (%s OR product_id<=%s) LIMIT 1',
                         (run['platform'],state['mode']=='incremental',state['high_id'])).fetchone()
    if pending:
        raise RuntimeError('Scoring inputs changed before publication; resume the run')
    if conn.execute('SELECT 1 FROM product_discovery_targets WHERE platform=%s AND requested_version>completed_version LIMIT 1',
                    (run['platform'],)).fetchone():
        raise RuntimeError('Detail refresh incomplete')
    conn.execute('INSERT INTO supply_home_batches(batch_id,platform,as_of,formula_version) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                 (run['run_id'], run['platform'], run['as_of'], VERSION))
    conn.execute("""INSERT INTO supply_home_items(batch_id,rank,product_id,payload)
      SELECT %s,row_number() OVER(ORDER BY home DESC,product_id),product_id,payload
      FROM (
        SELECT home,product_id,payload FROM product_supply_scores
        WHERE platform=%s AND home IS NOT NULL AND (payload->>'eligible')::boolean
          AND as_of<=%s AND formula_version IN ('supply_v1',%s)
        ORDER BY home DESC,product_id LIMIT %s
      ) AS top_items""",
                 (run['run_id'], run['platform'], run['as_of'], VERSION, HOME_LIMIT))
    conn.execute('UPDATE supply_home_batches SET completed_at=clock_timestamp(),item_count=(SELECT count(*) FROM supply_home_items WHERE batch_id=%s) WHERE batch_id=%s', (run['run_id'], run['run_id']))


def read_published(conn, source, size=10):
    platform = {'DOMEME':'domeggook','OWNERCLAN':'ownerclan'}.get(source)
    if platform is None or not 1<=size<=HOME_LIMIT:
        raise ValueError('Invalid source or size')
    row = conn.execute("""SELECT b.as_of,b.completed_at,b.batch_id,b.formula_version,
        COALESCE((SELECT jsonb_agg(i.payload || jsonb_build_object('rank',i.rank) ORDER BY i.rank)
        FROM supply_home_items i WHERE i.batch_id=b.batch_id AND i.rank<=%s),'[]'::jsonb) AS items
        FROM supply_home_published b WHERE platform=%s""", (size,platform)).fetchone()
    return None if row is None else {'updatedAt':row['completed_at'],'asOf':row['as_of'],
        'batchId':row['batch_id'],'formulaVersion':row['formula_version'],'items':row['items']}

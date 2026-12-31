"""Run on the host. No public moderation endpoints, tokens or admin panel."""
import argparse
import json
import time
from .server import DAY, connect, purge

def moderate(path, action, mid=None):
    with connect(path) as db:
        now=int(time.time())
        purge(db,now)
        if action=='purge':
            return []
        if action=='reports':
            return [dict(r) for r in db.execute("""SELECT id,alias,body,count(*) AS flags FROM messages
                JOIN reports ON id=message GROUP BY id ORDER BY flags DESC LIMIT 100""")]
        if action not in ('delete','ban','dismiss') or not mid:
            raise ValueError('Select a message ID')
        if action=='dismiss':
            db.execute("DELETE FROM reports WHERE message=?",(mid,))
        else:
            if action=='ban':
                db.execute("INSERT OR REPLACE INTO banned SELECT actor,? FROM messages WHERE id=?",(now+7*DAY,mid))
            db.execute('DELETE FROM messages WHERE id=?',(mid,))
        return []

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('db')
    parser.add_argument('action',choices=['purge','reports','delete','ban','dismiss'])
    parser.add_argument('message',nargs='?',type=int)
    args=parser.parse_args()
    print(json.dumps(moderate(args.db,args.action,args.message)))


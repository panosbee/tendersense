"""Wipe ΟΛΩΝ των δεδομένων ενός χρήστη (όχι ο λογαριασμός, όχι η license).
Usage: .venv/bin/python scripts/wipe_user_data.py <email>
"""
import asyncio, sys
sys.path.insert(0, '.')
from backend.db.mongo import get_db, close_client

COLLECTIONS = [
    "catalogs", "matches", "ingestion_sessions", "catalog_profiles",
    "agent_events", "agent_reports", "chat_sessions", "drafts",
    "rematch_progress", "bid_outcomes", "product_knowledge_documents",
    "document_chunks", "predictions", "agent_actions", "crawler_runs",
    "purchase_requests",
]

async def main(email: str):
    db = get_db()
    u = await db.users.find_one({'email': email}, {'_id': 1})
    if not u:
        print(f'Δεν βρέθηκε χρήστης {email}')
        return
    uid = u['_id']
    for name in COLLECTIONS:
        try:
            r = await db[name].delete_many({'user_id': uid})
            print(f'{name}: {r.deleted_count}')
        except Exception as e:
            print(f'{name}: ERROR {e}')
    # matches κρατούν και product_id — αρκεί το user_id
    # ingestion_sessions του χρήστη
    print('Ο κατάλογος, τα matches, τα sessions, τα reports του χρήστη διαγράφηκαν.')
    await close_client()

if __name__ == '__main__':
    email = sys.argv[1] if len(sys.argv) > 1 else 'skouras@infosphereco.com'
    asyncio.run(main(email))

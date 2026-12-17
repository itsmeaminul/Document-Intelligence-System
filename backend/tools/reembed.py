"""Re-compute stored page embeddings after the embedding model changes (e.g. fp32 -> int8).

Run inside the worker container:  docker compose exec worker python -m tools.reembed
"""
from sqlalchemy import text

from app import embeddings
from app.db import session

BATCH = 64


def main():
    with session() as s:
        total = s.execute(text("SELECT count(*) FROM document_text")).scalar_one()
    done, last_id = 0, 0
    while True:
        with session() as s:
            rows = s.execute(text("SELECT id, text FROM document_text WHERE id > :i ORDER BY id LIMIT :n"),
                             {"i": last_id, "n": BATCH}).all()
            if not rows:
                break
            vecs = embeddings.embed([r.text for r in rows])
            if vecs is None:
                raise SystemExit("embedding failed; nothing written for this batch")
            for r, v in zip(rows, vecs):
                s.execute(text("UPDATE document_text SET embedding = CAST(:e AS vector) WHERE id = :i"),
                          {"e": embeddings.to_pg(v), "i": r.id})
            last_id = rows[-1].id
            done += len(rows)
        print(f"{done}/{total}", flush=True)


if __name__ == "__main__":
    main()

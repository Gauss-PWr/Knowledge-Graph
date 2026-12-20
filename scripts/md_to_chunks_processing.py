import os
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database.fetcher import fetch
from chunker.chunker import MathChunker
from database.models import Chunks
from database.connection import SessionLocal


COLUMNS = {col.name for col in Chunks.__table__.columns}

def to_row(c: dict) -> Chunks:
    """Jeden chunk (słownik z chunkera) -> obiekt Chunks gotowy do zapisu."""
    row = {k: v for k, v in c.items() if k in COLUMNS}  # tylko kolumny tabeli
    row["refs"] = [int(r.split("-")[1]) for r in c["refs"]]
    row["unit_id"] = int(c["unit_id"].split("-u")[1])
    return Chunks(**row)



def save_book(session, book_id: int, rows: list[Chunks]) -> None:
    session.query(Chunks).filter(Chunks.book_id == book_id).delete()  # stare chunki out
    session.add_all(rows)  # nowe chunki in
    session.commit()


if __name__ == '__main__':
    ch = MathChunker()
    ok, failed = 0, []

    with SessionLocal() as session:
        for book_id, title, md in fetch():
            try:
                chunked = ch.chunk(md, book=title, book_id=book_id)
                rows = [to_row(c) for c in chunked]
                save_book(session, book_id, rows)
                print(ch.report(chunked))
                ok += 1
            except Exception as e:
                session.rollback()
                failed.append(title)
                print(f"[{book_id}] {title}: BŁĄD -> {type(e).__name__}: {e}")

    print(f"\nGotowe: {ok} książek zapisanych, {len(failed)} błędów")
    for title in failed:
        print("  -", title)

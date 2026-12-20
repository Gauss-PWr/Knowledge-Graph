import os
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database.connection import SessionLocal
from database.models import Books


"""
wczytywanie plikow w formacie .md z tabeli books
"""

def fetch():
    """Yields (title, pdf_bytes) for every book in the 'books' table."""

    with SessionLocal() as session:
        print("Started downloading...")
        for book in session.query(Books):
            yield book.book_id, book.title, book.md
        print(f'Downloaded {book.title}')






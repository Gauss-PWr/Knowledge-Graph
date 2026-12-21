# tutaj przygotowujemy juz pliki md 
from pathlib import Path
import sys
from sqlalchemy import text, select, func

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database.connection import get_db_connection 
from database.models import Books
engine = get_db_connection()

class PdfFetcher:
    def __init__(self, path:Path, get_mds=True):
        self.path = Path(path)
        self.get_mds = get_mds

    def get_book_from_db(self):
        with engine.begin() as conn:
            already_used = []
            query = (
                select(Books.book_id, Books.title, Books.md, Books.marker_json).where(Books.md.is_not(None),
                                                        Books.title.not_in(already_used), Books.marker_json.is_not(None))
            )
            book_md = conn.execute(query).first()
        if book_md is None:
            print("No more md books left in db")
            return None
        else:
            return book_md

    def get_pdf_md_local(self):    
        """
        write which books you want to get in format: book_id, book_id, ..., book_id (for example: 1, 2, 3)
        """
        with engine.begin() as conn:
            query = select(Books.book_id, Books.title)
            if self.get_mds:
                query = query.where(Books.md.is_not(None), Books.marker_json.is_not(None))
            books = conn.execute(query).all()
            for row in books:
                print(f"{row}\n")
            book_list = input("Choose your books: ").strip()
            ids_to_get = [int(id.strip()) for id in book_list.split(",") if id.strip().isdigit()]
            print(ids_to_get)

            for book_id in ids_to_get:
                query_get_book = select(Books.title, Books.pdf, Books.md).where(Books.book_id == book_id)
                book = conn.execute(query_get_book).first()
                if book is None:
                    print(f"Couldnt find book with {book_id}")
                    continue

                path_pdf = self.path / f"{book.title}.pdf"
                path_pdf.write_bytes(book.pdf)
                print(f"Saved {path_pdf}")

                if self.get_mds and book.md is not None:
                    path_md = self.path / f"{book.title}.md"
                    path_md.write_text(book.md, encoding='utf-8')
                    print(f"Saved {path_md}")



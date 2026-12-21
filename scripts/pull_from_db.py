# tutaj przygotowujemy juz pliki md 
from pathlib import Path
import argparse
import sys
import os
sys.path.append(str(Path(__file__).resolve().parent.parent))
from database.pdf_fetcher import PdfFetcher

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path", help="Path to folder")
    parser.add_argument("--no-md", dest="get_mds", action="store_false", help="Get only PDFs")
    args = parser.parse_args()

    fetcher = PdfFetcher(args.path, args.get_mds)
    fetcher.get_pdf_md_local()

#jak odpalic: bierz z md: python (plik) "sciezka folderu", bierze bez md: python (plik) "sciezka" --no-md

if __name__ == "__main__":
    main()
    # sprawdzenie stanow ksiazek w bazie
    # with engine.begin() as conn:
    #     check_counts = select(
    #         func.count().label("all_books"),
    #         func.count().filter(Books.md.is_not(None), Books.marker_json.is_not(None)).label("done"),
    #         func.count().filter(Books.md.is_(None), Books.marker_json.is_(None)).label("missing_both"),
    #         func.count().filter(Books.md.is_not(None), Books.marker_json.is_(None)).label("only_md"),
    #         func.count().filter(Books.md.is_(None), Books.marker_json.is_not(None)).label("only_json"),
    #     ).select_from(Books)
    #     print(conn.execute(check_counts).mappings().one())
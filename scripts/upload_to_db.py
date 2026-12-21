import os
import sys
import argparse
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database.pdf_uploader import PdfUploader

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path", help="Path to folder")
    args = parser.parse_args()

    uploader = PdfUploader(args.path)
    uploader.add_to_db()

if __name__ == "__main__":
    main()
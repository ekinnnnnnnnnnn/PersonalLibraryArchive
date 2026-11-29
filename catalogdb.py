import csv
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_DB = os.path.join(BASE_DIR, "Catalog.db")
CSV_PATH = os.path.join(os.path.dirname(BASE_DIR), "books.csv")


def build_catalog():
    conn = sqlite3.connect(CATALOG_DB)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            isbn13 TEXT,
            title TEXT NOT NULL,
            authors TEXT,
            categories TEXT,
            thumbnail TEXT,
            description TEXT,
            published_year INTEGER,
            average_rating REAL,
            num_pages INTEGER
        )
        """
    )
    conn.execute("DELETE FROM catalog")

    with open(CSV_PATH, encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        rows = []
        for r in reader:
            title = (r.get("title") or "").strip()
            if not title:
                continue
            try:
                year = int(float(r["published_year"])) if r.get("published_year") else None
            except ValueError:
                year = None
            try:
                rating = float(r["average_rating"]) if r.get("average_rating") else None
            except ValueError:
                rating = None
            try:
                pages = int(float(r["num_pages"])) if r.get("num_pages") else None
            except ValueError:
                pages = None
            rows.append((
                r.get("isbn13", ""),
                title,
                r.get("authors", ""),
                r.get("categories", ""),
                r.get("thumbnail", ""),
                r.get("description", ""),
                year,
                rating,
                pages,
            ))

    conn.executemany(
        """
        INSERT INTO catalog (
            isbn13, title, authors, categories, thumbnail,
            description, published_year, average_rating, num_pages
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM catalog").fetchone()[0]
    conn.close()
    print(f"Catalog.db ready with {count} books.")


if __name__ == "__main__":
    build_catalog()

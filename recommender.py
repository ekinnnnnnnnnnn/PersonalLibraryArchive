from collections import Counter
import math
import os
import pickle
import re
import sqlite3
import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_DB = os.path.join(BASE_DIR, "Catalog.db")
CACHE_PATH = os.path.join(BASE_DIR, "recommender_cache.pkl")

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can",
    "could", "did", "do", "does", "for", "from", "had", "has", "have", "he",
    "her", "hers", "him", "his", "how", "in", "into", "is", "it", "its",
    "just", "may", "more", "most", "must", "my", "no", "not", "of", "on",
    "one", "only", "or", "other", "our", "out", "over", "own", "she",
    "should", "so", "some", "such", "than", "that", "the", "their", "them",
    "then", "there", "these", "they", "this", "those", "through", "to", "too",
    "under", "up", "very", "was", "we", "were", "what", "when", "where",
    "which", "while", "who", "whom", "why", "will", "with", "would", "you",
    "your", "about", "after", "all", "also", "any", "because", "before",
    "between", "both", "each", "even", "first", "life", "like", "made",
    "make", "man", "many", "new", "now", "people", "story", "book", "novel",
    "world", "time", "two", "way", "well", "years", "work",
}

_MODEL_STATE = None


def _tokenize(text):
    if not text:
        return []
    return [t for t in re.findall(r"[a-z]{2,}", text.lower()) if t not in STOPWORDS]


def _build_soup(row):
    authors = (row["authors"] or "").replace(";", " ")
    categories = row["categories"] or ""
    title = row["title"] or ""
    description = row["description"] or ""
    return f"{title} {authors} {authors} {categories} {categories} {categories} {description}"


def _build_model(max_features=4000):
    conn = sqlite3.connect(CATALOG_DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT id, isbn13, title, authors, categories, thumbnail,
               description, published_year, average_rating, num_pages
        FROM catalog
        """
    ).fetchall()
    conn.close()

    catalog = [dict(r) for r in rows]
    n_docs = len(catalog)
    if n_docs == 0:
        return {"catalog": [], "vocab": {}, "idf": np.zeros(0, dtype=np.float32), "matrix": np.zeros((0, 0), dtype=np.float32), "title_index": {}, "db_mtime": 0}

    tokenized_docs = [_tokenize(_build_soup(b)) for b in catalog]
    df = Counter()
    for tokens in tokenized_docs:
        df.update(set(tokens))

    max_df = max(2, int(0.6 * n_docs))
    candidates = [(term, count) for term, count in df.items() if 2 <= count <= max_df]
    candidates.sort(key=lambda x: x[1], reverse=True)
    selected = candidates[:max_features]

    vocab = {term: idx for idx, (term, _) in enumerate(selected)}
    n_vocab = len(vocab)
    idf = np.zeros(n_vocab, dtype=np.float32)
    for term, idx in vocab.items():
        idf[idx] = math.log((1.0 + n_docs) / (1.0 + df[term])) + 1.0

    matrix = np.zeros((n_docs, n_vocab), dtype=np.float32)
    for row_idx, tokens in enumerate(tokenized_docs):
        counts = Counter(t for t in tokens if t in vocab)
        if not counts:
            continue
        for term, tf in counts.items():
            col_idx = vocab[term]
            matrix[row_idx, col_idx] = (1.0 + math.log(tf)) * idf[col_idx]
        norm = np.linalg.norm(matrix[row_idx])
        if norm > 0:
            matrix[row_idx] /= norm

    title_index = {}
    for idx, b in enumerate(catalog):
        key = b["title"].strip().lower()
        if key not in title_index:
            title_index[key] = idx

    db_mtime = os.path.getmtime(CATALOG_DB) if os.path.exists(CATALOG_DB) else 0
    state = {
        "catalog": catalog,
        "vocab": vocab,
        "idf": idf,
        "matrix": matrix,
        "title_index": title_index,
        "db_mtime": db_mtime,
    }
    try:
        with open(CACHE_PATH, "wb") as f:
            pickle.dump(state, f)
    except OSError:
        pass
    return state


def _get_model():
    global _MODEL_STATE
    db_mtime = os.path.getmtime(CATALOG_DB) if os.path.exists(CATALOG_DB) else 0

    if _MODEL_STATE is not None and _MODEL_STATE.get("db_mtime") == db_mtime:
        return _MODEL_STATE

    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, "rb") as f:
                cached = pickle.load(f)
            if cached.get("db_mtime") == db_mtime:
                _MODEL_STATE = cached
                return _MODEL_STATE
        except Exception:
            pass

    _MODEL_STATE = _build_model()
    return _MODEL_STATE


def _vectorize_text(text, vocab, idf):
    vec = np.zeros(len(vocab), dtype=np.float32)
    tokens = _tokenize(text)
    counts = Counter(t for t in tokens if t in vocab)
    if not counts:
        return vec
    for term, tf in counts.items():
        idx = vocab[term]
        vec[idx] = (1.0 + math.log(tf)) * idf[idx]
    norm = np.linalg.norm(vec)
    if norm > 0:
        vec /= norm
    return vec


def _find_catalog_idx(title, author, model):
    key = (title or "").strip().lower()
    if not key:
        return None
    if key in model["title_index"]:
        return model["title_index"][key]
    author_l = (author or "").strip().lower()
    for idx, item in enumerate(model["catalog"]):
        cat_title = item["title"].strip().lower()
        if key in cat_title or cat_title in key:
            if not author_l or author_l in (item["authors"] or "").lower():
                return idx
    return None


def _book_weight(book):
    rating = book.get("rating") or 0
    status = book.get("status") or "not read"
    if rating >= 8:
        return 2.2
    if rating >= 5:
        return 1.3
    if rating > 0:
        return 0.4
    if status == "read":
        return 1.4
    if status == "reading":
        return 1.2
    return 0.8


def _format_rec(item, score, reason):
    desc = (item.get("description") or "").strip()
    if len(desc) > 220:
        desc = desc[:217].rsplit(" ", 1)[0] + "..."
    return {
        "id": item["id"],
        "title": item["title"],
        "authors": item["authors"] or "Unknown",
        "categories": item["categories"] or "General",
        "thumbnail": (item["thumbnail"] or "").replace("http://", "https://"),
        "description": desc,
        "published_year": item["published_year"],
        "average_rating": item["average_rating"],
        "num_pages": item["num_pages"] or 100,
        "score": round(float(score) * 100, 1),
        "reason": reason,
    }


def recommend_for_user(user_books, top_n=10):
    model = _get_model()
    catalog = model["catalog"]
    if not catalog:
        return []

    owned_titles = {(b.get("bookname") or "").strip().lower() for b in user_books}

    if not user_books:
        ranked = sorted(
            catalog,
            key=lambda b: (b["average_rating"] or 0.0),
            reverse=True,
        )
        return [
            _format_rec(item, (item["average_rating"] or 4.0) / 5.0, "Top rated in catalog")
            for item in ranked[:top_n]
        ]

    profile = np.zeros(len(model["vocab"]), dtype=np.float32)

    for ub in user_books:
        weight = _book_weight(ub)
        cat_idx = _find_catalog_idx(ub.get("bookname"), ub.get("author"), model)
        if cat_idx is not None:
            vec = model["matrix"][cat_idx]
        else:
            fallback_text = (
                f"{ub.get('bookname', '')} {ub.get('author', '')} "
                f"{ub.get('author', '')} {ub.get('type', '')} {ub.get('type', '')}"
            )
            vec = _vectorize_text(fallback_text, model["vocab"], model["idf"])
        profile += weight * vec

    norm = np.linalg.norm(profile)
    if norm == 0:
        ranked = [
            b for b in sorted(catalog, key=lambda x: (x["average_rating"] or 0.0), reverse=True)
            if b["title"].strip().lower() not in owned_titles
        ]
        return [
            _format_rec(item, (item["average_rating"] or 4.0) / 5.0, "Top rated in catalog")
            for item in ranked[:top_n]
        ]

    profile /= norm
    sims = model["matrix"] @ profile

    ratings = np.array([(b["average_rating"] or 3.5) / 5.0 for b in catalog], dtype=np.float32)
    blended = 0.85 * sims + 0.15 * ratings

    order = np.argsort(blended)[::-1]
    results = []
    for idx in order:
        item = catalog[idx]
        if item["title"].strip().lower() in owned_titles:
            continue
        if sims[idx] <= 0:
            continue
        reason = f"Matches your interest in {item['categories'] or 'similar topics'}"
        results.append(_format_rec(item, sims[idx], reason))
        if len(results) >= top_n:
            break
    return results


def similar_books(bookname, author="", category="", top_n=5):
    model = _get_model()
    catalog = model["catalog"]
    if not catalog:
        return []

    cat_idx = _find_catalog_idx(bookname, author, model)
    if cat_idx is not None:
        vec = model["matrix"][cat_idx]
    else:
        text = f"{bookname} {author} {author} {category} {category} {category}"
        vec = _vectorize_text(text, model["vocab"], model["idf"])

    if np.linalg.norm(vec) == 0:
        return []

    sims = model["matrix"] @ vec
    order = np.argsort(sims)[::-1]
    target_title = (bookname or "").strip().lower()
    results = []
    for idx in order:
        item = catalog[idx]
        if idx == cat_idx or item["title"].strip().lower() == target_title:
            continue
        if sims[idx] <= 0.05:
            break
        results.append(_format_rec(item, sims[idx], f"Similar {item['categories'] or 'book'}"))
        if len(results) >= top_n:
            break
    return results

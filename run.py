from flask import *
import hashlib
import re
import secrets
import sqlite3
import os
import urllib.request
import uuid
from werkzeug.utils import secure_filename
from recommender import recommend_for_user, similar_books

app = Flask(__name__)
app.secret_key = secrets.token_hex(24)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, "Lib.db")
CATALOG_DB = os.path.join(BASE_DIR, "Catalog.db")
uploadFolder = os.path.join(BASE_DIR, 'static', 'uploads')
os.makedirs(uploadFolder, exist_ok=True)

def saltink(len=12):
    return secrets.token_hex(len)

def dbconn(db):
    conn=sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.row_factory=sqlite3.Row
    return conn

def hashink(pw,salt):
    return hashlib.sha256((pw + salt).encode('utf-8')).hexdigest()

def download_cover(cover_url):
    if not cover_url:
        return 'not uploaded'
    try:
        safe_url = cover_url.replace('http://', 'https://')
        cover_name = f"cover_{uuid.uuid4().hex[:8]}.jpg"
        cover_path = os.path.join(uploadFolder, cover_name)
        req = urllib.request.Request(safe_url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=5) as resp, open(cover_path, 'wb') as f:
            f.write(resp.read())
        return cover_name
    except Exception:
        return 'not uploaded'

@app.route('/')
def index():
    if 'usersid' not in session:
        return redirect(url_for('login'))
    searchQuery = request.args.get('search', '').strip()
    status = request.args.get('status', '').strip()
    sort = request.args.get('sort', 'newest').strip()
    sortOptions = {
        'newest': 'b.id DESC',
        'oldest': 'b.id ASC',
        'nameAZ': 'b.bookname ASC',
        'nameZA': 'b.bookname DESC',
        'author': 'b.author ASC',
        'rating': 'b.rating DESC',
        'progress': '(b.rPage * 1.0 / b.tPage) DESC',
    }
    orderBy = sortOptions.get(sort, 'b.id DESC')
    conn=dbconn(DATABASE)
    query = """
        SELECT b.*, COUNT(c.id) AS comment_count
        FROM books b
        LEFT JOIN comments c ON b.id = c.bookid
        WHERE b.userid = ?
    """
    params = [session['usersid']]
    if searchQuery:
        query += " AND (b.bookname LIKE ? OR b.author LIKE ? OR b.type LIKE ? OR c.comment LIKE ?)"
        pattern = f"%{searchQuery}%"
        params.extend([pattern, pattern, pattern, pattern])
    if status:
        query += " AND b.status = ?"
        params.append(status)
    query += f" GROUP BY b.id ORDER BY {orderBy}"

    books = conn.execute(query, params).fetchall()
    conn.close()
    return render_template("index.html",
                            username=session['username'],
                            books=books,
                            sort=sort)

@app.route('/register',methods=['GET', 'POST'])
def register():
    if request.method=='POST':
        username=request.form['username']
        pw=request.form['pw']
        salt=saltink()
        digest=hashink(pw,salt)
        conn=dbconn(DATABASE)
        try:
            conn.execute("insert into user(username,pw,salt) values (?,?,?)",
                         (username,digest,salt))
            conn.commit()
            conn.close()
            return redirect(url_for('login',success='regsok'))
        except sqlite3.IntegrityError:
            conn.close()
            return render_template("register.html",error="username is not available")
    return render_template("register.html",error=None)

@app.route('/login',methods=['GET', 'POST'])
def login():
    success=request.args.get('success')
    error=None
    if request.method=='POST':
        username=request.form['username']
        pw=request.form['pw']
        conn=dbconn(DATABASE)
        user=conn.execute("select id,pw,salt from user where username=?",
                          (username,)).fetchone()
        conn.close()
        if user and hashink(pw,user[2])==user[1]:
            session['usersid']=user[0]
            session['username']=username
            return redirect(url_for('index'))
        else:
            error="wrong username or pw"
    return render_template("login.html",error=error,success=success)

@app.route('/exit')
def exit():
    session.clear()
    return redirect(url_for('login'))

@app.route('/api/search_catalog')
def search_catalog():
    if 'usersid' not in session:
        return jsonify({'found': False, 'error': 'Unauthorized'}), 401
    q = request.args.get('q', '').strip()
    if not q:
        return jsonify({'found': False})
    conn = dbconn(CATALOG_DB)
    pattern = f"%{q}%"
    row = conn.execute(
        """
        SELECT title, authors, categories, num_pages, thumbnail
        FROM catalog
        WHERE title LIKE ? OR authors LIKE ?
        ORDER BY CASE WHEN LOWER(title) = LOWER(?) THEN 0
                      WHEN LOWER(title) LIKE LOWER(?) THEN 1
                      ELSE 2 END
        LIMIT 1
        """,
        (pattern, pattern, q, f"{q}%")
    ).fetchone()
    conn.close()
    if row is None:
        return jsonify({'found': False})
    return jsonify({
        'found': True,
        'title': row['title'],
        'authors': row['authors'] or '',
        'categories': row['categories'] or '',
        'num_pages': row['num_pages'],
        'thumbnail': row['thumbnail'] or ''
    })


@app.route('/addbook',methods=['GET', 'POST'])
def addbook():
    if 'usersid' not in session:
        return redirect(url_for('login'))
    if request.method=='POST':
        bookname=request.form['bookname']
        author=request.form['author']
        type=request.form['type']
        status=request.form.get('status','not read')
        rating=0
        if status=='read' and request.form.get('rating'):
            rating=int(request.form['rating'])
        tPage = request.form.get('tPage','').strip()
        rPage = request.form.get('rPage','0').strip() or '0'
        if status=='read':
            rPage=tPage
        try:
            total=int(tPage)
            read=int(rPage)
            if read>total:
                return render_template("addbook.html",error="read pages cannot exceed total pages")
        except ValueError:
            return render_template("addbook.html",error="total and read pages must be numbers")
        
        comment = request.form.get('comment', '').strip()
        coverUrl = request.form.get('coverUrl', '').strip()
        pdfUrl = request.form.get('pdfUrl', '').strip()
        pdfFile = request.files.get('pdfFile')
        imageFile = request.files.get('imageFile')
        pdfFilename = 'not uploaded'
        imageFilename = 'not uploaded'
        if pdfFile and pdfFile.filename:
            pdfFilename = secure_filename(pdfFile.filename)
            pdfPath = os.path.join(uploadFolder, pdfFilename)
            pdfFile.save(os.path.join(uploadFolder, pdfFilename))
        elif pdfUrl:
            try:
                pdfName = f"book_{uuid.uuid4().hex[:8]}.pdf"
                pdfPath = os.path.join(uploadFolder, pdfName)
                req = urllib.request.Request(pdfUrl, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=10) as resp, open(pdfPath, 'wb') as f:
                    f.write(resp.read())
                pdfFilename = pdfName
            except Exception:
                pdfFilename = 'not uploaded'

        if imageFile and imageFile.filename:
            imageFilename = secure_filename(imageFile.filename)
            imagePath = os.path.join(uploadFolder, imageFilename)
            imageFile.save(os.path.join(uploadFolder, imageFilename))
        elif coverUrl:
            imageFilename = download_cover(coverUrl)

        conn = dbconn(DATABASE)
        cursor = conn.cursor()
        cursor.execute("insert into books(userid,bookname,author,type,status,rating,tPage,rPage,pdfF,imageF) values (?,?,?,?,?,?,?,?,?,?)",
                     (session['usersid'],bookname,author,type,status,rating,tPage,rPage,pdfFilename,imageFilename))
        newbookid = cursor.lastrowid
        if comment:
            cursor.execute("insert into comments(bookid,userid,comment) values (?,?,?)",
                           (newbookid, session['usersid'], comment))
        conn.commit()
        conn.close()
        return redirect(url_for('index'))
    return render_template("addbook.html")

@app.route('/deletebook/<int:bookid>')
def deleteBook(bookid):
    if 'usersid' not in session:
        return redirect(url_for('login'))
    conn=dbconn(DATABASE)
    conn.execute("delete from comments where bookid=?", (bookid,))
    conn.execute("delete from books where id=? and userid=?", (bookid, session['usersid']))
    conn.commit()
    conn.close()
    return redirect(url_for('index'))

@app.route('/book/<int:bookid>', methods=['GET', 'POST'])
def bookDetail(bookid):
    if 'usersid' not in session:
        return redirect(url_for('login'))
    conn=dbconn(DATABASE)
    book=conn.execute("select * from books where id=? and userid=?",
                      (bookid,session['usersid'])).fetchone()
    if book is None:
        conn.close()
        return redirect(url_for('index'))
    if request.method=='POST':
        formType=request.form.get('formType')
        if formType=='status':
            nstat=request.form.get('status')
            if nstat and nstat in ('not read','reading','read'):
                if nstat == 'read':
                    conn.execute("update books set status=?, rPage=tPage where id=? and userid=?",
                                 (nstat,bookid,session['usersid']))
                elif nstat == 'reading':
                    conn.execute("update books set status=?, rating=0 where id=? and userid=?",
                                 (nstat,bookid,session['usersid']))
                else:
                    conn.execute("update books set status=?, rating=0, rPage=0 where id=? and userid=?",
                                 (nstat,bookid,session['usersid']))
                conn.commit()
        elif formType=='rating':
            if book and book['status']=='read' and request.form.get('rating'):
                conn.execute("update books set rating=? where id=? and userid=?",
                             (int(request.form['rating']),bookid,session['usersid']))
                conn.commit()
        elif formType=='edit':
            bookname=request.form.get('bookname', '').strip()
            author=request.form.get('author', '').strip()
            btype=request.form.get('type', '').strip()
            tPage_raw=request.form.get('tPage', '').strip()
            rPage_raw=request.form.get('rPage', '0').strip() or '0'
            try:
                tPage=int(tPage_raw)
                rPage=int(rPage_raw)
            except ValueError:
                conn.close()
                return redirect(url_for('bookDetail', bookid=bookid, error='Total and read pages must be numbers'))
            if tPage < 1 or rPage < 0 or rPage > tPage:
                conn.close()
                return redirect(url_for('bookDetail', bookid=bookid, error='Read pages cannot exceed total pages and must be valid'))
            pdfFilename=book['pdfF']
            imageFilename=book['imageF']
            pdfFile=request.files.get('pdf')
            imageFile=request.files.get('image')
            if pdfFile and pdfFile.filename:
                pdfFilename=secure_filename(pdfFile.filename)
                pdfFile.save(os.path.join(uploadFolder, pdfFilename))
            if imageFile and imageFile.filename:
                imageFilename=secure_filename(imageFile.filename)
                imageFile.save(os.path.join(uploadFolder, imageFilename))
            conn.execute("update books set bookname=?,author=?,type=?,tPage=?,rPage=?,pdfF=?,imageF=? where id=? and userid=?",
                         (bookname,author,btype,tPage,rPage,pdfFilename,imageFilename,bookid,session['usersid']))
            conn.commit()
        elif formType=='comment':
            comm=request.form.get('comment','').strip()
            if comm:
                conn.execute("insert into comments(bookid,userid,comment) values (?,?,?)",
                            (bookid,session['usersid'],comm))
                conn.commit()
        conn.close()
        return redirect(url_for('bookDetail',bookid=bookid))
    error = request.args.get('error')
    comments=conn.execute("select c.id,c.comment,c.date,u.username "
                          "from comments c join user u on c.userid=u.id "
                          "where c.bookid=? order by c.date desc ",
                          (bookid,)).fetchall()
    conn.close()
    similar = similar_books(book['bookname'], book['author'], book['type'], top_n=5)
    return render_template("bookdetail.html",book=book,comments=comments,similar=similar,error=error)


@app.route('/recommend')
def recommend():
    if 'usersid' not in session:
        return redirect(url_for('login'))
    query = request.args.get('query', '').strip()
    added = request.args.get('added', '').strip()
    conn = dbconn(DATABASE)
    rows = conn.execute(
        "SELECT bookname, author, type, status, rating FROM books WHERE userid=?",
        (session['usersid'],),
    ).fetchall()
    conn.close()
    user_books = [dict(r) for r in rows]

    if query:
        recommendations = similar_books(query, top_n=10)
    else:
        recommendations = recommend_for_user(user_books, top_n=10)

    return render_template(
        "recommend.html",
        recommendations=recommendations,
        has_books=len(user_books) > 0,
        query=query,
        added=added,
    )


@app.route('/recommend/add/<int:catalog_id>', methods=['POST'])
def recommend_add(catalog_id):
    if 'usersid' not in session:
        return redirect(url_for('login'))
    cat_conn = dbconn(CATALOG_DB)
    cat_book = cat_conn.execute(
        "SELECT title, authors, categories, num_pages, thumbnail FROM catalog WHERE id=?",
        (catalog_id,),
    ).fetchone()
    cat_conn.close()
    if cat_book is None:
        return redirect(url_for('recommend'))

    raw_author = (cat_book['authors'] or '').replace(';', ' ').strip()
    clean_author = re.sub(r'[^a-zA-ZçÇğĞıİöÖşŞüÜ\s]', '', raw_author).strip() or 'Unknown'
    raw_type = (cat_book['categories'] or '').strip()
    clean_type = re.sub(r'[^a-zA-ZçÇğĞıİöÖşŞüÜ\s]', '', raw_type).strip() or 'General'
    total_pages = cat_book['num_pages'] if (cat_book['num_pages'] and cat_book['num_pages'] > 0) else 100
    image_filename = download_cover(cat_book['thumbnail'])

    conn = dbconn(DATABASE)
    conn.execute(
        "INSERT INTO books(userid,bookname,author,type,status,rating,tPage,rPage,pdfF,imageF) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            session['usersid'],
            cat_book['title'],
            clean_author,
            clean_type,
            'not read',
            0,
            total_pages,
            0,
            'not uploaded',
            image_filename,
        ),
    )
    conn.commit()
    conn.close()
    return redirect(url_for('recommend', added=cat_book['title']))








if __name__=="__main__":
    app.run(debug=True)
\
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, session, flash, g
from werkzeug.security import generate_password_hash, check_password_hash
import os

DATABASE = os.path.join(os.path.dirname(__file__), "library.db")

app = Flask(__name__)
app.config["SECRET_KEY"] = "replace-this-with-a-random-secret-key"


# ---------------------- DB helpers ----------------------
def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE)
        db.row_factory = sqlite3.Row
    return db

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()

def query_db(query, args=(), one=False):
    cur = get_db().execute(query, args)
    rv = cur.fetchall()
    cur.close()
    return (rv[0] if rv else None) if one else rv

def execute_db(query, args=()):
    db = get_db()
    cur = db.execute(query, args)
    db.commit()
    return cur.lastrowid


# ---------------------- DB init & seed ----------------------
SCHEMA_SQL = r'''
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    isbn TEXT UNIQUE,
    copies_total INTEGER NOT NULL DEFAULT 1,
    copies_available INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    book_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'Pending', -- Pending, Approved, Rejected, Issued, Returned
    requested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(id),
    FOREIGN KEY(book_id) REFERENCES books(id)
);
'''

SEED_BOOKS = [
    ("The Pragmatic Programmer", "Andrew Hunt; David Thomas", "978-0201616224", 5, 5),
    ("Clean Code", "Robert C. Martin", "978-0132350884", 4, 4),
    ("Introduction to Algorithms", "Thomas H. Cormen", "978-0262033848", 3, 3),
    ("Design Patterns", "Erich Gamma et al.", "978-0201633610", 2, 2),
    ("Python Crash Course", "Eric Matthes", "978-1593279288", 6, 6),
    ("Deep Learning", "Ian Goodfellow; Yoshua Bengio; Aaron Courville", "978-0262035613", 2, 2),
    ("Data Structures and Algorithms in Python", "Goodrich; Tamassia; Goldwasser", "978-1118290279", 3, 3),
]

def init_db():
    execute_db("PRAGMA foreign_keys = ON;")
    get_db().executescript(SCHEMA_SQL)
    # Seed if empty
    count = query_db("SELECT COUNT(*) as c FROM books", one=True)["c"]
    if count == 0:
        for b in SEED_BOOKS:
            execute_db(
                "INSERT INTO books(title, author, isbn, copies_total, copies_available) VALUES (?, ?, ?, ?, ?)",
                b,
            )


# ---------------------- Auth utilities ----------------------
def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    return query_db("SELECT * FROM users WHERE id = ?", (uid,), one=True)


def login_required(view_func):
    from functools import wraps
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not current_user():
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)
    return wrapped


# ---------------------- Routes ----------------------
@app.before_request
def before_request():
    
    init_db()

@app.route("/")
def index():
    if current_user():
        return redirect(url_for("dashboard"))
    return render_template("index.html")

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("All fields are required.", "danger")
            return redirect(url_for("signup"))

        existing = query_db("SELECT id FROM users WHERE email = ?", (email,), one=True)
        if existing:
            flash("Email already registered. Please log in.", "warning")
            return redirect(url_for("login"))

        pw_hash = generate_password_hash(password)
        uid = execute_db(
            "INSERT INTO users(name, email, password_hash) VALUES (?, ?, ?)",
            (name, email, pw_hash),
        )
        session["user_id"] = uid
        flash("Welcome! Your account has been created.", "success")
        return redirect(url_for("dashboard"))
    return render_template("signup.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = query_db("SELECT * FROM users WHERE email = ?", (email,), one=True)
        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.", "danger")
            return redirect(url_for("login"))

        session["user_id"] = user["id"]
        flash("Logged in successfully.", "success")
        next_url = request.args.get("next") or url_for("dashboard")
        return redirect(next_url)
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))

@app.route("/dashboard")
@login_required
def dashboard():
    q = request.args.get("q", "").strip()
    if q:
        like = f"%{q}%"
        books = query_db(
            "SELECT * FROM books WHERE title LIKE ? OR author LIKE ? OR isbn LIKE ? ORDER BY title LIMIT 100",
            (like, like, like),
        )
    else:
        books = query_db("SELECT * FROM books ORDER BY title LIMIT 100")
    return render_template("dashboard.html", books=books, q=q, user=current_user())

@app.route("/request/<int:book_id>", methods=["POST"])
@login_required
def request_book(book_id):
    # confirm book exists
    book = query_db("SELECT * FROM books WHERE id = ?", (book_id,), one=True)
    if not book:
        flash("Book not found.", "danger")
        return redirect(url_for("dashboard"))
    # create request
    execute_db(
        "INSERT INTO requests(user_id, book_id, status) VALUES (?, ?, 'Pending')",
        (current_user()["id"], book_id),
    )
    flash("Request placed. Librarian will review.", "success")
    return redirect(url_for("my_requests"))

@app.route("/my-requests")
@login_required
def my_requests():
    rows = query_db(
        'SELECT r.id, r.status, r.requested_at, b.title, b.author, b.isbn '
        'FROM requests r '
        'JOIN books b ON r.book_id = b.id '
        'WHERE r.user_id = ? '
        'ORDER BY r.requested_at DESC',
        (current_user()["id"],),
    )
    return render_template("requests.html", rows=rows)


@app.route("/admin-demo-requests/<token>")
def admin_demo_requests(token):
    if token != "demo123":
        flash("Invalid admin token.", "danger")
        return redirect(url_for("index"))
    rows = query_db(
        """SELECT r.id, r.status, r.requested_at, u.name as user_name,
                  b.title, b.author
           FROM requests r
           JOIN users u ON u.id = r.user_id
           JOIN books b ON b.id = r.book_id
           ORDER BY r.requested_at DESC"""
    )
    return render_template("admin_demo_requests.html", rows=rows, token=token)




@app.route("/admin-demo/<action>/<int:req_id>/<token>")
def admin_demo(action, req_id, token):
   
    if token != "demo123":
        flash("Invalid admin token.", "danger")
        return redirect(url_for("index"))
    r = query_db("SELECT * FROM requests WHERE id = ?", (req_id,), one=True)
    if not r:
        flash("Request not found.", "danger")
        return redirect(url_for("index"))
    if action not in ("approve", "reject", "issue", "return"):
        flash("Unknown action.", "danger")
        return redirect(url_for("index"))

    status_map = {
        "approve": "Approved",
        "reject": "Rejected",
        "issue": "Issued",
        "return": "Returned",
    }
    new_status = status_map[action]

    # Adjust copies on issue/return
    if new_status == "Issued":
        book = query_db("SELECT copies_available FROM books WHERE id = ?", (r["book_id"],), one=True)
        if book and book["copies_available"] > 0:
            execute_db("UPDATE books SET copies_available = copies_available - 1 WHERE id = ?", (r["book_id"],))
        else:
            flash("No copies available to issue.", "warning")
            return redirect(url_for("index"))
    elif new_status == "Returned":
        execute_db("UPDATE books SET copies_available = copies_available + 1 WHERE id = ?", (r["book_id"],))

    execute_db("UPDATE requests SET status = ? WHERE id = ?", (new_status, req_id))
    flash(f"Request {req_id} marked as {new_status}.", "success")
    return redirect(url_for("index"))


if __name__ == "__main__":
    # Run the app
    app.run(debug=True)

from flask import Flask, render_template_string, request, redirect, url_for, session, flash, jsonify
import os
import base64
import hashlib
import random
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime

# ── Database: PostgreSQL on Render, SQLite locally ──
DATABASE_URL = os.environ.get('DATABASE_URL')

if DATABASE_URL:
    import psycopg2
    import psycopg2.extras

    def _fix_sql(sql):
        import re
        sql = sql.replace('?', '%s')
        sql = sql.replace('INTEGER PRIMARY KEY AUTOINCREMENT', 'SERIAL PRIMARY KEY')
        sql = sql.replace(' AUTOINCREMENT', '')
        sql = sql.replace('INSERT OR REPLACE INTO', 'INSERT INTO')
        sql = sql.replace('INSERT OR IGNORE INTO', 'INSERT INTO')
        sql = re.sub(r' DEFAULT "([^"]*)"', r" DEFAULT '\1'", sql)
        sql = re.sub(r"datetime\('now',\s*'-(\d+) hours'\)", r"(NOW() - INTERVAL '\1 hours')::text", sql)
        sql = re.sub(r"datetime\('now',\s*'-(\d+) days'\)", r"(NOW() - INTERVAL '\1 days')::text", sql)
        sql = re.sub(r"datetime\('now'\)", "NOW()::text", sql)
        return sql

    class _PGConn:
        def __init__(self):
            self._conn = psycopg2.connect(DATABASE_URL, sslmode='require')
            self._conn.autocommit = False
        def cursor(self):
            return _PGCursor(self._conn, self._conn.cursor())
        def commit(self):
            self._conn.commit()
        def close(self):
            self._conn.close()
        def rollback(self):
            self._conn.rollback()

    class _PGCursor:
        def __init__(self, conn, cur):
            self._conn = conn
            self._cur = cur
        def execute(self, sql, params=None):
            sql = _fix_sql(sql)
            # Handle ALTER TABLE - ignore if column exists
            if 'ALTER TABLE' in sql and 'ADD COLUMN' in sql:
                try:
                    if params: self._cur.execute(sql, params)
                    else: self._cur.execute(sql)
                    self._conn.commit()
                except Exception:
                    self._conn.rollback()
                return
            # Handle INSERT INTO meta with ON CONFLICT
            if "INSERT INTO meta" in sql and "catalog_version" in sql:
                sql = sql.replace(
                    "INSERT INTO meta (key,value) VALUES (%s, %s)",
                    "INSERT INTO meta (key,value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value"
                )
                if "ON CONFLICT" not in sql:
                    sql += " ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value"
            try:
                if params: self._cur.execute(sql, params)
                else: self._cur.execute(sql)
            except Exception as e:
                self._conn.rollback()
                raise e
        def executemany(self, sql, seq):
            sql = _fix_sql(sql)
            self._cur.executemany(sql, seq)
        def fetchone(self):
            r = self._cur.fetchone()
            if r is None: return None
            if isinstance(r, (list, tuple)): return tuple(r)
            return tuple(r.values()) if hasattr(r, 'values') else tuple(r)
        def fetchall(self):
            rows = self._cur.fetchall()
            result = []
            for r in rows:
                if isinstance(r, (list, tuple)):
                    result.append(tuple(r))
                elif hasattr(r, 'values'):
                    result.append(tuple(r.values()))
                else:
                    result.append(tuple(r))
            return result
        def __iter__(self):
            return iter(self.fetchall())

    class sqlite3:
        @staticmethod
        def connect(db):
            return _PGConn()

    USERS_DB = 'users'
    STORE_DB = 'store'

else:
    import sqlite3
    USERS_DB = 'users.db'
    STORE_DB = 'store.db'

app = Flask(__name__)
app.secret_key = 'elite-cloth-store-secret-key'
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024

# ── Email Config ──
GMAIL_ADDRESS = 'elijaholemgbe336@gmail.com'
GMAIL_APP_PASSWORD = 'bjlguvymhcjusyow'
ADMIN_PASSWORD = 'Admin@1234'  

def send_email(to_email, subject, body):
    try:
        msg = MIMEMultipart()
        msg['From'] = GMAIL_ADDRESS
        msg['To'] = to_email
        msg['Subject'] = subject
        msg.attach(MIMEText(body, 'html'))
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(GMAIL_ADDRESS, GMAIL_APP_PASSWORD)
        server.send_message(msg)
        server.quit()
        return True
    except Exception as e:
        print(f'Email error: {e}')
        return False

def init_users_db():
    conn = sqlite3.connect(USERS_DB)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        verified INTEGER DEFAULT 0,
        verification_code TEXT,
        profile_picture TEXT,
        registered_at TEXT DEFAULT CURRENT_TIMESTAMP
    )''' if DATABASE_URL else '''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        verified INTEGER DEFAULT 0,
        verification_code TEXT,
        profile_picture TEXT,
        registered_at TEXT DEFAULT CURRENT_TIMESTAMP
    )''')
    conn.commit()
    conn.close()

init_users_db()

def init_store_db():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS products (
            id SERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            price REAL NOT NULL,
            category TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'General',
            image TEXT,
            stock INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    ''' if DATABASE_URL else '''
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            price REAL NOT NULL,
            category TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'General',
            image TEXT,
            stock INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    ''')
    conn.commit()
    c.execute('''
        CREATE TABLE IF NOT EXISTS orders (
            id SERIAL PRIMARY KEY,
            user_email TEXT NOT NULL,
            items TEXT NOT NULL,
            total REAL NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL
        )
    ''' if DATABASE_URL else '''
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_email TEXT NOT NULL,
            items TEXT NOT NULL,
            total REAL NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL
        )
    ''')
    c.execute("""CREATE TABLE IF NOT EXISTS reviews (
        id SERIAL PRIMARY KEY,
        product_id INTEGER NOT NULL,
        user_email TEXT NOT NULL,
        rating INTEGER NOT NULL,
        comment TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""" if DATABASE_URL else """CREATE TABLE IF NOT EXISTS reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL,
        user_email TEXT NOT NULL,
        rating INTEGER NOT NULL,
        comment TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS wishlist (
        id SERIAL PRIMARY KEY,
        user_email TEXT NOT NULL,
        product_id INTEGER NOT NULL,
        added_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_email, product_id)
    )""" if DATABASE_URL else """CREATE TABLE IF NOT EXISTS wishlist (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT NOT NULL,
        product_id INTEGER NOT NULL,
        added_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_email, product_id)
    )""")
    # Notifications table
    c.execute("""CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT NOT NULL,
        type TEXT NOT NULL,
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        is_read INTEGER DEFAULT 0,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    # Per-size stock table
    c.execute("""CREATE TABLE IF NOT EXISTS product_size_stock (
        id SERIAL PRIMARY KEY,
        product_id INTEGER NOT NULL,
        size TEXT NOT NULL,
        stock INTEGER DEFAULT 10,
        UNIQUE(product_id, size)
    )""" if DATABASE_URL else """CREATE TABLE IF NOT EXISTS product_size_stock (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL,
        size TEXT NOT NULL,
        stock INTEGER DEFAULT 10,
        UNIQUE(product_id, size)
    )""")
    c.execute('SELECT COUNT(*) FROM products')
    if c.fetchone()[0] == 0:
        # (name, description, price, category, type, image_url, stock)
        samples = [
            # ── MEN T-SHIRTS ──
            ("Classic White Tee",         "Premium 100% cotton comfort fit",             15.99, "Men","T-Shirts","https://images.unsplash.com/photo-1521572163474-6864f9cf17ab?w=600&q=80",50),
            ("Polo Shirt",                "Classic Lacoste-style polo shirt",            29.99, "Men","T-Shirts","https://images.unsplash.com/photo-1586363104862-3a5e2ab60d99?w=600&q=80",30),
            ("Striped T-Shirt",           "Bold horizontal stripe casual tee",           18.99, "Men","T-Shirts","https://images.unsplash.com/photo-1554568218-0f1715e72254?w=600&q=80",40),
            ("V-Neck T-Shirt",            "Slim fit V-neck everyday tee",                16.99, "Men","T-Shirts","https://images.unsplash.com/photo-1583743814966-8936f5b7be1a?w=600&q=80",45),
            ("Graphic Print Tee",         "Bold graphic streetwear tee",                 19.99, "Men","T-Shirts","https://images.unsplash.com/photo-1503341504253-dff4815485f1?w=600&q=80",35),
            # ── MEN JOGGERS ──
            ("Men's Slim Joggers",        "Slim-fit tapered jogger pants",               24.99, "Men","Joggers","https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",35),
            ("Men's Track Joggers",       "Sporty side-stripe track joggers",            27.99, "Men","Joggers","https://images.unsplash.com/photo-1556909114-f6e7ad7d3136?w=600&q=80",25),
            ("Fleece Joggers",            "Warm fleece-lined winter joggers",            32.99, "Men","Joggers","https://images.unsplash.com/photo-1515886657613-9f3515b0c78f?w=600&q=80",20),
            ("Cargo Jogger Pants",        "Multi-pocket casual cargo joggers",           34.99, "Men","Joggers","https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",18),
            # ── MEN TROUSERS ──
            ("Slim Fit Trousers",         "Sharp formal slim fit trousers",              44.99, "Men","Trousers","https://images.unsplash.com/photo-1624378439575-d8705ad7ae80?w=600&q=80",25),
            ("Chino Trousers",            "Modern slim-fit chinos",                      39.99, "Men","Trousers","https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",30),
            ("Formal Black Trousers",     "Classic office-ready black trousers",         54.99, "Men","Trousers","https://images.unsplash.com/photo-1594938298603-c8148c4b4f8e?w=600&q=80",22),
            ("Linen Trousers",            "Breathable summer linen trousers",            42.99, "Men","Trousers","https://images.unsplash.com/photo-1602810316693-3667c854239a?w=600&q=80",18),
            # ── MEN BELTS ──
            ("Louis Vuitton Style Belt",  "LV-pattern premium leather belt",             45.99, "Men","Belts","https://images.unsplash.com/photo-1611560985923-5cf2f3481b3c?w=600&q=80",30),
            ("Gucci Style Belt",          "Double G gold-buckle leather belt",           49.99, "Men","Belts","https://images.unsplash.com/photo-1553062407-98eeb64c6a62?w=600&q=80",25),
            ("Plain Leather Belt",        "Classic everyday genuine leather belt",       19.99, "Men","Belts","https://images.unsplash.com/photo-1585386959984-a4155224a1ad?w=600&q=80",40),
            ("Woven Canvas Belt",         "Casual braided canvas belt",                  12.99, "Men","Belts","https://images.unsplash.com/photo-1622560480605-d83c853bc5c3?w=600&q=80",35),
            ("Reversible Leather Belt",   "2-in-1 black & brown reversible belt",        24.99, "Men","Belts","https://images.unsplash.com/photo-1624623278313-a930126a11c3?w=600&q=80",28),
            # ── MEN SOCKS ──
            ("Men's Ankle Socks",         "Pack of 3 white cotton ankle socks",           9.99, "Men","Socks","https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",60),
            ("Men's Crew Socks",          "Pack of 3 crew-length sport socks",           10.99, "Men","Socks","https://images.unsplash.com/photo-1612178537253-bccd437b730e?w=600&q=80",55),
            ("Compression Socks",         "Athletic compression socks, pack of 2",       14.99, "Men","Socks","https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=600&q=80",40),
            # ── MEN JACKETS ──
            ("Denim Jacket",              "Classic stonewash blue denim jacket",         59.99, "Men","Jackets","https://images.unsplash.com/photo-1544022613-e87ca75a784a?w=600&q=80",20),
            ("Bomber Jacket",             "Trendy varsity bomber jacket",                69.99, "Men","Jackets","https://images.unsplash.com/photo-1591047139829-d91aecb6caea?w=600&q=80",15),
            ("Windbreaker Jacket",        "Lightweight waterproof windbreaker",          74.99, "Men","Jackets","https://images.unsplash.com/photo-1551488831-00ddcb6c6bd3?w=600&q=80",12),
            # ── MEN SHORTS ──
            ("Men's Chino Shorts",        "Smart casual summer chino shorts",            22.99, "Men","Shorts","https://images.unsplash.com/photo-1591195853828-11db59a44f43?w=600&q=80",25),
            ("Men's Sports Shorts",       "Breathable sports training shorts",           18.99, "Men","Shorts","https://images.unsplash.com/photo-1562183241-b937e9d4f0d7?w=600&q=80",30),
            ("Denim Shorts",              "Relaxed fit frayed denim shorts",             28.99, "Men","Shorts","https://images.unsplash.com/photo-1542272604-787c3835535d?w=600&q=80",20),
            # ── WOMEN BLOUSES ──
            ("Elegant Silk Blouse",       "Premium silk-touch formal blouse",            29.99, "Women","Blouses","https://images.unsplash.com/photo-1485462537746-965f33f52f7d?w=600&q=80",35),
            ("Floral Print Blouse",       "Vibrant floral printed blouse",               26.99, "Women","Blouses","https://images.unsplash.com/photo-1596755094514-f87e34085b2c?w=600&q=80",28),
            ("Chiffon Blouse",            "Lightweight layered chiffon blouse",          32.99, "Women","Blouses","https://images.unsplash.com/photo-1503342394128-c104d54dba01?w=600&q=80",22),
            ("Off-Shoulder Blouse",       "Trendy off-shoulder ruffle blouse",           34.99, "Women","Blouses","https://images.unsplash.com/photo-1525507119028-ed4c629a60a3?w=600&q=80",18),
            # ── WOMEN SKIRTS ──
            ("Mini Skirt",                "Trendy A-line mini skirt",                    28.99, "Women","Skirts","https://images.unsplash.com/photo-1583496661160-fb5218afa9a0?w=600&q=80",30),
            ("Midi Skirt",                "Flowy satin midi skirt",                      32.99, "Women","Skirts","https://images.unsplash.com/photo-1577900232427-18219b9166a0?w=600&q=80",28),
            ("Pleated Mini Skirt",        "Cute pleated school-style mini",              24.99, "Women","Skirts","https://images.unsplash.com/photo-1594938374182-a57369de0a9a?w=600&q=80",25),
            ("Maxi Skirt",                "Bohemian floor-length maxi skirt",            38.99, "Women","Skirts","https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80",15),
            # ── WOMEN TOPS ──
            ("Crop Top",                  "Ribbed stretch everyday crop top",            18.99, "Women","Tops","https://images.unsplash.com/photo-1523381210434-271e8be1f52b?w=600&q=80",40),
            ("Women's Tank Top",          "Basic smooth stretch tank top",               14.99, "Women","Tops","https://images.unsplash.com/photo-1503342217505-b0a15ec3261c?w=600&q=80",45),
            ("Puff Sleeve Top",           "Trendy puff-shoulder fashion top",            22.99, "Women","Tops","https://images.unsplash.com/photo-1571513800374-df1bbe650e56?w=600&q=80",30),
            ("Corset Top",                "Structured boned corset fashion top",         27.99, "Women","Tops","https://images.unsplash.com/photo-1516762689617-e1cffcef479d?w=600&q=80",20),
            # ── WOMEN LEGGINGS ──
            ("High Waist Leggings",       "Squat-proof high-waist yoga leggings",        27.99, "Women","Leggings","https://images.unsplash.com/photo-1506629082955-511b1aa562c8?w=600&q=80",35),
            ("Printed Leggings",          "Bold animal print pattern leggings",          24.99, "Women","Leggings","https://images.unsplash.com/photo-1538805060514-97d9cc17730c?w=600&q=80",30),
            ("Seamless Leggings",         "No-seam buttery soft gym leggings",           29.99, "Women","Leggings","https://images.unsplash.com/photo-1571731956672-f2b94d7dd0cb?w=600&q=80",28),
            ("Floral Leggings",           "Pretty floral printed stretch leggings",      22.99, "Women","Leggings","https://images.unsplash.com/photo-1539109136881-3be0616acf4b?w=600&q=80",25),
            ("Thermal Leggings",          "Warm fleece-lined thermal leggings",          34.99, "Women","Leggings","https://images.unsplash.com/photo-1517841905240-472988babdf9?w=600&q=80",20),
            # ── WOMEN JOGGERS ──
            ("Women's Slim Joggers",      "Tapered slim-fit everyday joggers",           28.99, "Women","Joggers","https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80",30),
            ("Women's Track Joggers",     "Sports side-stripe jogger pants",             32.99, "Women","Joggers","https://images.unsplash.com/photo-1515886657613-9f3515b0c78f?w=600&q=80",25),
            ("Tie-Dye Joggers",           "Trendy tie-dye relaxed joggers",              26.99, "Women","Joggers","https://images.unsplash.com/photo-1556909114-f6e7ad7d3136?w=600&q=80",20),
            ("Velvet Joggers",            "Luxurious velvet soft jogger pants",          38.99, "Women","Joggers","https://images.unsplash.com/photo-1594938374182-a57369de0a9a?w=600&q=80",15),
            # ── WOMEN TROUSERS ──
            ("Women's Slim Trousers",     "Smart office-ready slim trousers",            42.99, "Women","Trousers","https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",22),
            ("Wide Leg Trousers",         "Breezy wide-leg fashion trousers",            44.99, "Women","Trousers","https://images.unsplash.com/photo-1624378439575-d8705ad7ae80?w=600&q=80",18),
            # ── WOMEN JEANS ──
            ("High Waist Jeans",          "Classic high-waist skinny jeans",             49.99, "Women","Jeans","https://images.unsplash.com/photo-1541099649105-f69ad21f3246?w=600&q=80",20),
            ("Mom Jeans",                 "Relaxed 90s-style mom jeans",                 44.99, "Women","Jeans","https://images.unsplash.com/photo-1542272604-787c3835535d?w=600&q=80",18),
            ("Ripped Skinny Jeans",       "Trendy ripped knee skinny jeans",             52.99, "Women","Jeans","https://images.unsplash.com/photo-1541099649105-f69ad21f3246?w=600&q=80",15),
            # ── WOMEN DRESSES ──
            ("Floral Sundress",           "Light breezy floral summer dress",            34.99, "Women","Dresses","https://images.unsplash.com/photo-1572804013309-59a88b7e92f1?w=600&q=80",25),
            ("Bodycon Dress",             "Figure-hugging stretch bodycon dress",        38.99, "Women","Dresses","https://images.unsplash.com/photo-1595777457583-95e059d581b8?w=600&q=80",20),
            ("Wrap Dress",                "Classic V-neck wrap-style dress",             42.99, "Women","Dresses","https://images.unsplash.com/photo-1566174053879-31528523f8ae?w=600&q=80",18),
            ("Maxi Dress",                "Elegant floor-length evening maxi dress",     54.99, "Women","Dresses","https://images.unsplash.com/photo-1496747611176-843222e1e57c?w=600&q=80",12),
            # ── KIDS TOPS ──
            ("Kids Graphic Tee",          "Fun dinosaur graphic kids t-shirt",           12.99, "Kids","Tops","https://images.unsplash.com/photo-1519238263530-99bdd11df2ea?w=600&q=80",40),
            ("Kids Plain Top",            "Soft 100% cotton everyday top",               10.99, "Kids","Tops","https://images.unsplash.com/photo-1522771930-78848d9293e8?w=600&q=80",45),
            ("Kids Polo Shirt",           "Smart kids collar polo shirt",                15.99, "Kids","Tops","https://images.unsplash.com/photo-1503342394128-c104d54dba01?w=600&q=80",30),
            ("Kids Striped Tee",          "Colourful striped cotton tee",                11.99, "Kids","Tops","https://images.unsplash.com/photo-1554568218-0f1715e72254?w=600&q=80",35),
            # ── KIDS TROUSERS ──
            ("Kids Slim Trousers",        "Durable everyday slim trousers",              17.99, "Kids","Trousers","https://images.unsplash.com/photo-1503944583220-79d8926ad5e2?w=600&q=80",35),
            ("Kids Cargo Trousers",       "Multi-pocket cargo trousers",                 19.99, "Kids","Trousers","https://images.unsplash.com/photo-1471286174890-9c112ffca5b4?w=600&q=80",25),
            ("Kids Jogger Trousers",      "Comfy elasticated jogger trousers",           16.99, "Kids","Trousers","https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",28),
            # ── KIDS SOCKS ──
            ("Kids Ankle Socks",          "Pack of 5 fun colourful ankle socks",          7.99, "Kids","Socks","https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",60),
            ("Kids Knee Socks",           "Pack of 3 patterned knee-high socks",          8.99, "Kids","Socks","https://images.unsplash.com/photo-1612178537253-bccd437b730e?w=600&q=80",50),
            # ── KIDS HOODIES ──
            ("Kids Pullover Hoodie",      "Warm cosy pullover kids hoodie",              24.99, "Kids","Hoodies","https://images.unsplash.com/photo-1620799140408-edc6dcb6d633?w=600&q=80",25),
            ("Kids Zip Hoodie",           "Easy zip-up fleece kids hoodie",              26.99, "Kids","Hoodies","https://images.unsplash.com/photo-1509942774463-acf339cf87d5?w=600&q=80",20),
            ("Kids Oversized Hoodie",     "Oversized cosy fit hoodie",                   28.99, "Kids","Hoodies","https://images.unsplash.com/photo-1556821840-3a63f15732ce?w=600&q=80",15),
            # ── KIDS JOGGERS ──
            ("Kids Slim Joggers",         "Comfy slim-fit everyday joggers",             19.99, "Kids","Joggers","https://images.unsplash.com/photo-1560243563-062bfc001d68?w=600&q=80",30),
            ("Kids Track Joggers",        "Sport stripe kids joggers",                   21.99, "Kids","Joggers","https://images.unsplash.com/photo-1556909114-f6e7ad7d3136?w=600&q=80",25),
            # ── KIDS SHORTS ──
            ("Kids Casual Shorts",        "Lightweight summer casual shorts",            13.99, "Kids","Shorts","https://images.unsplash.com/photo-1519457431-44ccd64a579b?w=600&q=80",30),
            ("Kids Denim Shorts",         "Classic denim cut-off shorts",                15.99, "Kids","Shorts","https://images.unsplash.com/photo-1542272604-787c3835535d?w=600&q=80",22),
        ]
        now = datetime.now().strftime('%Y-%m-%d')
        c.executemany('INSERT INTO products (name, description, price, category, type, image, stock, created_at) VALUES (?,?,?,?,?,?,?,?)',
                      [(s[0],s[1],s[2],s[3],s[4],s[5],s[6],now) for s in samples])
    conn.commit()
    conn.close()

init_store_db()

def patch_product_images():
    """Update existing products with real image URLs if they have no image."""
    IMAGE_MAP = {
        "Classic White Tee": "https://images.unsplash.com/photo-1521572163474-6864f9cf17ab?w=600&q=80",
        "Polo Shirt": "https://images.unsplash.com/photo-1586363104862-3a5e2ab60d99?w=600&q=80",
        "Men's Joggers": "https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80",
        "Men's Track Joggers": "https://images.unsplash.com/photo-1565084888279-aca607ecce0c?w=600&q=80",
        "Slim Fit Trousers": "https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",
        "Chino Trousers": "https://images.unsplash.com/photo-1624378439575-d8705ad7ae80?w=600&q=80",
        "Men's Leather Belt": "https://images.unsplash.com/photo-1553062407-98eeb64c6a62?w=600&q=80",
        "Men's Canvas Belt": "https://images.unsplash.com/photo-1594938298603-c8148c4b4a30?w=600&q=80",
        "Men's Ankle Socks": "https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",
        "Men's Crew Socks": "https://images.unsplash.com/photo-1612178537253-bccd437b730e?w=600&q=80",
        "Denim Jacket": "https://images.unsplash.com/photo-1544022613-e87ca75a784a?w=600&q=80",
        "Men's Shorts": "https://images.unsplash.com/photo-1591195853828-11db59a44f43?w=600&q=80",
        "Elegant Blouse": "https://images.unsplash.com/photo-1485462537746-965f33f52f7d?w=600&q=80",
        "Floral Blouse": "https://images.unsplash.com/photo-1596755094514-f87e34085b2c?w=600&q=80",
        "Mini Skirt": "https://images.unsplash.com/photo-1583496661160-fb5886a0aaaa?w=600&q=80",
        "Midi Skirt": "https://images.unsplash.com/photo-1577900232427-18219b9166a0?w=600&q=80",
        "Crop Top": "https://images.unsplash.com/photo-1523381210434-271e8be1f52b?w=600&q=80",
        "Women's Tank Top": "https://images.unsplash.com/photo-1503342217505-b0a15ec3261c?w=600&q=80",
        "High Waist Leggings": "https://images.unsplash.com/photo-1506629082955-511b1aa562c8?w=600&q=80",
        "Printed Leggings": "https://images.unsplash.com/photo-1539109136881-3be0616acf4b?w=600&q=80",
        "Women's Trousers": "https://images.unsplash.com/photo-1594938374184-0f5e2e3e6f9b?w=600&q=80",
        "Women's Jogger Trousers": "https://images.unsplash.com/photo-1548883354-94bcfe321cbb?w=600&q=80",
        "High Waist Jeans": "https://images.unsplash.com/photo-1541099649105-f69ad21f3246?w=600&q=80",
        "Floral Sundress": "https://images.unsplash.com/photo-1572804013427-4d7ca7268217?w=600&q=80",
        "Kids Graphic Tee": "https://images.unsplash.com/photo-1519238263530-99bdd11df2ea?w=600&q=80",
        "Kids Plain Top": "https://images.unsplash.com/photo-1522771930-78848d9293e8?w=600&q=80",
        "Kids Trousers": "https://images.unsplash.com/photo-1503944583220-79d8926ad5e2?w=600&q=80",
        "Kids Cargo Trousers": "https://images.unsplash.com/photo-1471286174890-9c112ffca5b4?w=600&q=80",
        "Kids Ankle Socks": "https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",
        "Kids Knee Socks": "https://images.unsplash.com/photo-1612178537253-bccd437b730e?w=600&q=80",
        "Kids Hoodie": "https://images.unsplash.com/photo-1620799140408-edc6dcb6d633?w=600&q=80",
        "Kids Zip Hoodie": "https://images.unsplash.com/photo-1509942774463-acf339cf87d5?w=600&q=80",
        "Kids Joggers": "https://images.unsplash.com/photo-1560243563-062bfc001d68?w=600&q=80",
        "Kids Shorts": "https://images.unsplash.com/photo-1519457431-44ccd64a579b?w=600&q=80",
    }
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    for name, url in IMAGE_MAP.items():
        c.execute("UPDATE products SET image=? WHERE name=? AND (image IS NULL OR image='')", (url, name))
    conn.commit()
    conn.close()

patch_product_images()

def migrate_reseed_products():
    """Wipe and reseed catalog if version flag not set (v3 = expanded catalog + correct images)."""
    CATALOG_VERSION = 'v7'
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Check version flag stored in a simple meta table
    c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("SELECT value FROM meta WHERE key='catalog_version'")
    row = c.fetchone()
    if row and row[0] == CATALOG_VERSION:
        conn.close()
        return
    # Version mismatch — reseed catalog products only
    # Keep any custom products added by admin (products NOT in the standard catalog names)
    CATALOG_NAMES = [
        "Classic White Tee","Polo Shirt","Striped T-Shirt","V-Neck T-Shirt","Graphic Print Tee",
        "Mens Slim Joggers","Mens Track Joggers","Fleece Joggers","Cargo Jogger Pants",
        "Slim Fit Trousers","Chino Trousers","Formal Black Trousers","Linen Trousers",
        "Louis Vuitton Style Belt","Gucci Style Belt","Plain Leather Belt","Woven Canvas Belt","Reversible Leather Belt",
        "Mens Ankle Socks","Mens Crew Socks","Compression Socks",
        "Denim Jacket","Bomber Jacket","Windbreaker Jacket",
        "Mens Chino Shorts","Mens Sports Shorts","Denim Shorts",
        "Elegant Silk Blouse","Floral Print Blouse","Chiffon Blouse","Off-Shoulder Blouse",
        "Mini Skirt","Midi Skirt","Pleated Mini Skirt","Maxi Skirt",
        "Crop Top","Women Tank Top","Puff Sleeve Top","Corset Top",
        "High Waist Leggings","Zebra Print Leggings","Seamless Leggings","Floral Leggings","Thermal Leggings",
        "Women Slim Joggers","Women Track Joggers","Tie-Dye Joggers","Velvet Joggers",
        "Women Slim Trousers","Wide Leg Trousers",
        "High Waist Jeans","Mom Jeans","Ripped Skinny Jeans",
        "Floral Sundress","Bodycon Dress","Wrap Dress","Maxi Dress",
        "Kids Graphic Tee","Kids Plain Top","Kids Polo Shirt","Kids Striped Tee",
        "Kids Slim Trousers","Kids Cargo Trousers","Kids Jogger Trousers",
        "Kids Ankle Socks","Kids Knee Socks",
        "Kids Pullover Hoodie","Kids Zip Hoodie","Kids Oversized Hoodie",
        "Kids Slim Joggers","Kids Track Joggers",
        "Kids Casual Shorts","Kids Denim Shorts",
    ]
    placeholders = ','.join('?' * len(CATALOG_NAMES))
    c.execute(f'DELETE FROM products WHERE name IN ({placeholders})', CATALOG_NAMES)
    NEW_CATALOG = [
        # ── MEN T-SHIRTS ── (actual men wearing t-shirts)
        ("Classic White Tee","Premium 100% cotton comfort fit",15.99,"Men","T-Shirts","https://images.unsplash.com/photo-1521572163474-6864f9cf17ab?w=600&q=80",50),
        ("Polo Shirt","Classic Lacoste-style polo shirt",29.99,"Men","T-Shirts","https://images.unsplash.com/photo-1598033129183-c4f50c736f10?w=600&q=80",30),
        ("Striped T-Shirt","Bold horizontal stripe casual tee",18.99,"Men","T-Shirts","https://images.unsplash.com/photo-1562157873-818bc0726f68?w=600&q=80",40),
        ("V-Neck T-Shirt","Slim fit V-neck everyday tee",16.99,"Men","T-Shirts","https://images.unsplash.com/photo-1583743814966-8936f5b7be1a?w=600&q=80",45),
        ("Graphic Print Tee","Bold graphic streetwear tee",19.99,"Men","T-Shirts","https://images.unsplash.com/photo-1503341504253-dff4815485f1?w=600&q=80",35),
        # ── MEN JOGGERS ── (actual men in jogger pants)
        ("Mens Slim Joggers","Slim-fit tapered jogger pants",24.99,"Men","Joggers","https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",35),
        ("Mens Track Joggers","Sporty side-stripe track joggers",27.99,"Men","Joggers","https://images.unsplash.com/photo-1565084888279-aca607ecce0c?w=600&q=80",25),
        ("Fleece Joggers","Warm fleece-lined winter joggers",32.99,"Men","Joggers","https://images.unsplash.com/photo-1560243563-062bfc001d68?w=600&q=80",20),
        ("Cargo Jogger Pants","Multi-pocket casual cargo joggers",34.99,"Men","Joggers","https://images.unsplash.com/photo-1576566588028-4147f3842f27?w=600&q=80",18),
        # ── MEN TROUSERS ── (men in formal/chino trousers)
        ("Slim Fit Trousers","Sharp formal slim fit trousers",44.99,"Men","Trousers","https://images.unsplash.com/photo-1624378439575-d8705ad7ae80?w=600&q=80",25),
        ("Chino Trousers","Modern slim-fit chinos",39.99,"Men","Trousers","https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",30),
        ("Formal Black Trousers","Classic office-ready black trousers",54.99,"Men","Trousers","https://images.unsplash.com/photo-1594938298603-c8148c4b4f8e?w=600&q=80",22),
        ("Linen Trousers","Breathable summer linen trousers",42.99,"Men","Trousers","https://images.unsplash.com/photo-1602810316693-3667c854239a?w=600&q=80",18),
        # ── MEN BELTS ── (actual belt close-up shots)
        ("Louis Vuitton Style Belt","LV-pattern premium leather belt",45.99,"Men","Belts","https://images.unsplash.com/photo-1553062407-98eeb64c6a62?w=600&q=80",30),
        ("Gucci Style Belt","Double G gold-buckle leather belt",49.99,"Men","Belts","https://images.unsplash.com/photo-1624623278313-a930126a11c3?w=600&q=80",25),
        ("Plain Leather Belt","Classic everyday genuine leather belt",19.99,"Men","Belts","https://images.unsplash.com/photo-1590739293931-a7526b307e29?w=600&q=80",40),
        ("Woven Canvas Belt","Casual braided canvas belt",12.99,"Men","Belts","https://images.unsplash.com/photo-1590739293931-a7526b307e29?w=600&q=80",35),
        ("Reversible Leather Belt","2-in-1 black and brown reversible belt",24.99,"Men","Belts","https://images.unsplash.com/photo-1611560985923-5cf2f3481b3c?w=600&q=80",28),
        # ── MEN SOCKS ── (actual sock product shots)
        ("Mens Ankle Socks","Pack of 3 white cotton ankle socks",9.99,"Men","Socks","https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",60),
        ("Mens Crew Socks","Pack of 3 crew-length sport socks",10.99,"Men","Socks","https://images.unsplash.com/photo-1612178537253-bccd437b730e?w=600&q=80",55),
        ("Compression Socks","Athletic compression socks pack of 2",14.99,"Men","Socks","https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",40),
        # ── MEN JACKETS ── (men wearing jackets)
        ("Denim Jacket","Classic stonewash blue denim jacket",59.99,"Men","Jackets","https://images.unsplash.com/photo-1544022613-e87ca75a784a?w=600&q=80",20),
        ("Bomber Jacket","Trendy varsity bomber jacket",69.99,"Men","Jackets","https://images.unsplash.com/photo-1591047139829-d91aecb6caea?w=600&q=80",15),
        ("Windbreaker Jacket","Lightweight waterproof windbreaker",74.99,"Men","Jackets","https://images.unsplash.com/photo-1551488831-00ddcb6c6bd3?w=600&q=80",12),
        # ── MEN SHORTS ── (men in shorts)
        ("Mens Chino Shorts","Smart casual summer chino shorts",22.99,"Men","Shorts","https://images.unsplash.com/photo-1591195853828-11db59a44f43?w=600&q=80",25),
        ("Mens Sports Shorts","Breathable sports training shorts",18.99,"Men","Shorts","https://images.unsplash.com/photo-1562183241-b937e9d4f0d7?w=600&q=80",30),
        ("Denim Shorts","Relaxed fit frayed denim shorts",28.99,"Men","Shorts","https://images.unsplash.com/photo-1605518216938-7c31b7b14ad0?w=600&q=80",20),
        # ── WOMEN BLOUSES ── (women in blouses)
        ("Elegant Silk Blouse","Premium silk-touch formal blouse",29.99,"Women","Blouses","https://images.unsplash.com/photo-1485462537746-965f33f52f7d?w=600&q=80",35),
        ("Floral Print Blouse","Vibrant floral printed blouse",26.99,"Women","Blouses","https://images.unsplash.com/photo-1596755094514-f87e34085b2c?w=600&q=80",28),
        ("Chiffon Blouse","Lightweight layered chiffon blouse",32.99,"Women","Blouses","https://images.unsplash.com/photo-1525507119028-ed4c629a60a3?w=600&q=80",22),
        ("Off-Shoulder Blouse","Trendy off-shoulder ruffle blouse",34.99,"Women","Blouses","https://images.unsplash.com/photo-1509631179647-0177331693ae?w=600&q=80",18),
        # ── WOMEN SKIRTS ── (women in skirts)
        ("Mini Skirt","Trendy A-line mini skirt",28.99,"Women","Skirts","https://images.unsplash.com/photo-1583496661160-fb5218afa9a0?w=600&q=80",30),
        ("Midi Skirt","Flowy satin midi skirt",32.99,"Women","Skirts","https://images.unsplash.com/photo-1577900232427-18219b9166a0?w=600&q=80",28),
        ("Pleated Mini Skirt","Cute pleated school-style mini",24.99,"Women","Skirts","https://images.unsplash.com/photo-1562137369-1a1a0bc66744?w=600&q=80",25),
        ("Maxi Skirt","Bohemian floor-length maxi skirt",38.99,"Women","Skirts","https://images.unsplash.com/photo-1577900232427-18219b9166a0?w=600&q=80",15),
        # ── WOMEN TOPS ── (women in tops/crop tops)
        ("Crop Top","Ribbed stretch everyday crop top",18.99,"Women","Tops","https://images.unsplash.com/photo-1503342217505-b0a15ec3261c?w=600&q=80",40),
        ("Women Tank Top","Basic smooth stretch tank top",14.99,"Women","Tops","https://images.unsplash.com/photo-1503342217505-b0a15ec3261c?w=600&q=80",45),
        ("Puff Sleeve Top","Trendy puff-shoulder fashion top",22.99,"Women","Tops","https://images.unsplash.com/photo-1571513800374-df1bbe650e56?w=600&q=80",30),
        ("Corset Top","Structured boned corset fashion top",27.99,"Women","Tops","https://images.unsplash.com/photo-1516762689617-e1cffcef479d?w=600&q=80",20),
        # ── WOMEN LEGGINGS ── (women in leggings)
        ("High Waist Leggings","Squat-proof high-waist yoga leggings",27.99,"Women","Leggings","https://images.unsplash.com/photo-1506629082955-511b1aa562c8?w=600&q=80",35),
        ("Zebra Print Leggings","Bold zebra stripe pattern leggings",24.99,"Women","Leggings","https://images.unsplash.com/photo-1517130038641-a774d04afb3c?w=600&q=80",30),
        ("Seamless Leggings","No-seam buttery soft gym leggings",29.99,"Women","Leggings","https://images.unsplash.com/photo-1571731956672-f2b94d7dd0cb?w=600&q=80",28),
        ("Floral Leggings","Pretty floral printed stretch leggings",22.99,"Women","Leggings","https://images.unsplash.com/photo-1539109136881-3be0616acf4b?w=600&q=80",25),
        ("Thermal Leggings","Warm fleece-lined thermal leggings",34.99,"Women","Leggings","https://images.unsplash.com/photo-1512418490979-92798cec1380?w=600&q=80",20),
        # ── WOMEN JOGGERS ── (women in jogger pants)
        ("Women Slim Joggers","Tapered slim-fit everyday joggers",28.99,"Women","Joggers","https://images.unsplash.com/photo-1538805060514-97d9cc17730c?w=600&q=80",30),
        ("Women Track Joggers","Sports side-stripe jogger pants",32.99,"Women","Joggers","https://images.unsplash.com/photo-1548126032-079a0fb0099d?w=600&q=80",25),
        ("Tie-Dye Joggers","Trendy tie-dye relaxed joggers",26.99,"Women","Joggers","https://images.unsplash.com/photo-1565084888279-aca607ecce0c?w=600&q=80",20),
        ("Velvet Joggers","Luxurious velvet soft jogger pants",38.99,"Women","Joggers","https://images.unsplash.com/photo-1594938298603-c8148c4b4f8e?w=600&q=80",15),
        # ── WOMEN TROUSERS ── (women in trousers)
        ("Women Slim Trousers","Smart office-ready slim trousers",42.99,"Women","Trousers","https://images.unsplash.com/photo-1551854838-212c9a5273dd?w=600&q=80",22),
        ("Wide Leg Trousers","Breezy wide-leg fashion trousers",44.99,"Women","Trousers","https://images.unsplash.com/photo-1594938374182-a57369de0a9a?w=600&q=80",18),
        # ── WOMEN JEANS ── (women in jeans)
        ("High Waist Jeans","Classic high-waist skinny jeans",49.99,"Women","Jeans","https://images.unsplash.com/photo-1541099649105-f69ad21f3246?w=600&q=80",20),
        ("Mom Jeans","Relaxed 90s-style mom jeans",44.99,"Women","Jeans","https://images.unsplash.com/photo-1604176354204-9268737828e4?w=600&q=80",18),
        ("Ripped Skinny Jeans","Trendy ripped knee skinny jeans",52.99,"Women","Jeans","https://images.unsplash.com/photo-1588099768531-a72d4a198538?w=600&q=80",15),
        # ── WOMEN DRESSES ── (women in dresses)
        ("Floral Sundress","Light breezy floral summer dress",34.99,"Women","Dresses","https://images.unsplash.com/photo-1572804013309-59a88b7e92f1?w=600&q=80",25),
        ("Bodycon Dress","Figure-hugging stretch bodycon dress",38.99,"Women","Dresses","https://images.unsplash.com/photo-1595777457583-95e059d581b8?w=600&q=80",20),
        ("Wrap Dress","Classic V-neck wrap-style dress",42.99,"Women","Dresses","https://images.unsplash.com/photo-1566174053879-31528523f8ae?w=600&q=80",18),
        ("Maxi Dress","Elegant floor-length evening maxi dress",54.99,"Women","Dresses","https://images.unsplash.com/photo-1496747611176-843222e1e57c?w=600&q=80",12),
        # ── KIDS TOPS ── (kids in tops)
        ("Kids Graphic Tee","Fun dinosaur graphic kids t-shirt",12.99,"Kids","Tops","https://images.unsplash.com/photo-1519238263530-99bdd11df2ea?w=600&q=80",40),
        ("Kids Plain Top","Soft 100% cotton everyday top",10.99,"Kids","Tops","https://images.unsplash.com/photo-1522771930-78848d9293e8?w=600&q=80",45),
        ("Kids Polo Shirt","Smart kids collar polo shirt",15.99,"Kids","Tops","https://images.unsplash.com/photo-1618354691438-25bc04584c23?w=600&q=80",30),
        ("Kids Striped Tee","Colourful striped cotton tee",11.99,"Kids","Tops","https://images.unsplash.com/photo-1471286174890-9c112ffca5b4?w=600&q=80",35),
        # ── KIDS TROUSERS ──
        ("Kids Slim Trousers","Durable everyday slim trousers",17.99,"Kids","Trousers","https://images.unsplash.com/photo-1503944583220-79d8926ad5e2?w=600&q=80",35),
        ("Kids Cargo Trousers","Multi-pocket cargo trousers",19.99,"Kids","Trousers","https://images.unsplash.com/photo-1519403110078-cc04f3ebb5b1?w=600&q=80",25),
        ("Kids Jogger Trousers","Comfy elasticated jogger trousers",16.99,"Kids","Trousers","https://images.unsplash.com/photo-1560243563-062bfc001d68?w=600&q=80",28),
        # ── KIDS SOCKS ──
        ("Kids Ankle Socks","Pack of 5 fun colourful ankle socks",7.99,"Kids","Socks","https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",60),
        ("Kids Knee Socks","Pack of 3 patterned knee-high socks",8.99,"Kids","Socks","https://images.unsplash.com/photo-1612178537253-bccd437b730e?w=600&q=80",50),
        # ── KIDS HOODIES ── (kids in hoodies)
        ("Kids Pullover Hoodie","Warm cosy pullover kids hoodie",24.99,"Kids","Hoodies","https://images.unsplash.com/photo-1620799140408-edc6dcb6d633?w=600&q=80",25),
        ("Kids Zip Hoodie","Easy zip-up fleece kids hoodie",26.99,"Kids","Hoodies","https://images.unsplash.com/photo-1609188076864-c35269136b09?w=600&q=80",20),
        ("Kids Oversized Hoodie","Oversized cosy fit hoodie",28.99,"Kids","Hoodies","https://images.unsplash.com/photo-1556821840-3a63f15732ce?w=600&q=80",15),
        # ── KIDS JOGGERS ──
        ("Kids Slim Joggers","Comfy slim-fit everyday joggers",19.99,"Kids","Joggers","https://images.unsplash.com/photo-1519457431-44ccd64a579b?w=600&q=80",30),
        ("Kids Track Joggers","Sport stripe kids joggers",21.99,"Kids","Joggers","https://images.unsplash.com/photo-1491553895911-0055eca6402d?w=600&q=80",25),
        # ── KIDS SHORTS ──
        ("Kids Casual Shorts","Lightweight summer casual shorts",13.99,"Kids","Shorts","https://images.unsplash.com/photo-1591195853828-11db59a44f43?w=600&q=80",30),
        ("Kids Denim Shorts","Classic denim cut-off shorts",15.99,"Kids","Shorts","https://images.unsplash.com/photo-1542272604-787c3835535d?w=600&q=80",22),
    ]
    from datetime import datetime as _dt
    now = _dt.now().strftime('%Y-%m-%d')
    c.executemany('INSERT INTO products (name, description, price, category, type, image, stock, created_at) VALUES (?,?,?,?,?,?,?,?)',
                  [(s[0],s[1],s[2],s[3],s[4],s[5],s[6],now) for s in NEW_CATALOG])
    if DATABASE_URL:
        c.execute("INSERT INTO meta (key,value) VALUES ('catalog_version',%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (CATALOG_VERSION,))
    else:
        c.execute("INSERT OR REPLACE INTO meta (key,value) VALUES ('catalog_version',?)", (CATALOG_VERSION,))
    conn.commit()
    conn.close()

try:
    migrate_reseed_products()
except Exception as e:
    print(f"Skipped migrate_reseed_products(): {e}")

def cleanup_wishlist_duplicates():
    """Remove duplicate wishlist entries keeping only the latest per user+product."""
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('''DELETE FROM wishlist WHERE id NOT IN (
            SELECT MAX(id) FROM wishlist GROUP BY user_email, product_id
        )''')
        conn.commit()
    except:
        pass
    conn.close()

try:
    cleanup_wishlist_duplicates()
except Exception as e:
    print(f"Skipped cleanup_wishlist_duplicates(): {e}")

def patch_floral_tubes_image():
    """Set correct Unsplash image for Floral Tubes products."""
    FLORAL_URL = "https://images.unsplash.com/photo-1596755094514-f87e34085b2c?w=600&q=80"
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute("UPDATE products SET image=? WHERE LOWER(name) LIKE '%floral tube%'", (FLORAL_URL,))
    conn.commit()
    conn.close()

try:
    patch_floral_tubes_image()
except Exception as e:
    print(f"Skipped patch_floral_tubes_image(): {e}")

def patch_wrong_images():
    """Directly fix known wrong product images in the DB."""
    FIXES = {
        "Mens Slim Joggers":      "https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80",
        "Formal Black Trousers":  "https://images.unsplash.com/photo-1594938298603-c8148c4b4f8e?w=600&q=80",
        "Cargo Jogger Pants":     "https://images.unsplash.com/photo-1576566588028-4147f3842f27?w=600&q=80",
        "Louis Vuitton Style Belt":"https://images.unsplash.com/photo-1553062407-98eeb64c6a62?w=600&q=80",
        "Gucci Style Belt":       "https://images.unsplash.com/photo-1624623278313-a930126a11c3?w=600&q=80",
        "Plain Leather Belt":     "https://images.unsplash.com/photo-1590739293931-a7526b307e29?w=600&q=80",
        "Compression Socks":      "https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80",
        "Crop Top":               "https://images.unsplash.com/photo-1503342217505-b0a15ec3261c?w=600&q=80",
        "Maxi Skirt":             "https://images.unsplash.com/photo-1577900232427-18219b9166a0?w=600&q=80",
    }
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    for name, url in FIXES.items():
        c.execute("UPDATE products SET image=? WHERE name=?", (url, name))
    conn.commit()
    conn.close()

try:
    patch_wrong_images()
except Exception as e:
    print(f"Skipped patch_wrong_images(): {e}")

def get_user(email):
    conn = sqlite3.connect(USERS_DB)
    c = conn.cursor()
    c.execute('SELECT name, email, profile_picture, verified, registered_at FROM users WHERE email = ?', (email,))
    result = c.fetchone()
    conn.close()
    if result:
        return {'name': result[0], 'email': result[1], 'profile_picture': result[2], 'verified': result[3], 'registered_at': result[4] or 'N/A'}
    return None


def push_notification(user_email, notif_type, title, message):
    try:
        conn = sqlite3.connect(STORE_DB)
        c = conn.cursor()
        c.execute("INSERT INTO notifications (user_email, type, title, message, created_at) VALUES (?,?,?,?,?)",
                  (user_email, notif_type, title, message, datetime.now().strftime("%Y-%m-%d %H:%M")))
        conn.commit(); conn.close()
    except Exception as e:
        print(f"Notification error: {e}")

def push_notification_all(notif_type, title, message):
    try:
        uconn = sqlite3.connect(USERS_DB)
        uc = uconn.cursor()
        uc.execute("SELECT email FROM users")
        emails = [r[0] for r in uc.fetchall()]
        uconn.close()
        conn = sqlite3.connect(STORE_DB)
        c = conn.cursor()
        for email in emails:
            c.execute("INSERT INTO notifications (user_email, type, title, message, created_at) VALUES (?,?,?,?,?)",
                      (email, notif_type, title, message, datetime.now().strftime("%Y-%m-%d %H:%M")))
        conn.commit(); conn.close()
    except Exception as e:
        print(f"Broadcast notification error: {e}")

def get_products(category=None, search=None, ptype=None):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    if ptype:
        c.execute('SELECT * FROM products WHERE type = ?', (ptype,))
    elif category and category != 'All':
        c.execute('SELECT * FROM products WHERE category = ?', (category,))
    elif search:
        # Search name, description, type AND category so e.g. 'hoodie' finds 'Gamer Girl' if its type is Hoodies
        c.execute('SELECT * FROM products WHERE name LIKE ? OR description LIKE ? OR type LIKE ? OR category LIKE ?',
                  (f'%{search}%', f'%{search}%', f'%{search}%', f'%{search}%'))
    else:
        c.execute('SELECT * FROM products')
    rows = c.fetchall()
    conn.close()
    products = []
    for r in rows:
        name = r[1]
        ptype = r[5] if len(r) > 5 else ''
        category = r[4]
        db_image = r[6] if len(r) > 6 else None
        # Use DB image if uploaded, else use Unsplash URL
        image = db_image if db_image else get_product_image(name, ptype, category)
        products.append({'id': r[0], 'name': name, 'description': r[2], 'price': r[3], 'category': category, 'type': ptype, 'image': image, 'stock': r[7] if len(r) > 7 else 0})
    return products

def group_products(products):
    """Merge products with the same name into one card with variants."""
    groups = {}
    order = []
    for p in products:
        key = p['name'].strip().lower()
        if key not in groups:
            groups[key] = {
                'id': p['id'],
                'name': p['name'],
                'description': p['description'],
                'category': p['category'],
                'type': p['type'],
                'image': p['image'],
                'price': p['price'],
                'stock': p['stock'],
                'variant_count': 1,
                'variants': [p],
                'all_out_of_stock': p['stock'] == 0,
            }
            order.append(key)
        else:
            groups[key]['variants'].append(p)
            groups[key]['variant_count'] += 1
            # Use lowest price
            if p['price'] < groups[key]['price']:
                groups[key]['price'] = p['price']
            # Sum stock
            groups[key]['stock'] += p['stock']
        # Mark if every variant is out of stock
        groups[key]['all_out_of_stock'] = groups[key]['stock'] == 0

    # After grouping, pick the BEST image for each card:
    # Priority: 1) http URL  2) base64 upload  3) empty
    for key in order:
        g = groups[key]
        best_image = ''
        for v in g['variants']:
            img = v.get('image', '')
            if not img:
                continue
            if img.startswith('http'):
                best_image = img  # URL is best — use it and stop
                break
            if not best_image:
                best_image = img  # take first non-empty as fallback
        g['image'] = best_image

    return [groups[k] for k in order]

def get_types_for_category(category):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT DISTINCT type FROM products WHERE category = ?', (category,))
    rows = c.fetchall()
    conn.close()
    return [r[0] for r in rows]

def get_product(pid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT * FROM products WHERE id = ?', (pid,))
    r = c.fetchone()
    conn.close()
    if r:
        db_image = r[6] if len(r) > 6 else None
        ptype = r[5] if len(r) > 5 else ''
        image = db_image if db_image else get_product_image(r[1], ptype, r[4])
        return {'id': r[0], 'name': r[1], 'description': r[2], 'price': r[3],
                'category': r[4], 'type': ptype, 'image': image,
                'stock': r[7] if len(r) > 7 else 0}
    return None

STORE_STYLE = '''
@import url('https://fonts.googleapis.com/css2?family=Playfair+Display:wght@700;900&family=DM+Sans:wght@300;400;500;600&display=swap');
* { margin: 0; padding: 0; box-sizing: border-box; }
:root {
    --black: #0a0a0a;
    --white: #fafafa;
    --gold: #c9a84c;
    --gold-light: #e8c97a;
    --gray: #888;
    --light: #f5f5f0;
}
body { font-family: 'DM Sans', sans-serif; background: var(--white); color: var(--black); }
a { text-decoration: none; color: inherit; }

/* PROMO BANNER */
.promo-banner {
    background: var(--gold); color: var(--black);
    text-align: center; padding: 10px 40px;
    font-size: 13px; font-weight: 700; letter-spacing: 0.5px;
    position: relative; z-index: 101;
    display: flex; align-items: center; justify-content: center; gap: 12px;
}
.promo-banner a { color: var(--black); text-decoration: underline; font-weight: 800; }
.promo-close {
    position: absolute; right: 16px; top: 50%; transform: translateY(-50%);
    background: none; border: none; font-size: 18px; cursor: pointer;
    color: var(--black); line-height: 1; padding: 0 4px;
}
@media(max-width:768px){ .promo-banner { font-size: 11px; padding: 8px 36px 8px 12px; } }

/* NAV */
nav {
    position: sticky; top: 0; z-index: 100;
    background: var(--black); padding: 0 40px;
    display: flex; align-items: center; justify-content: space-between;
    height: 70px; border-bottom: 1px solid #222;
}
.nav-logo { font-family: 'Playfair Display', serif; font-size: 22px; color: var(--gold); letter-spacing: 2px; }
.nav-links { display: flex; gap: 32px; align-items: center; }
.nav-links a { color: #ccc; font-size: 14px; font-weight: 500; letter-spacing: 0.5px; transition: color 0.2s; }
.nav-links a:hover { color: var(--gold); }
.nav-links a.active { color: var(--gold); }
.cart-btn {
    background: var(--gold); color: var(--black); border: none;
    padding: 8px 20px; border-radius: 4px; font-weight: 600;
    font-size: 13px; cursor: pointer; font-family: 'DM Sans', sans-serif;
    letter-spacing: 0.5px; transition: background 0.2s;
}
.cart-btn:hover { background: var(--gold-light); }
/* ── Notification Bell ── */
.notif-bell-wrap { position: relative; }
.notif-bell-btn { background: none; border: none; cursor: pointer; font-size: 22px; padding: 4px 8px; position: relative; display: flex; align-items: center; }
.notif-badge { position: absolute; top: 0; right: 2px; background: #e74c3c; color: white; border-radius: 50%; width: 17px; height: 17px; font-size: 10px; font-weight: 800; display: flex; align-items: center; justify-content: center; display: none; }
/* Full-screen notification panel */
.notif-panel { position: fixed; inset: 0; background: #fff; z-index: 2000; display: none; flex-direction: column; overflow: hidden; }
.notif-panel.open { display: flex; }
.notif-panel-topbar { display: flex; align-items: center; gap: 14px; padding: 16px 20px; border-bottom: 2px solid #f0f0f0; background: #fff; position: sticky; top: 0; z-index: 10; }
.notif-back-btn { display: flex; align-items: center; gap: 7px; background: #111; color: #fff; border: none; border-radius: 8px; padding: 9px 18px; font-size: 14px; font-weight: 700; cursor: pointer; letter-spacing: 0.3px; transition: background 0.15s; }
.notif-back-btn:hover { background: #333; }
.notif-panel-title { font-weight: 800; font-size: 18px; color: #111; flex: 1; }
.notif-mark-all { font-size: 12px; color: var(--gold); cursor: pointer; background: none; border: none; font-weight: 700; }
.notif-panel-body { flex: 1; overflow-y: auto; padding: 0; }
.notif-item { padding: 16px 20px; border-bottom: 1px solid #f5f5f5; cursor: pointer; transition: background 0.15s; display: flex; gap: 14px; align-items: flex-start; }
.notif-item:hover { background: #fafafa; }
.notif-item.unread { background: #fffbf0; border-left: 4px solid var(--gold); }
.notif-item.unread:hover { background: #fff8e6; }
.notif-icon { font-size: 26px; flex-shrink: 0; margin-top: 2px; }
.notif-body { flex: 1; min-width: 0; }
.notif-title { font-size: 14px; font-weight: 700; color: #111; margin-bottom: 3px; }
.notif-msg { font-size: 13px; color: #555; line-height: 1.5; }
.notif-time { font-size: 11px; color: #aaa; margin-top: 5px; }
.notif-empty { padding: 60px 20px; text-align: center; color: #aaa; font-size: 15px; }
.notif-panel-footer { padding: 14px 20px; border-top: 1px solid #f0f0f0; text-align: center; background: #fafafa; }
.notif-clear-btn { font-size: 13px; color: #aaa; cursor: pointer; background: none; border: none; }
.cart-count {
    background: #e74c3c; color: white; border-radius: 50%;
    width: 18px; height: 18px; font-size: 11px; font-weight: 700;
    display: inline-flex; align-items: center; justify-content: center;
    margin-left: 6px;
}

/* HERO */
.hero {
    background: var(--black);
    padding: 100px 40px;
    text-align: center;
    position: relative;
    overflow: hidden;
}
.hero-slideshow {
    position: absolute; inset: 0;
    pointer-events: none;
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    grid-template-rows: repeat(2, 1fr);
    gap: 4px;
}
.hero-tile {
    position: relative;
    overflow: hidden;
    background: #111;
}
.hero-tile-img {
    position: absolute; inset: 0;
    background-size: cover;
    background-position: center;
    filter: brightness(0.52) saturate(0.85);
    transform: translateY(100%);
    transition: transform 0.9s cubic-bezier(0.77,0,0.175,1);
}
.hero-tile-img.visible {
    transform: translateY(0);
}
.hero-tile-img.exit {
    transform: translateY(-100%);
}
.hero::before {
    content: '';
    position: absolute; inset: 0; z-index: 2;
    background: radial-gradient(ellipse 65% 75% at 50% 50%, rgba(10,10,10,0.2) 0%, rgba(10,10,10,0.85) 100%);
}
.hero-content { position: relative; z-index: 3; }
.hero h1 {
    font-family: 'Playfair Display', serif;
    font-size: clamp(48px, 8vw, 96px);
    color: var(--white);
    line-height: 1;
    margin-bottom: 16px;
}
.hero h1 span { color: var(--gold); }
.hero p { color: #888; font-size: 16px; margin-bottom: 40px; letter-spacing: 1px; text-transform: uppercase; }
.hero-btns { display: flex; gap: 16px; justify-content: center; flex-wrap: wrap; }
.btn-gold {
    background: var(--gold); color: var(--black);
    padding: 14px 36px; border-radius: 4px; font-weight: 700;
    font-size: 14px; letter-spacing: 1px; text-transform: uppercase;
    transition: all 0.2s; border: none; cursor: pointer;
    font-family: 'DM Sans', sans-serif;
}
.btn-gold:hover { background: var(--gold-light); transform: translateY(-2px); }
.btn-outline {
    background: transparent; color: var(--white);
    padding: 14px 36px; border-radius: 4px; font-weight: 600;
    font-size: 14px; letter-spacing: 1px; text-transform: uppercase;
    border: 1px solid #444; transition: all 0.2s; cursor: pointer;
    font-family: 'DM Sans', sans-serif;
}
.btn-outline:hover { border-color: var(--gold); color: var(--gold); }

/* CATEGORIES */
.categories { padding: 60px 40px; background: var(--light); }
.section-title {
    font-family: 'Playfair Display', serif;
    font-size: 32px; margin-bottom: 32px; text-align: center;
}
.section-title span { color: var(--gold); }
.cat-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 20px; max-width: 900px; margin: 0 auto; }
.cat-card {
    background: var(--black); border-radius: 8px; padding: 40px 20px;
    text-align: center; cursor: pointer; transition: all 0.3s;
    border: 1px solid #222;
}
.cat-card:hover { border-color: var(--gold); transform: translateY(-4px); }
.cat-card .icon { font-size: 40px; margin-bottom: 12px; }
.cat-card h3 { color: var(--white); font-size: 18px; font-weight: 600; }
.cat-card p { color: var(--gray); font-size: 13px; margin-top: 4px; }

/* PRODUCTS */
.products-section { padding: 60px 40px; }
.filters {
    display: flex; gap: 12px; margin-bottom: 40px;
    flex-wrap: wrap; align-items: center; justify-content: center;
}
.filter-btn {
    padding: 8px 24px; border-radius: 40px; border: 1.5px solid #ddd;
    background: white; cursor: pointer; font-size: 13px; font-weight: 500;
    font-family: 'DM Sans', sans-serif; transition: all 0.2s;
}
.filter-btn:hover, .filter-btn.active { background: var(--black); color: white; border-color: var(--black); }
.search-input {
    padding: 8px 20px; border-radius: 40px; border: 1.5px solid #ddd;
    font-size: 13px; font-family: 'DM Sans', sans-serif; outline: none;
    width: 220px; transition: border-color 0.2s;
}
.search-input:focus { border-color: var(--gold); }
.products-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 28px; }
.product-card {
    background: white; border-radius: 8px; overflow: hidden;
    border: 1px solid #eee; transition: all 0.3s; cursor: pointer;
}
.product-card:hover { transform: translateY(-6px); box-shadow: 0 20px 40px rgba(0,0,0,0.1); border-color: #ddd; }

/* SEARCH & FILTER BAR */
.search-filter-bar { background:white; border-bottom:1px solid #eee; padding:16px 40px; display:flex; gap:12px; align-items:center; flex-wrap:wrap; position:sticky; top:70px; z-index:90; box-shadow:0 2px 8px rgba(0,0,0,0.05); }
.search-suggestions {
    position:absolute; top:calc(100% + 6px); left:0; right:0;
    background:white; border:1.5px solid #e0e0e0; border-radius:12px;
    box-shadow:0 8px 30px rgba(0,0,0,0.12); z-index:999;
    max-height:320px; overflow-y:auto; display:none;
}
.search-suggestion-item {
    display:flex; align-items:center; gap:12px; padding:10px 16px;
    cursor:pointer; transition:background 0.15s; border-bottom:1px solid #f5f5f5;
}
.search-suggestion-item:hover { background:#f9f6ee; }
.search-suggestion-item:last-child { border-bottom:none; }
.ssi-img { width:40px; height:40px; border-radius:6px; object-fit:cover; background:#f5f5f0; display:flex; align-items:center; justify-content:center; font-size:20px; flex-shrink:0; overflow:hidden; }
.ssi-img img { width:100%; height:100%; object-fit:cover; }
.ssi-name { font-size:13px; font-weight:600; color:#0a0a0a; }
.ssi-meta { font-size:11px; color:#888; margin-top:2px; }
.sfb-input { flex:1; min-width:200px; padding:10px 18px 10px 40px; border:1.5px solid #e0e0e0; border-radius:40px; font-size:14px; font-family:'DM Sans',sans-serif; outline:none; background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' fill='%23888' viewBox='0 0 16 16'%3E%3Cpath d='M11.742 10.344a6.5 6.5 0 1 0-1.397 1.398h-.001c.03.04.062.078.098.115l3.85 3.85a1 1 0 0 0 1.415-1.414l-3.85-3.85a1.007 1.007 0 0 0-.115-.099zm-5.44 1.151a5.5 5.5 0 1 1 0-11 5.5 5.5 0 0 1 0 11z'/%3E%3C/svg%3E") no-repeat 14px center; transition:border-color 0.2s; }
.sfb-input:focus { border-color:var(--gold); }
.sfb-select { padding:10px 14px; border:1.5px solid #e0e0e0; border-radius:40px; font-size:13px; font-family:'DM Sans',sans-serif; outline:none; cursor:pointer; background:white; transition:border-color 0.2s; }
.sfb-select:focus { border-color:var(--gold); }
.sfb-btn { padding:10px 20px; border-radius:40px; border:1.5px solid #e0e0e0; background:white; font-size:13px; font-weight:600; font-family:'DM Sans',sans-serif; cursor:pointer; transition:all 0.2s; white-space:nowrap; }
.sfb-btn:hover, .sfb-btn.active { background:var(--black); color:white; border-color:var(--black); }
.sfb-clear { padding:10px 16px; border-radius:40px; border:none; background:#fee2e2; color:#dc2626; font-size:13px; font-weight:600; font-family:'DM Sans',sans-serif; cursor:pointer; display:none; }
.results-count { font-size:13px; color:var(--gray); padding:0 40px 12px; }

/* WISHLIST */
.wish-btn { position:absolute; top:10px; right:10px; background:white; border:none; border-radius:50%; width:34px; height:34px; font-size:16px; cursor:pointer; display:flex; align-items:center; justify-content:center; box-shadow:0 2px 8px rgba(0,0,0,0.15); transition:all 0.2s; z-index:2; }
.wish-btn:hover { transform:scale(1.1); }

/* STARS */
.stars { color:#f59e0b; font-size:14px; letter-spacing:1px; }
.stars-empty { color:#ddd; }
.review-count { font-size:12px; color:var(--gray); margin-left:4px; }

/* TRACKING */
.track-steps { display:flex; align-items:flex-start; gap:0; margin:28px 0; position:relative; }
.track-steps::before { content:''; position:absolute; top:20px; left:20px; right:20px; height:2px; background:#eee; z-index:0; }
.track-step { flex:1; display:flex; flex-direction:column; align-items:center; gap:8px; position:relative; z-index:1; }
.track-dot { width:40px; height:40px; border-radius:50%; border:3px solid #eee; background:white; display:flex; align-items:center; justify-content:center; font-size:18px; transition:all 0.3s; }
.track-dot.done { background:var(--gold); border-color:var(--gold); }
.track-dot.active { background:var(--black); border-color:var(--black); animation:pulse 1.5s infinite; }
.track-label { font-size:11px; font-weight:600; text-align:center; color:var(--gray); text-transform:uppercase; letter-spacing:0.3px; }
.track-label.done, .track-label.active { color:var(--black); }
@keyframes pulse { 0%,100%{box-shadow:0 0 0 0 rgba(201,168,76,0.4)} 50%{box-shadow:0 0 0 8px rgba(201,168,76,0)} }

/* WHATSAPP BUTTON */
.wa-btn { position:fixed; bottom:28px; right:28px; width:58px; height:58px; background:#25D366; border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:28px; box-shadow:0 4px 20px rgba(37,211,102,0.5); cursor:pointer; z-index:150; transition:all 0.3s; text-decoration:none; }
.wa-btn:hover { transform:scale(1.1); box-shadow:0 6px 28px rgba(37,211,102,0.7); }
.wa-tooltip { position:absolute; right:68px; background:#0a0a0a; color:white; padding:8px 14px; border-radius:20px; font-size:13px; font-weight:600; white-space:nowrap; opacity:0; pointer-events:none; transition:opacity 0.2s; font-family:'DM Sans',sans-serif; }
.wa-btn:hover .wa-tooltip { opacity:1; }

/* RECENTLY VIEWED */
.recently-viewed { padding:40px; border-top:1px solid #eee; background:var(--light); }
.rv-grid { display:flex; gap:16px; overflow-x:auto; padding-bottom:8px; }
.rv-grid::-webkit-scrollbar { height:4px; } 
.rv-grid::-webkit-scrollbar-thumb { background:var(--gold); border-radius:2px; }
.rv-card { min-width:160px; max-width:160px; background:white; border-radius:8px; overflow:hidden; border:1px solid #eee; cursor:pointer; transition:all 0.2s; flex-shrink:0; }
.rv-card:hover { transform:translateY(-3px); box-shadow:0 8px 20px rgba(0,0,0,0.1); }
.rv-img { height:140px; background:var(--light); overflow:hidden; display:flex; align-items:center; justify-content:center; font-size:40px; }
.rv-img img { width:100%; height:100%; object-fit:cover; }
.rv-info { padding:10px; }
.rv-name { font-size:12px; font-weight:600; margin-bottom:4px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.rv-price { font-size:13px; font-weight:700; color:var(--gold); }

/* LOW STOCK BADGE */
.low-stock-badge { background:#fef9c3; color:#854d0e; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:700; }
.out-stock-badge { background:#fee2e2; color:#dc2626; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:700; }
.product-img {
    height: 280px; background: var(--light);
    display: flex; align-items: center; justify-content: center;
    font-size: 80px; position: relative; overflow: hidden;
}
.product-img img { width: 100%; height: 100%; object-fit: cover; }
.product-category {
    position: absolute; top: 12px; left: 12px;
    background: var(--black); color: var(--gold);
    padding: 3px 10px; border-radius: 20px; font-size: 11px; font-weight: 600;
    text-transform: uppercase; letter-spacing: 0.5px;
}
.product-info { padding: 16px; }
.product-name { font-size: 15px; font-weight: 600; margin-bottom: 4px; }
.product-desc { font-size: 13px; color: var(--gray); margin-bottom: 12px; }
.product-footer { display: flex; justify-content: space-between; align-items: center; }
.product-price { font-size: 18px; font-weight: 700; color: var(--black); }
.add-to-cart {
    background: var(--black); color: white; border: none;
    padding: 8px 16px; border-radius: 4px; font-size: 12px;
    font-weight: 600; cursor: pointer; font-family: 'DM Sans', sans-serif;
    letter-spacing: 0.5px; transition: background 0.2s;
}
.add-to-cart:hover { background: var(--gold); color: var(--black); }

/* CART SIDEBAR */
.cart-overlay {
    position: fixed; inset: 0; background: rgba(0,0,0,0.5);
    z-index: 200; display: none;
}
.cart-overlay.open { display: block; }
.cart-sidebar {
    position: fixed; right: -420px; top: 0; bottom: 0;
    width: 420px; background: white; z-index: 201;
    transition: right 0.3s ease; display: flex; flex-direction: column;
    box-shadow: -10px 0 40px rgba(0,0,0,0.2);
}
.cart-sidebar.open { right: 0; }
.cart-header {
    padding: 24px; border-bottom: 1px solid #eee;
    display: flex; justify-content: space-between; align-items: center;
}
.cart-header h2 { font-family: 'Playfair Display', serif; font-size: 22px; }
.cart-close { background: none; border: none; font-size: 24px; cursor: pointer; color: #888; }
.cart-items { flex: 1; overflow-y: auto; padding: 20px; }
.cart-item {
    display: flex; gap: 16px; padding: 16px 0;
    border-bottom: 1px solid #f0f0f0; align-items: center;
}
.cart-item-img {
    width: 70px; height: 70px; background: var(--light);
    border-radius: 6px; display: flex; align-items: center;
    justify-content: center; font-size: 32px; flex-shrink: 0;
}
.cart-item-info { flex: 1; }
.cart-item-name { font-weight: 600; font-size: 14px; margin-bottom: 4px; }
.cart-item-price { color: var(--gold); font-weight: 700; font-size: 15px; }
.cart-item-qty { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
.qty-btn {
    width: 26px; height: 26px; border-radius: 50%; border: 1.5px solid #ddd;
    background: white; cursor: pointer; font-size: 16px; font-weight: 600;
    display: flex; align-items: center; justify-content: center;
    transition: all 0.2s;
}
.qty-btn:hover { background: var(--black); color: white; border-color: var(--black); }
.remove-btn { color: #e74c3c; cursor: pointer; font-size: 18px; margin-left: auto; }
.cart-footer { padding: 24px; border-top: 1px solid #eee; }
.cart-total { display: flex; justify-content: space-between; margin-bottom: 20px; font-size: 18px; font-weight: 700; }
.checkout-btn {
    width: 100%; background: var(--black); color: white;
    border: none; padding: 16px; border-radius: 6px; font-size: 15px;
    font-weight: 700; cursor: pointer; font-family: 'DM Sans', sans-serif;
    letter-spacing: 1px; text-transform: uppercase; transition: background 0.2s;
}
.checkout-btn:hover { background: var(--gold); color: var(--black); }
.empty-cart { text-align: center; padding: 60px 20px; color: var(--gray); }
.empty-cart .icon { font-size: 60px; margin-bottom: 16px; }

/* FLASH */
.flash-msg {
    padding: 14px 24px; text-align: center; font-size: 14px; font-weight: 500;
}
.flash-msg.success { background: #d4edda; color: #155724; }
.flash-msg.error { background: #f8d7da; color: #721c24; }

/* FOOTER */
footer {
    background: var(--black); color: #666; text-align: center;
    padding: 40px; font-size: 13px; margin-top: 60px;
}
footer span { color: var(--gold); }

/* ADMIN */
.admin-wrap { max-width: 1100px; margin: 40px auto; padding: 0 24px; }
.admin-topbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 32px; }
.admin-topbar h1 { font-family: 'Playfair Display', serif; font-size: 28px; }
.admin-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 20px; margin-bottom: 40px; }
.admin-stat { background: var(--black); color: white; padding: 24px; border-radius: 8px; }
.admin-stat .num { font-size: 36px; font-weight: 700; color: var(--gold); }
.admin-stat .lbl { font-size: 13px; color: #888; margin-top: 4px; }
table { width: 100%; border-collapse: collapse; }
th { background: var(--black); color: var(--gold); padding: 12px 16px; text-align: left; font-size: 12px; text-transform: uppercase; letter-spacing: 0.5px; }
td { padding: 12px 16px; border-bottom: 1px solid #eee; font-size: 14px; }
tr:hover td { background: #fafafa; }
.badge { padding: 3px 10px; border-radius: 20px; font-size: 12px; font-weight: 600; }
.badge-men { background: #dbeafe; color: #1e40af; }
.badge-women { background: #fce7f3; color: #9d174d; }
.badge-kids { background: #dcfce7; color: #166534; }
.btn-sm { padding: 6px 14px; border-radius: 4px; font-size: 12px; font-weight: 600; border: none; cursor: pointer; font-family: 'DM Sans', sans-serif; }
.btn-danger { background: #fee2e2; color: #dc2626; }
.btn-edit { background: #fef9c3; color: #854d0e; margin-right: 6px; }
.form-card { background: white; border: 1px solid #eee; border-radius: 8px; padding: 28px; margin-bottom: 32px; }
.form-card h2 { font-family: 'Playfair Display', serif; font-size: 22px; margin-bottom: 20px; }
.form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.form-group { margin-bottom: 16px; }
.form-group label { display: block; font-size: 13px; font-weight: 600; margin-bottom: 6px; color: #444; }
.form-group input, .form-group select, .form-group textarea {
    width: 100%; padding: 10px 14px; border: 1.5px solid #e0e0e0;
    border-radius: 6px; font-size: 14px; font-family: 'DM Sans', sans-serif;
    outline: none; transition: border-color 0.2s;
}
.form-group input:focus, .form-group select:focus, .form-group textarea:focus { border-color: var(--gold); }

/* ── MOBILE RESPONSIVE ── */
.hamburger { display:none; flex-direction:column; gap:5px; background:none; border:none; cursor:pointer; padding:4px; }
.hamburger span { display:block; width:24px; height:2px; background:var(--gold); border-radius:2px; transition:all 0.3s; }

@media (max-width: 768px) {
    nav { padding: 0 16px; position: relative; }
    .nav-links {
        display: none; flex-direction: column; gap: 0;
        position: fixed; top: 70px; left: 0; right: 0;
        background: var(--black); border-top: 1px solid #222;
        z-index: 999; padding: 8px 0;
        max-height: calc(100vh - 70px); overflow-y: auto;
    }
    .nav-links.open { display: flex; }
    .nav-links a { padding: 12px 20px; font-size: 15px; border-bottom: 1px solid #1a1a1a; }
    .hamburger { display: flex; }
    .cart-btn { padding: 7px 12px; font-size: 12px; }

    .hero { padding: 60px 16px; }
    .hero h1 { font-size: 48px; }

    .categories { padding: 40px 16px; }
    .cat-grid { grid-template-columns: repeat(3, 1fr); gap: 10px; }
    .cat-card { padding: 20px 8px; }
    .cat-card .icon { font-size: 28px; margin-bottom: 6px; }
    .cat-card h3 { font-size: 13px; }
    .cat-card p { display: none; }

    .products-section { padding-top: 16px; padding-left: 8px; padding-right: 8px; padding-bottom: 32px; }
    .products-grid { grid-template-columns: repeat(4, 1fr); gap: 6px; }
    .product-img { height: 100px; font-size: 28px; }
    .product-info { padding: 5px 6px; }
    .product-name { font-size: 10px; margin-bottom: 2px; }
    .product-desc { display: none; }
    .product-price { font-size: 11px; }
    .add-to-cart { padding: 4px 5px; font-size: 9px; width: 100%; margin-top: 3px; }
    .product-footer { flex-direction: column; align-items: flex-start; gap: 3px; }
    .wish-btn { width: 22px; height: 22px; font-size: 10px; top: 4px; right: 4px; }

    .search-filter-bar {
        padding: 8px 10px; gap: 6px;
        position: sticky; top: 70px; z-index: 89;
        flex-wrap: nowrap; overflow-x: auto;
        background: white; border-bottom: 1px solid #eee;
        box-shadow: 0 2px 8px rgba(0,0,0,0.08);
        transition: transform 0.3s ease;
    }
    .search-filter-bar.hide-bar { transform: translateY(-100%); }
    .sfb-input { min-width: 120px; font-size: 11px; padding: 7px 10px 7px 28px; }
    .sfb-select { min-width: 90px; font-size: 10px; padding: 7px 8px; flex-shrink: 0; }
    .results-count { padding: 0 8px 8px; }

    .cart-sidebar { width: 100%; right: -100%; }

    .admin-wrap { padding: 0 12px; }
    .form-row { grid-template-columns: 1fr; }
    .admin-grid { grid-template-columns: repeat(2, 1fr); }
    table { font-size: 12px; }
    th, td { padding: 8px 10px; }

    .recently-viewed { padding: 24px 16px; }
    footer { padding: 24px 16px; }
    .wa-btn { bottom: 16px; right: 16px; width: 48px; height: 48px; font-size: 22px; }
}

@media (max-width: 400px) {
    .products-grid { grid-template-columns: repeat(2, 1fr); gap: 6px; }
    .hero h1 { font-size: 36px; }
}
'''

STORE_SCRIPT = '''
// ── NOTIFICATION BELL ──
(function() {
  const isLoggedIn = document.body.dataset.loggedIn === 'true';
  if (!isLoggedIn) return;
  // Inject full-screen panel once into body
  if (!document.getElementById('notifPanel')) {
    const panel = document.createElement('div');
    panel.className = 'notif-panel';
    panel.id = 'notifPanel';
    panel.innerHTML = `
      <div class="notif-panel-topbar">
        <button class="notif-back-btn" onclick="closeNotifPanel()">&#8592; Back</button>
        <span class="notif-panel-title">Notifications</span>
        <button class="notif-mark-all" onclick="markAllRead()">Mark all read</button>
      </div>
      <div class="notif-panel-body">
        <div id="notifList"><div class="notif-empty">Loading...</div></div>
      </div>
      <div class="notif-panel-footer">
        <button class="notif-clear-btn" onclick="clearReadNotifs()">🗑 Clear read notifications</button>
      </div>`;
    document.body.appendChild(panel);
  }
  // Inject bell button into every nav
  const navs = document.querySelectorAll('nav');
  navs.forEach(nav => {
    if (nav.querySelector('.notif-bell-wrap')) return;
    const cartBtn = nav.querySelector('.cart-btn');
    if (!cartBtn) return;
    const wrap = document.createElement('div');
    wrap.className = 'notif-bell-wrap';
    wrap.style.cssText = 'display:inline-flex;align-items:center;margin-right:8px;';
    wrap.innerHTML = `
      <button class="notif-bell-btn" onclick="openNotifPanel()" title="Notifications">
        🔔<span class="notif-badge" id="notifBadge"></span>
      </button>`;
    nav.insertBefore(wrap, cartBtn);
  });
  loadNotifications();
  setInterval(loadNotifications, 30000);
})();

function openNotifPanel() {
  const panel = document.getElementById('notifPanel');
  if (!panel) return;
  panel.classList.add('open');
  document.body.style.overflow = 'hidden';
  loadNotifications();
}
function closeNotifPanel() {
  const panel = document.getElementById('notifPanel');
  if (!panel) return;
  panel.classList.remove('open');
  document.body.style.overflow = '';
}

function loadNotifications() {
  fetch('/store/api/notifications')
    .then(r => r.json()).then(data => {
      const badge = document.getElementById('notifBadge');
      const list = document.getElementById('notifList');
      if (!badge || !list) return;
      if (data.unread > 0) {
        badge.style.display = 'flex';
        badge.textContent = data.unread > 9 ? '9+' : data.unread;
      } else {
        badge.style.display = 'none';
      }
      if (!data.notifications.length) {
        list.innerHTML = '<div class="notif-empty">🔔 No notifications yet</div>';
        return;
      }
      const typeIcon = { order: '📦', stock: '🏪', promo: '🎉' };
      list.innerHTML = data.notifications.map(n => `
        <div class="notif-item ${n.is_read ? '' : 'unread'}" onclick="readNotif(${n.id}, this)">
          <div class="notif-icon">${typeIcon[n.type] || '🔔'}</div>
          <div class="notif-body">
            <div class="notif-title">${n.title}</div>
            <div class="notif-msg">${n.message}</div>
            <div class="notif-time">${n.created_at}</div>
          </div>
        </div>`).join('');
    }).catch(() => {});
}

function readNotif(id, el) {
  fetch('/store/api/notifications/read', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id})});
  if (el) { el.classList.remove('unread'); }
  const badge = document.getElementById('notifBadge');
  if (badge) {
    const unread = document.querySelectorAll('.notif-item.unread').length;
    badge.style.display = unread > 0 ? 'flex' : 'none';
    badge.textContent = unread > 9 ? '9+' : unread;
  }
}

function markAllRead() {
  fetch('/store/api/notifications/read', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({})});
  document.querySelectorAll('.notif-item.unread').forEach(el => el.classList.remove('unread'));
  const badge = document.getElementById('notifBadge');
  if (badge) badge.style.display = 'none';
}

function clearReadNotifs() {
  fetch('/store/api/notifications/clear', {method:'POST'});
  document.querySelectorAll('.notif-item:not(.unread)').forEach(el => el.remove());
  const list = document.getElementById('notifList');
  if (list && !list.querySelector('.notif-item')) {
    list.innerHTML = '<div class="notif-empty">🔔 No notifications yet</div>';
  }
}

// Cart Management
// ── PER-USER CART ──
const _cartUser = document.body.dataset.userEmail || '__guest__';
const _cartKey  = 'elite_cart_' + _cartUser;
let cart = JSON.parse(localStorage.getItem(_cartKey) || '[]');

function saveCart() { localStorage.setItem(_cartKey, JSON.stringify(cart)); }

function updateCartCount() {
    const total = cart.reduce((sum, item) => sum + item.qty, 0);
    document.querySelectorAll('.cart-count').forEach(el => el.textContent = total);
}

function openCart() {
    document.getElementById('cartOverlay').classList.add('open');
    document.getElementById('cartSidebar').classList.add('open');
    renderCart();
}

function closeCart() {
    document.getElementById('cartOverlay').classList.remove('open');
    document.getElementById('cartSidebar').classList.remove('open');
}

function addToCart(id, name, price, emoji, desc) {
    const existing = cart.find(i => i.id === id);
    if (existing) { existing.qty++; }
    else { cart.push({ id, name, price, emoji, desc: desc || '', qty: 1 }); }
    saveCart();
    updateCartCount();
    const label = desc ? name + ' (' + desc + ')' : name;
    showToast(label + ' added to cart!');
    renderCart();
}

// Safe wrapper - reads from data attributes to avoid quote-escaping issues
function atcClick(btn) {
    const id   = parseInt(btn.dataset.id);
    const name = btn.dataset.name;
    const price= parseFloat(btn.dataset.price);
    const em   = btn.dataset.emoji || '👕';
    const desc = btn.dataset.desc || '';
    addToCart(id, name, price, em, desc);
}

function removeFromCart(id) {
    cart = cart.filter(i => i.id !== id);
    saveCart(); updateCartCount(); renderCart();
}

function changeQty(id, delta) {
    const item = cart.find(i => i.id === id);
    if (item) {
        item.qty += delta;
        if (item.qty <= 0) removeFromCart(id);
        else { saveCart(); updateCartCount(); renderCart(); }
    }
}

function getCartCurrency() {
    const RATES = { USD: 1, NGN: 1600, GBP: 0.79, EUR: 0.92, GHS: 15.5 };
    const SYMBOLS = { USD: '$', NGN: '₦', GBP: '£', EUR: '€', GHS: '₵' };
    const saved = JSON.parse(localStorage.getItem('elite_settings') || '{}');
    const currency = saved.currency || 'USD';
    return { rate: RATES[currency] || 1, symbol: SYMBOLS[currency] || '$' };
}

function formatPrice(usdPrice) {
    const { rate, symbol } = getCartCurrency();
    const converted = usdPrice * rate;
    if (rate >= 100) return symbol + converted.toLocaleString(undefined, {maximumFractionDigits: 0});
    return symbol + converted.toFixed(2);
}

function renderCart() {
    const container = document.getElementById('cartItems');
    const footer = document.getElementById('cartFooter');
    if (!container) return;
    if (cart.length === 0) {
        container.innerHTML = '<div class="empty-cart"><div class="icon">🛒</div><p>Your cart is empty</p></div>';
        if (footer) footer.style.display = 'none';
        return;
    }
    if (footer) footer.style.display = 'block';
    const total = cart.reduce((sum, i) => sum + i.price * i.qty, 0);
    container.innerHTML = cart.map(item => `
        <div class="cart-item">
            <div class="cart-item-img">${item.emoji}</div>
            <div class="cart-item-info">
                <div class="cart-item-name">${item.name}${(item.size || item.desc) ? '<div style=\"font-size:11px;color:#888;font-weight:400;margin-top:2px;\">' + [item.size ? 'Size: ' + item.size : '', item.desc].filter(Boolean).join(' &middot; ') + '</div>' : ''}</div>
                <div class="cart-item-price">${formatPrice(item.price * item.qty)}</div>
                <div class="cart-item-qty">
                    <button class="qty-btn" onclick="changeQty(${item.id}, -1)">−</button>
                    <span>${item.qty}</span>
                    <button class="qty-btn" onclick="changeQty(${item.id}, 1)">+</button>
                </div>
            </div>
            <span class="remove-btn" onclick="removeFromCart(${item.id})">×</span>
        </div>
    `).join('');
    document.getElementById('cartTotal').textContent = formatPrice(total);
}

let appliedCoupon = null;
let baseOrderTotal = 0;

async function applyCoupon() {
    const code = document.getElementById('couponInput').value.trim();
    const msgEl = document.getElementById('couponMsg');
    if (!code) { msgEl.style.color='#e74c3c'; msgEl.textContent='Please enter a coupon code'; return; }
    baseOrderTotal = cart.reduce((s,i) => s + i.price * i.qty, 0);
    const res = await fetch('/store/api/coupon', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({code, total: baseOrderTotal})
    });
    const data = await res.json();
    if (data.success) {
        appliedCoupon = data;
        msgEl.style.color = 'green';
        msgEl.textContent = '✅ ' + data.label + ' applied!';
        const {rate, symbol} = getCartCurrency();
        const discountDisplay = rate >= 100 ? symbol + (data.discount * rate).toLocaleString(undefined,{maximumFractionDigits:0}) : symbol + (data.discount * rate).toFixed(2);
        const newTotal = baseOrderTotal - data.discount;
        const newTotalDisplay = rate >= 100 ? symbol + (newTotal * rate).toLocaleString(undefined,{maximumFractionDigits:0}) : symbol + (newTotal * rate).toFixed(2);
        document.getElementById('couponDiscountRow').style.display = 'flex';
        document.getElementById('couponLabelInline').textContent = data.label;
        document.getElementById('couponSavingDisplay').textContent = '-' + discountDisplay;
        document.getElementById('finalTotalDisplay').textContent = newTotalDisplay;
    } else {
        appliedCoupon = null;
        msgEl.style.color = '#e74c3c';
        msgEl.textContent = '❌ ' + data.message;
    }
}

function checkout() {
    if (cart.length === 0) { showToast('Your cart is empty!'); return; }
    const loggedIn = document.body.dataset.loggedIn === 'true';
    if (!loggedIn) {
        showToast('Please login to checkout!');
        setTimeout(() => window.location.href = '/store/login', 1500);
        return;
    }
    openPaymentModal();
}

function openPaymentModal() {
    const existing = document.getElementById('paymentModal');
    if (existing) existing.remove();
    const total = cart.reduce((sum, i) => sum + i.price * i.qty, 0);
    const { rate, symbol } = getCartCurrency();
    const displayTotal = rate >= 100 ? symbol + (total * rate).toLocaleString(undefined, {maximumFractionDigits:0}) : symbol + (total * rate).toFixed(2);
    const modal = document.createElement('div');
    modal.id = 'paymentModal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.7);z-index:500;display:flex;align-items:center;justify-content:center;padding:20px;';
    modal.innerHTML = `
    <div style="background:white;border-radius:16px;width:100%;max-width:520px;max-height:90vh;overflow-y:auto;box-shadow:0 30px 60px rgba(0,0,0,0.4);">
        <!-- Header -->
        <div style="background:#0a0a0a;border-radius:16px 16px 0 0;padding:24px 28px;display:flex;justify-content:space-between;align-items:center;">
            <div>
                <div style="font-family:'Playfair Display',serif;color:#c9a84c;font-size:20px;letter-spacing:1px;">ELITE CLOTH</div>
                <div style="color:#888;font-size:12px;margin-top:2px;">Secure Checkout</div>
            </div>
            <div style="text-align:right;">
                <div style="color:#888;font-size:12px;">Order Total</div>
                <div style="color:#c9a84c;font-size:22px;font-weight:700;">${displayTotal}</div>
            </div>
        </div>

        <div style="padding:28px;">
            <!-- Order Summary -->
            <div style="background:#f5f5f0;border-radius:10px;padding:16px;margin-bottom:24px;">
                <div style="font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;color:#888;margin-bottom:10px;">Order Summary</div>
                ${cart.map(i => `<div style="display:flex;justify-content:space-between;font-size:13px;padding:4px 0;"><span>${i.name} × ${i.qty}</span><span style="font-weight:600;">${formatPrice(i.price * i.qty)}</span></div>`).join('')}
                <div id="couponDiscountRow" style="display:none;justify-content:space-between;font-size:13px;padding:4px 0;color:green;"><span>🎟️ Discount (<span id="couponLabelInline"></span>)</span><span id="couponSavingDisplay" style="font-weight:600;"></span></div>
                <div style="border-top:1px solid #ddd;margin-top:10px;padding-top:10px;display:flex;justify-content:space-between;font-weight:700;font-size:15px;"><span>Total</span><span id="finalTotalDisplay" style="color:#c9a84c;">${displayTotal}</span></div>
            </div>

            <!-- Coupon Code -->
            <div style="margin-bottom:20px;">
              <div style="font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;color:#444;margin-bottom:8px;">🎟️ Coupon Code</div>
              <div style="display:flex;gap:8px;">
                <input id="couponInput" placeholder="Enter coupon code" style="flex:1;padding:10px 14px;border:1.5px solid #ddd;border-radius:8px;font-size:13px;font-family:'DM Sans',sans-serif;text-transform:uppercase;" oninput="this.value=this.value.toUpperCase()">
                <button onclick="applyCoupon()" style="padding:10px 18px;background:#0a0a0a;color:#c9a84c;border:none;border-radius:8px;font-weight:700;cursor:pointer;font-size:13px;">Apply</button>
              </div>
              <div id="couponMsg" style="font-size:12px;margin-top:6px;"></div>
            </div>

            <!-- Payment Method Selection -->
            <div style="font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;color:#444;margin-bottom:14px;">Select Payment Method</div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:24px;">
                <div class="pay-method" onclick="selectMethod('card')" id="method-card" style="border:2px solid #eee;border-radius:10px;padding:14px;cursor:pointer;transition:all 0.2s;display:flex;flex-direction:column;align-items:center;gap:6px;">
                    <div style="font-size:28px;">💳</div>
                    <div style="font-size:13px;font-weight:700;">Card</div>
                    <div style="font-size:10px;color:#888;">Visa / Mastercard</div>
                </div>
                <div class="pay-method" onclick="selectMethod('paypal')" id="method-paypal" style="border:2px solid #eee;border-radius:10px;padding:14px;cursor:pointer;transition:all 0.2s;display:flex;flex-direction:column;align-items:center;gap:6px;">
                    <div style="font-size:28px;">🅿️</div>
                    <div style="font-size:13px;font-weight:700;">PayPal</div>
                    <div style="font-size:10px;color:#888;">Fast & Secure</div>
                </div>
                <div class="pay-method" onclick="selectMethod('bank')" id="method-bank" style="border:2px solid #eee;border-radius:10px;padding:14px;cursor:pointer;transition:all 0.2s;display:flex;flex-direction:column;align-items:center;gap:6px;">
                    <div style="font-size:28px;">🏦</div>
                    <div style="font-size:13px;font-weight:700;">Bank Transfer</div>
                    <div style="font-size:10px;color:#888;">GTB / Access / Zenith</div>
                </div>
                <div class="pay-method" onclick="selectMethod('ussd')" id="method-ussd" style="border:2px solid #eee;border-radius:10px;padding:14px;cursor:pointer;transition:all 0.2s;display:flex;flex-direction:column;align-items:center;gap:6px;">
                    <div style="font-size:28px;">📱</div>
                    <div style="font-size:13px;font-weight:700;">USSD</div>
                    <div style="font-size:10px;color:#888;">*737# / *901# / *966#</div>
                </div>
                <div class="pay-method" onclick="selectMethod('crypto')" id="method-crypto" style="border:2px solid #eee;border-radius:10px;padding:14px;cursor:pointer;transition:all 0.2s;display:flex;flex-direction:column;align-items:center;gap:6px;">
                    <div style="font-size:28px;">₿</div>
                    <div style="font-size:13px;font-weight:700;">Crypto</div>
                    <div style="font-size:10px;color:#888;">BTC / ETH / USDT</div>
                </div>
                <div class="pay-method" onclick="selectMethod('cash')" id="method-cash" style="border:2px solid #eee;border-radius:10px;padding:14px;cursor:pointer;transition:all 0.2s;display:flex;flex-direction:column;align-items:center;gap:6px;">
                    <div style="font-size:28px;">💵</div>
                    <div style="font-size:13px;font-weight:700;">Cash on Delivery</div>
                    <div style="font-size:10px;color:#888;">Pay when delivered</div>
                </div>
            </div>

            <!-- CARD FORM -->
            <div id="form-card" style="display:none;">
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px;">
                    <div style="grid-column:1/-1;"><label style="font-size:12px;font-weight:600;color:#444;display:block;margin-bottom:4px;">Cardholder Name</label>
                    <input id="card-name" placeholder="John Doe" style="width:100%;padding:10px 12px;border:1.5px solid #e0e0e0;border-radius:8px;font-size:14px;font-family:DM Sans,sans-serif;outline:none;" onfocus="this.style.borderColor='#c9a84c'" onblur="this.style.borderColor='#e0e0e0'"></div>
                    <div style="grid-column:1/-1;"><label style="font-size:12px;font-weight:600;color:#444;display:block;margin-bottom:4px;">Card Number</label>
                    <input id="card-num" placeholder="1234 5678 9012 3456" maxlength="19" oninput="fmtCard(this)" style="width:100%;padding:10px 12px;border:1.5px solid #e0e0e0;border-radius:8px;font-size:14px;font-family:DM Sans,sans-serif;outline:none;letter-spacing:2px;" onfocus="this.style.borderColor='#c9a84c'" onblur="this.style.borderColor='#e0e0e0'"></div>
                    <div><label style="font-size:12px;font-weight:600;color:#444;display:block;margin-bottom:4px;">Expiry Date</label>
                    <input id="card-exp" placeholder="MM/YY" maxlength="5" oninput="fmtExp(this)" style="width:100%;padding:10px 12px;border:1.5px solid #e0e0e0;border-radius:8px;font-size:14px;font-family:DM Sans,sans-serif;outline:none;" onfocus="this.style.borderColor='#c9a84c'" onblur="this.style.borderColor='#e0e0e0'"></div>
                    <div><label style="font-size:12px;font-weight:600;color:#444;display:block;margin-bottom:4px;">CVV</label>
                    <input id="card-cvv" placeholder="•••" maxlength="4" type="password" style="width:100%;padding:10px 12px;border:1.5px solid #e0e0e0;border-radius:8px;font-size:14px;font-family:DM Sans,sans-serif;outline:none;" onfocus="this.style.borderColor='#c9a84c'" onblur="this.style.borderColor='#e0e0e0'"></div>
                </div>
                <div style="display:flex;gap:8px;margin-top:8px;margin-bottom:16px;">
                    <span style="background:#f5f5f0;padding:4px 10px;border-radius:4px;font-size:11px;font-weight:600;">💳 VISA</span>
                    <span style="background:#f5f5f0;padding:4px 10px;border-radius:4px;font-size:11px;font-weight:600;">💳 Mastercard</span>
                    <span style="background:#f5f5f0;padding:4px 10px;border-radius:4px;font-size:11px;font-weight:600;">💳 Verve</span>
                </div>
            </div>

            <!-- PAYPAL FORM -->
            <div id="form-paypal" style="display:none;">
                <div style="background:#f0f7ff;border-radius:10px;padding:20px;margin-bottom:16px;text-align:center;">
                    <div style="font-size:40px;margin-bottom:8px;">🅿️</div>
                    <div style="font-size:15px;font-weight:700;color:#003087;margin-bottom:4px;">Pay with PayPal</div>
                    <div style="font-size:13px;color:#888;">You'll be redirected to PayPal to complete payment securely.</div>
                </div>
                <div><label style="font-size:12px;font-weight:600;color:#444;display:block;margin-bottom:4px;">PayPal Email</label>
                <input id="paypal-email" type="email" placeholder="your@paypal.com" style="width:100%;padding:10px 12px;border:1.5px solid #e0e0e0;border-radius:8px;font-size:14px;font-family:DM Sans,sans-serif;outline:none;" onfocus="this.style.borderColor='#c9a84c'" onblur="this.style.borderColor='#e0e0e0'"></div>
            </div>

            <!-- BANK FORM -->
            <div id="form-bank" style="display:none;">
                <div style="font-size:12px;font-weight:700;color:#444;margin-bottom:10px;text-transform:uppercase;letter-spacing:0.5px;">Select Your Bank</div>
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:16px;">
                    ${['GTBank 🟠','Access Bank 🔴','Zenith Bank 🔵','First Bank 🟡','UBA 🔴','Kuda Bank 💜','Opay 🟢','Moniepoint ⚫'].map(b => `<div class="bank-opt" onclick="selectBank(this,'${b}')" style="border:1.5px solid #eee;border-radius:8px;padding:10px 12px;cursor:pointer;font-size:13px;font-weight:600;text-align:center;transition:all 0.2s;">${b}</div>`).join('')}
                </div>
                <div style="background:#f5f5f0;border-radius:10px;padding:16px;">
                    <div style="font-size:12px;font-weight:700;color:#888;margin-bottom:8px;">TRANSFER DETAILS</div>
                    <div style="font-size:13px;margin-bottom:6px;"><span style="color:#888;">Account Name:</span> <strong>Elite Cloth Store</strong></div>
                    <div style="font-size:13px;margin-bottom:6px;"><span style="color:#888;">Account Number:</span> <strong id="bankAccNum">Select a bank above</strong></div>
                    <div style="font-size:13px;"><span style="color:#888;">Amount:</span> <strong style="color:#c9a84c;">${displayTotal}</strong></div>
                </div>
            </div>

            <!-- USSD FORM -->
            <div id="form-ussd" style="display:none;">
                <div style="font-size:12px;font-weight:700;color:#444;margin-bottom:10px;text-transform:uppercase;letter-spacing:0.5px;">Choose USSD Code</div>
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:16px;">
                    ${[['GTBank','*737#'],['Access','*901#'],['Zenith','*966#'],['First Bank','*894#'],['UBA','*919#'],['Kuda','*Kuda#']].map(([bank,code]) => `<div class="ussd-opt" onclick="selectUssd(this,'${bank}','${code}')" style="border:1.5px solid #eee;border-radius:8px;padding:12px;cursor:pointer;text-align:center;transition:all 0.2s;"><div style="font-size:12px;color:#888;">${bank}</div><div style="font-size:18px;font-weight:700;color:#0a0a0a;">${code}</div></div>`).join('')}
                </div>
                <div id="ussd-instructions" style="background:#f5f5f0;border-radius:10px;padding:16px;display:none;">
                    <div style="font-size:12px;font-weight:700;color:#888;margin-bottom:8px;">HOW TO PAY</div>
                    <div id="ussd-steps" style="font-size:13px;line-height:1.8;"></div>
                </div>
            </div>

            <!-- CRYPTO FORM -->
            <div id="form-crypto" style="display:none;">
                <div style="font-size:12px;font-weight:700;color:#444;margin-bottom:10px;text-transform:uppercase;letter-spacing:0.5px;">Select Cryptocurrency</div>
                <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-bottom:16px;">
                    ${[['₿','Bitcoin','BTC'],['Ξ','Ethereum','ETH'],['₮','Tether','USDT'],['●','BNB','BNB'],['◎','Solana','SOL'],['●','USDC','USDC']].map(([icon,name,sym]) => `<div class="crypto-opt" onclick="selectCrypto(this,'${name}','${sym}')" style="border:1.5px solid #eee;border-radius:8px;padding:12px;cursor:pointer;text-align:center;transition:all 0.2s;"><div style="font-size:22px;">${icon}</div><div style="font-size:11px;font-weight:700;">${name}</div><div style="font-size:10px;color:#888;">${sym}</div></div>`).join('')}
                </div>
                <div id="crypto-details" style="display:none;background:#f5f5f0;border-radius:10px;padding:16px;">
                    <div style="font-size:12px;font-weight:700;color:#888;margin-bottom:8px;">WALLET ADDRESS</div>
                    <div id="crypto-addr" style="font-size:12px;word-break:break-all;background:#0a0a0a;color:#c9a84c;padding:12px;border-radius:6px;font-family:monospace;"></div>
                    <div style="margin-top:8px;font-size:12px;color:#888;">Send exactly <strong id="crypto-amt" style="color:#0a0a0a;"></strong> to this address</div>
                </div>
            </div>

            <!-- CASH FORM -->
            <div id="form-cash" style="display:none;">
                <div style="background:#f0fdf4;border:1.5px solid #bbf7d0;border-radius:10px;padding:20px;margin-bottom:16px;">
                    <div style="font-size:28px;margin-bottom:8px;text-align:center;">💵</div>
                    <div style="font-size:15px;font-weight:700;text-align:center;margin-bottom:8px;">Cash on Delivery</div>
                    <div style="font-size:13px;color:#555;line-height:1.7;">✅ No upfront payment needed<br>✅ Pay when your order arrives<br>✅ Available within Lagos, Abuja & PH<br>⏱️ Delivery: 2–5 business days</div>
                </div>
                <div><label style="font-size:12px;font-weight:600;color:#444;display:block;margin-bottom:4px;">Delivery Address</label>
                <textarea id="cash-address" placeholder="Enter your full delivery address..." rows="3" style="width:100%;padding:10px 12px;border:1.5px solid #e0e0e0;border-radius:8px;font-size:14px;font-family:DM Sans,sans-serif;outline:none;resize:none;" onfocus="this.style.borderColor='#c9a84c'" onblur="this.style.borderColor='#e0e0e0'"></textarea></div>
            </div>

            <!-- SECURITY BADGE -->
            <div style="display:flex;align-items:center;gap:8px;background:#f5f5f0;border-radius:8px;padding:10px 14px;margin-bottom:20px;">
                <span style="font-size:18px;">🔒</span>
                <span style="font-size:12px;color:#666;">Your payment is <strong>256-bit SSL encrypted</strong> and 100% secure.</span>
            </div>

            <!-- BUTTONS -->
            <div style="display:flex;gap:10px;">
                <button onclick="closePaymentModal()" style="flex:1;padding:14px;border:1.5px solid #ddd;border-radius:8px;background:white;font-family:DM Sans,sans-serif;font-size:14px;font-weight:600;cursor:pointer;">Cancel</button>
                <button onclick="confirmPayment()" style="flex:2;padding:14px;background:#0a0a0a;color:white;border:none;border-radius:8px;font-family:DM Sans,sans-serif;font-size:15px;font-weight:700;cursor:pointer;letter-spacing:0.5px;transition:background 0.2s;" onmouseover="this.style.background='#c9a84c';this.style.color='#000'" onmouseout="this.style.background='#0a0a0a';this.style.color='#fff'">Pay ${displayTotal}</button>
            </div>
        </div>
    </div>`;
    document.body.appendChild(modal);
    modal.addEventListener('click', e => { if(e.target === modal) closePaymentModal(); });
}

let selectedMethod = null;
const BANK_ACCOUNTS = { 'GTBank 🟠':'0123456789','Access Bank 🔴':'9876543210','Zenith Bank 🔵':'1122334455','First Bank 🟡':'5566778899','UBA 🔴':'4433221100','Kuda Bank 💜':'6677889900','Opay 🟢':'2233445566','Moniepoint ⚫':'7788990011' };
const CRYPTO_WALLETS = { BTC:'bc1qxy2kgdygjrsqtzq2n0yrf2493p83kkfjhx0wlh', ETH:'0x742d35Cc6634C0532925a3b8D4C9F1B6e4e23f9', USDT:'TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE', BNB:'bnb1grpf0955h0ykzq3ar5nmum7y6gdfl6lxfn46h2', SOL:'7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU', USDC:'0x742d35Cc6634C0532925a3b8D4C9F1B6e4e23f9' };

function selectMethod(method) {
    selectedMethod = method;
    document.querySelectorAll('.pay-method').forEach(el => { el.style.border='2px solid #eee'; el.style.background='white'; });
    const sel = document.getElementById('method-'+method);
    if(sel) { sel.style.border='2px solid #c9a84c'; sel.style.background='#fffbf0'; }
    ['card','paypal','bank','ussd','crypto','cash'].forEach(m => { const f=document.getElementById('form-'+m); if(f) f.style.display = m===method ? 'block' : 'none'; });
}

function selectBank(el, bank) {
    document.querySelectorAll('.bank-opt').forEach(b => { b.style.border='1.5px solid #eee'; b.style.background='white'; });
    el.style.border='1.5px solid #c9a84c'; el.style.background='#fffbf0';
    document.getElementById('bankAccNum').textContent = BANK_ACCOUNTS[bank] || 'N/A';
    window._selectedBank = bank;
}

function selectUssd(el, bank, code) {
    document.querySelectorAll('.ussd-opt').forEach(b => { b.style.border='1.5px solid #eee'; b.style.background='white'; });
    el.style.border='1.5px solid #c9a84c'; el.style.background='#fffbf0';
    const steps = document.getElementById('ussd-steps');
    steps.innerHTML = `1. Dial <strong>${code}</strong> on your phone<br>2. Select <strong>Transfer/Pay Bills</strong><br>3. Enter Amount: <strong>${formatPrice(cart.reduce((s,i)=>s+i.price*i.qty,0))}</strong><br>4. Confirm payment with your PIN`;
    document.getElementById('ussd-instructions').style.display='block';
    window._selectedUssdBank = bank; window._selectedUssdCode = code;
}

function selectCrypto(el, name, sym) {
    document.querySelectorAll('.crypto-opt').forEach(b => { b.style.border='1.5px solid #eee'; b.style.background='white'; });
    el.style.border='1.5px solid #c9a84c'; el.style.background='#fffbf0';
    const wallet = CRYPTO_WALLETS[sym] || 'Wallet unavailable';
    document.getElementById('crypto-addr').textContent = wallet;
    document.getElementById('crypto-amt').textContent = formatPrice(cart.reduce((s,i)=>s+i.price*i.qty,0)) + ' in ' + sym;
    document.getElementById('crypto-details').style.display='block';
    window._selectedCryptoName = name; window._selectedCryptoSym = sym;
}

function fmtCard(input) { input.value = input.value.replace(/[^0-9]/g,'').replace(/(.{4})/g,'$1 ').trim().substring(0,19); }
function fmtExp(input) { let v=input.value.replace(/[^0-9]/g,''); if(v.length>=2) v=v.substring(0,2)+'/'+v.substring(2,4); input.value=v; }

function closePaymentModal() { const m=document.getElementById('paymentModal'); if(m) m.remove(); selectedMethod=null; }

function confirmPayment() {
    if(!selectedMethod) { showToast('Please select a payment method!'); return; }
    if(selectedMethod==='card') {
        const name=document.getElementById('card-name').value.trim();
        const num=document.getElementById('card-num').value.replace(/ /g,'');
        const exp=document.getElementById('card-exp').value;
        const cvv=document.getElementById('card-cvv').value;
        if(!name||num.length<16||exp.length<5||cvv.length<3) { showToast('Please fill in all card details!'); return; }
    }
    if(selectedMethod==='paypal' && !document.getElementById('paypal-email').value.includes('@')) { showToast('Please enter a valid PayPal email!'); return; }
    if(selectedMethod==='cash' && !document.getElementById('cash-address').value.trim()) { showToast('Please enter your delivery address!'); return; }

    // Show processing
    const btn = document.querySelector('#paymentModal button:last-child');
    const origText = btn.textContent;
    btn.textContent = '⏳ Processing...'; btn.disabled=true;

    const total = cart.reduce((sum, i) => sum + i.price * i.qty, 0);
    const items = JSON.stringify(cart);

    // Build payment detail string
    let payment_detail = '';
    if (selectedMethod === 'card') {
        const num = document.getElementById('card-num').value.replace(/ /g,'');
        const name = document.getElementById('card-name').value.trim();
        payment_detail = name + ' · **** ' + num.slice(-4);
    } else if (selectedMethod === 'paypal') {
        payment_detail = document.getElementById('paypal-email').value.trim();
    } else if (selectedMethod === 'bank') {
        payment_detail = window._selectedBank || '';
    } else if (selectedMethod === 'ussd') {
        payment_detail = (window._selectedUssdBank || '') + ' ' + (window._selectedUssdCode || '');
    } else if (selectedMethod === 'crypto') {
        payment_detail = (window._selectedCryptoName || '') + ' (' + (window._selectedCryptoSym || '') + ')';
    } else if (selectedMethod === 'cash') {
        payment_detail = document.getElementById('cash-address') ? document.getElementById('cash-address').value.trim() : '';
    }

    setTimeout(() => {
        fetch('/store/checkout', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ items, total, payment_method: selectedMethod, payment_detail })
        }).then(r => r.json()).then(data => {
            btn.textContent = origText; btn.disabled = false;
            if(data.success) {
                closePaymentModal();
                closeCart();
                cart = []; saveCart(); updateCartCount();
                if(data.order_id) {
                    // Show loading screen while redirecting
                    var loader = document.createElement('div');
                    loader.style.cssText = 'position:fixed;inset:0;background:#fff;z-index:9999;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:16px;';
                    loader.innerHTML = '<div style="font-size:56px;">🎉</div>'
                        + '<div style="font-family:Playfair Display,serif;font-size:22px;font-weight:700;color:#0a0a0a;">Order Placed!</div>'
                        + '<div style="color:#888;font-size:14px;">Taking you to your confirmation...</div>'
                        + '<div style="width:48px;height:48px;border:4px solid #f0f0f0;border-top-color:#c9a84c;border-radius:50%;animation:spin 0.8s linear infinite;margin-top:8px;"></div>'
                        + '<style>@keyframes spin{to{transform:rotate(360deg)}}</style>';
                    document.body.appendChild(loader);
                    setTimeout(function(){ window.location.href = '/store/order-confirmed/' + data.order_id; }, 400);
                } else {
                    showSuccessModal(selectedMethod);
                }
            } else {
                showToast('❌ ' + (data.message || 'Payment failed. Try again.'));
            }
        }).catch(() => { btn.textContent=origText; btn.disabled=false; showToast('Payment failed. Try again.'); });
    }, 1800);
}

function showSuccessModal(method) {
    const methodNames = { card:'Card Payment', paypal:'PayPal', bank:'Bank Transfer', ussd:'USSD', crypto:'Crypto', cash:'Cash on Delivery' };
    const icons = { card:'💳', paypal:'🅿️', bank:'🏦', ussd:'📱', crypto:'₿', cash:'💵' };
    const overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.7);z-index:600;display:flex;align-items:center;justify-content:center;padding:20px;';
    overlay.innerHTML = `
    <div style="background:white;border-radius:16px;padding:48px 36px;text-align:center;max-width:380px;width:100%;">
        <div style="font-size:64px;margin-bottom:16px;">🎉</div>
        <div style="font-family:'Playfair Display',serif;font-size:24px;margin-bottom:8px;">Order Placed!</div>
        <div style="color:#888;font-size:14px;margin-bottom:20px;">Payment via ${icons[method]} ${methodNames[method]}</div>
        <div style="background:#f0fdf4;border:1.5px solid #bbf7d0;border-radius:10px;padding:16px;margin-bottom:24px;font-size:13px;color:#166534;line-height:1.7;">
            ✅ Your order has been confirmed<br>📦 We'll prepare your items shortly<br>📧 Check your email for updates
        </div>
        <button onclick="this.closest('div[style]').remove();window.location.href='/store/orders'" style="width:100%;padding:14px;background:#0a0a0a;color:white;border:none;border-radius:8px;font-family:DM Sans,sans-serif;font-size:15px;font-weight:700;cursor:pointer;">View My Orders</button>
        <button onclick="this.closest('div[style]').remove()" style="width:100%;padding:12px;background:white;color:#888;border:1.5px solid #eee;border-radius:8px;font-family:DM Sans,sans-serif;font-size:14px;font-weight:600;cursor:pointer;margin-top:8px;">Continue Shopping</button>
    </div>`;
    document.body.appendChild(overlay);
}

function showToast(msg) {
    const toast = document.createElement('div');
    toast.style.cssText = 'position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#0a0a0a;color:white;padding:12px 24px;border-radius:40px;font-size:14px;font-weight:500;z-index:999;animation:fadeIn 0.3s ease;';
    toast.textContent = msg;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 3000);
}

function filterProducts(category) {
    document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    event.target.classList.add('active');
    window.location.href = '/store?category=' + category;
}

document.addEventListener('DOMContentLoaded', () => {
    // ── Cart per-user switch ──
    const authEvent = document.body.dataset.authEvent || '';
    if (authEvent === 'login') {
        // Clear ALL other users' carts from localStorage to avoid bleed-over
        const keysToRemove = [];
        for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i);
            if (k && k.startsWith('elite_cart_') && k !== _cartKey) keysToRemove.push(k);
        }
        keysToRemove.forEach(k => localStorage.removeItem(k));
        // Load this user's own saved cart
        cart = JSON.parse(localStorage.getItem(_cartKey) || '[]');
        saveCart();
    } else if (authEvent === 'logout') {
        const savedSettings = JSON.parse(localStorage.getItem('elite_settings') || '{}');
        const saveCartOnLogout = savedSettings.saveCart !== false; // default true
        if (saveCartOnLogout) {
            // Keep this user's cart in localStorage under their key — restore on next login
            saveCart();
            // Only wipe OTHER users' carts
            const keysToRemove = [];
            for (let i = 0; i < localStorage.length; i++) {
                const k = localStorage.key(i);
                if (k && k.startsWith('elite_cart_') && k !== _cartKey) keysToRemove.push(k);
            }
            keysToRemove.forEach(k => localStorage.removeItem(k));
        } else {
            // Setting is off — wipe cart completely
            const keysToRemove = [];
            for (let i = 0; i < localStorage.length; i++) {
                const k = localStorage.key(i);
                if (k && k.startsWith('elite_cart_')) keysToRemove.push(k);
            }
            keysToRemove.forEach(k => localStorage.removeItem(k));
        }
        cart = [];
        saveCart();
    }
    updateCartCount();
    renderCart();
    renderRecentlyViewed();
});

// ── WISHLIST (backend-synced) ──
let _wishSet = new Set();

function updateWishCount() {
    const count = _wishSet.size;
    document.querySelectorAll('.wish-count').forEach(el => {
        el.textContent = count;
        el.style.display = count > 0 ? 'inline-flex' : 'none';
    });
}

function _applyWishUI() {
    document.querySelectorAll('.wish-btn[data-id]').forEach(btn => {
        const id = parseInt(btn.dataset.id);
        btn.textContent = _wishSet.has(id) ? '❤️' : '🤍';
    });
    updateWishCount();
}

function toggleWishlist(id, name, price, image, category) {
    if (document.body.dataset.loggedIn !== 'true') {
        showToast('Please login to use wishlist');
        setTimeout(() => window.location = '/store/login', 1500);
        return;
    }
    fetch('/store/wishlist/toggle/' + id, { method: 'POST', headers: { 'Content-Type': 'application/json' } })
    .then(r => r.json()).then(d => {
        if (d.wishlisted) { _wishSet.add(id); showToast('❤️ Added to wishlist!'); }
        else { _wishSet.delete(id); showToast('Removed from wishlist'); }
        _applyWishUI();
    }).catch(() => showToast('Could not update wishlist'));
}

function initWishButtons() {
    // Clear old localStorage wishlist (legacy — now server-side only)
    localStorage.removeItem('elite_wishlist');
    // Reset count to 0 immediately, then fetch real count from server
    _wishSet = new Set();
    updateWishCount();
    if (document.body.dataset.loggedIn !== 'true') return;
    fetch('/store/wishlist/ids')
    .then(r => r.json()).then(d => {
        _wishSet = new Set(d.ids || []);
        _applyWishUI();
    }).catch(() => {});
}

// ── RECENTLY VIEWED ──
function trackView(id, name, price, image, category) {
    let rv = JSON.parse(localStorage.getItem('elite_rv') || '[]');
    rv = rv.filter(i => i.id !== id);
    rv.unshift({ id, name, price, image, category });
    rv = rv.slice(0, 8);
    localStorage.setItem('elite_rv', JSON.stringify(rv));
}

function renderRecentlyViewed() {
    const container = document.getElementById('recentlyViewed');
    if (!container) return;
    const rv = JSON.parse(localStorage.getItem('elite_rv') || '[]');
    const section = document.getElementById('rvSection');
    if (rv.length === 0) { if(section) section.style.display='none'; return; }
    if(section) section.style.display='block';
    const { rate, symbol } = getCartCurrency();
    container.innerHTML = rv.map(item => `
        <div class="rv-card" onclick="window.location='/store/product/${item.id}'">
            <div class="rv-img">
                ${item.image && item.image.startsWith('http') ? `<img src="${item.image}" loading="lazy">` : `<span style="font-size:40px;">${item.image||'👕'}</span>`}
            </div>
            <div class="rv-info">
                <div class="rv-name">${item.name}</div>
                <div class="rv-price">${rate>=100 ? symbol+(item.price*rate).toLocaleString(undefined,{maximumFractionDigits:0}) : symbol+(item.price*rate).toFixed(2)}</div>
            </div>
        </div>
    `).join('');
}
'''

EMOJIS = {'Men': '👔', 'Women': '👗', 'Kids': '🧒'}

TYPE_EMOJIS = {
    'T-Shirts': '👕', 'Polo': '👔', 'Joggers': '🩲', 'Trousers': '👖',
    'Belts': '🪢', 'Socks': '🧦', 'Jackets': '🧥', 'Shorts': '🩳',
    'Blouses': '👚', 'Skirts': '🩱', 'Tops': '👗', 'Leggings': '🩳',
    'Jeans': '👖', 'Dresses': '👒', 'Hoodies': '🧥', 'General': '👕',
}

def product_emoji(category):
    return EMOJIS.get(category, '👕')

def type_emoji(t):
    return TYPE_EMOJIS.get(t, '👕')

# Unsplash image URLs per product name keywords
PRODUCT_IMAGES = {
    # MEN
    'Classic White Tee':        'https://images.unsplash.com/photo-1581655353564-df123a1eb820?w=600&q=80',
    'Polo Shirt':               'https://images.unsplash.com/photo-1598033129183-c4f50c736f10?w=600&q=80',
    "Men's Joggers":            'https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80',
    "Men's Track Joggers":      'https://images.unsplash.com/photo-1515886657613-9f3515b0c78f?w=600&q=80',
    'Slim Fit Trousers':        'https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80',
    'Chino Trousers':           'https://images.unsplash.com/photo-1624378439575-d8705ad7ae80?w=600&q=80',
    "Men's Leather Belt":       'https://images.unsplash.com/photo-1553062407-98eeb64c6a62?w=600&q=80',
    "Men's Canvas Belt":        'https://images.unsplash.com/photo-1594938298603-c8148c4b4f8e?w=600&q=80',
    "Men's Ankle Socks":        'https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80',
    "Men's Crew Socks":         'https://images.unsplash.com/photo-1582552938357-32b906df40cb?w=600&q=80',
    'Denim Jacket':             'https://images.unsplash.com/photo-1495105787522-5334e3ffa0ef?w=600&q=80',
    "Men's Shorts":             'https://images.unsplash.com/photo-1591195853828-11db59a44f43?w=600&q=80',
    # WOMEN
    'Elegant Blouse':           'https://images.unsplash.com/photo-1485462537746-965f33f7f6a7?w=600&q=80',
    'Floral Blouse':            'https://images.unsplash.com/photo-1596783074918-c84cb06531ca?w=600&q=80',
    'Mini Skirt':               'https://images.unsplash.com/photo-1583496661160-fb5218afa9a0?w=600&q=80',
    'Midi Skirt':               'https://images.unsplash.com/photo-1577900232427-18219b9166a0?w=600&q=80',
    'Crop Top':                 'https://images.unsplash.com/photo-1554568218-0f1715e72254?w=600&q=80',
    "Women's Tank Top":         'https://images.unsplash.com/photo-1503342394128-c104d54dba01?w=600&q=80',
    'High Waist Leggings':      'https://images.unsplash.com/photo-1506629082955-511b1aa562c8?w=600&q=80',
    'Printed Leggings':         'https://images.unsplash.com/photo-1538805060514-97d9cc17730c?w=600&q=80',
    "Women's Trousers":         'https://images.unsplash.com/photo-1594938374182-a57369de0a9a?w=600&q=80',
    "Women's Jogger Trousers":  'https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80',
    'High Waist Jeans':         'https://images.unsplash.com/photo-1541099649105-f69ad21f3246?w=600&q=80',
    'Floral Sundress':          'https://images.unsplash.com/photo-1572804013309-59a88b7e92f1?w=600&q=80',
    # KIDS
    'Kids Graphic Tee':         'https://images.unsplash.com/photo-1622290291468-a28f7a7dc6a8?w=600&q=80',
    'Kids Plain Top':           'https://images.unsplash.com/photo-1519278409-1f56fdda7fe5?w=600&q=80',
    'Kids Trousers':            'https://images.unsplash.com/photo-1519403110078-cc04f3ebb5b1?w=600&q=80',
    'Kids Cargo Trousers':      'https://images.unsplash.com/photo-1591130901921-0b0e7f0e8b7e?w=600&q=80',
    'Kids Ankle Socks':         'https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80',
    'Kids Knee Socks':          'https://images.unsplash.com/photo-1582552938357-32b906df40cb?w=600&q=80',
    'Kids Hoodie':              'https://images.unsplash.com/photo-1556821840-3a63f15732ce?w=600&q=80',
    'Kids Zip Hoodie':          'https://images.unsplash.com/photo-1618354691373-d851c5c3a990?w=600&q=80',
    'Kids Joggers':             'https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80',
    'Kids Shorts':              'https://images.unsplash.com/photo-1591195853828-11db59a44f43?w=600&q=80',
}

# Fallback images by category/type if product name not matched
FALLBACK_IMAGES = {
    'T-Shirts':  'https://images.unsplash.com/photo-1581655353564-df123a1eb820?w=600&q=80',
    'Polo':      'https://images.unsplash.com/photo-1598033129183-c4f50c736f10?w=600&q=80',
    'Joggers':   'https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80',
    'Trousers':  'https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80',
    'Belts':     'https://images.unsplash.com/photo-1553062407-98eeb64c6a62?w=600&q=80',
    'Socks':     'https://images.unsplash.com/photo-1586350977771-b3b0abd50c82?w=600&q=80',
    'Jackets':   'https://images.unsplash.com/photo-1495105787522-5334e3ffa0ef?w=600&q=80',
    'Shorts':    'https://images.unsplash.com/photo-1591195853828-11db59a44f43?w=600&q=80',
    'Blouses':   'https://images.unsplash.com/photo-1485462537746-965f33f7f6a7?w=600&q=80',
    'Skirts':    'https://images.unsplash.com/photo-1583496661160-fb5218afa9a0?w=600&q=80',
    'Tops':      'https://images.unsplash.com/photo-1554568218-0f1715e72254?w=600&q=80',
    'Leggings':  'https://images.unsplash.com/photo-1506629082955-511b1aa562c8?w=600&q=80',
    'Jeans':     'https://images.unsplash.com/photo-1541099649105-f69ad21f3246?w=600&q=80',
    'Dresses':   'https://images.unsplash.com/photo-1572804013309-59a88b7e92f1?w=600&q=80',
    'Hoodies':   'https://images.unsplash.com/photo-1556821840-3a63f15732ce?w=600&q=80',
    'Men':       'https://images.unsplash.com/photo-1581655353564-df123a1eb820?w=600&q=80',
    'Women':     'https://images.unsplash.com/photo-1485462537746-965f33f7f6a7?w=600&q=80',
    'Kids':      'https://images.unsplash.com/photo-1622290291468-a28f7a7dc6a8?w=600&q=80',
}

def get_product_image(name, ptype=None, category=None):
    """Return best matching Unsplash image URL for a product."""
    if name in PRODUCT_IMAGES:
        return PRODUCT_IMAGES[name]
    if ptype and ptype in FALLBACK_IMAGES:
        return FALLBACK_IMAGES[ptype]
    if category and category in FALLBACK_IMAGES:
        return FALLBACK_IMAGES[category]
    return 'https://images.unsplash.com/photo-1441986300917-64674bd600d8?w=600&q=80'


SUBCATEGORY_HTML = '''<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ category }} - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
@keyframes fadeIn { from { opacity:0; transform:translateY(10px); } to { opacity:1; transform:translateY(0); } }
.subcat-hero { background: var(--black); padding: 50px 40px; text-align: center; border-bottom: 1px solid #222; }
.subcat-hero h1 { font-family: "Playfair Display", serif; font-size: 48px; color: var(--white); }
.subcat-hero h1 span { color: var(--gold); }
.subcat-hero p { color: #888; margin-top: 8px; font-size: 14px; letter-spacing: 1px; text-transform: uppercase; }
.types-section { padding: 50px 40px; }
.types-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 20px; max-width: 1000px; margin: 0 auto; }
.type-card {
    background: white; border: 1px solid #eee; border-radius: 10px;
    padding: 32px 16px; text-align: center; cursor: pointer;
    transition: all 0.3s; text-decoration: none; color: var(--black);
}
.type-card:hover { border-color: var(--gold); transform: translateY(-4px); box-shadow: 0 12px 30px rgba(0,0,0,0.08); }
.type-card .icon { font-size: 40px; margin-bottom: 12px; }
.type-card .name { font-size: 15px; font-weight: 700; margin-bottom: 4px; }
.type-card .count { font-size: 12px; color: var(--gray); }
.breadcrumb { padding: 16px 40px; font-size: 13px; color: var(--gray); }
.breadcrumb a { color: var(--gold); }
.breadcrumb span { margin: 0 8px; }
</style>
</head>
<body data-logged-in="{{ 'true' if session.get('user') else 'false' }}" data-user-email="{{ session.get('user', '') }}" data-auth-event="{{ 'login' if session.pop('just_logged_in', False) else ('logout' if session.pop('just_logged_out', False) else '') }}">
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Home</a>
        <a href="/store/browse/Men" {% if category=='Men' %}class="active"{% endif %}>Men</a>
        <a href="/store/browse/Women" {% if category=='Women' %}class="active"{% endif %}>Women</a>
        <a href="/store/browse/Kids" {% if category=='Kids' %}class="active"{% endif %}>Kids</a>
        {% if session.get('user') %}
            <a href="/store/profile">My Profile</a>
            <a href="/store/orders">My Orders</a>
        <a href="/store/track">Track</a>
            <a href="/store/settings">Settings</a>
            <a href="/store/logout" style="color:#e74c3c;">Logout</a>
        {% else %}
            <a href="/store/login">Login</a>
        {% endif %}
    </div>
    <button class="cart-btn" onclick="openCart()">🛒 Cart <span class="cart-count">0</span></button>
</nav>

<div class="breadcrumb">
    <a href="/store">Home</a><span>›</span>
    <a href="/store?category={{ category }}">{{ category }}</a><span>›</span>
    Browse Types
</div>

<div class="subcat-hero">
    <h1>{{ emoji }} <span>{{ category }}</span></h1>
    <p>Choose a category to browse</p>
</div>

<div class="types-section">
    <h2 class="section-title" style="margin-bottom:32px;">Shop {{ category }} by <span>Type</span></h2>
    <div class="types-grid">
        {% for t in types %}
        <a href="/store/browse/{{ category }}/{{ t.name }}" class="type-card">
            <div class="icon">{{ t.emoji }}</div>
            <div class="name">{{ t.name }}</div>
            <div class="count">{{ t.count }} item(s)</div>
        </a>
        {% endfor %}
    </div>
</div>

<!-- CART SIDEBAR -->
<div class="cart-overlay" id="cartOverlay" onclick="closeCart()"></div>
<div class="cart-sidebar" id="cartSidebar">
    <div class="cart-header"><h2>Your Cart</h2><button class="cart-close" onclick="closeCart()">×</button></div>
    <div class="cart-items" id="cartItems"></div>
    <div class="cart-footer" id="cartFooter" style="display:none">
        <div class="cart-total"><span>Total</span><span id="cartTotal">$0.00</span></div>
        <button class="checkout-btn" onclick="checkout()">Checkout</button>
    </div>
</div>

<script>''' + STORE_SCRIPT + '''

// Smart scroll - hide search bar on scroll down, show on scroll up
(function(){
  var bar = document.querySelector('.search-filter-bar');
  if(!bar) return;
  var lastY = 0;
  window.addEventListener('scroll', function(){
    var y = window.scrollY;
    if(y > lastY && y > 100){ bar.classList.add('hide-bar'); }
    else { bar.classList.remove('hide-bar'); }
    lastY = y;
  }, {passive:true});
})();
</script>
</body></html>'''

TYPE_PRODUCTS_HTML = '''<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ ptype }} - {{ category }} - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
@keyframes fadeIn { from { opacity:0; transform:translateY(10px); } to { opacity:1; transform:translateY(0); } }
.page-hero { background: var(--black); padding: 40px; text-align: center; }
.page-hero h1 { font-family: "Playfair Display", serif; font-size: 40px; color: var(--white); }
.page-hero h1 span { color: var(--gold); }
.breadcrumb { padding: 16px 40px; font-size: 13px; color: var(--gray); }
.breadcrumb a { color: var(--gold); }
.breadcrumb span { margin: 0 8px; }
</style>
</head>
<body data-logged-in="{{ 'true' if session.get('user') else 'false' }}" data-user-email="{{ session.get('user', '') }}" data-auth-event="{{ 'login' if session.pop('just_logged_in', False) else ('logout' if session.pop('just_logged_out', False) else '') }}">
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Home</a>
        <a href="/store/browse/Men">Men</a>
        <a href="/store/browse/Women">Women</a>
        <a href="/store/browse/Kids">Kids</a>
        {% if session.get('user') %}
            <a href="/store/profile">My Profile</a>
            <a href="/store/orders">My Orders</a>
            <a href="/store/settings">Settings</a>
            <a href="/store/logout" style="color:#e74c3c;">Logout</a>
        {% else %}
            <a href="/store/login">Login</a>
        {% endif %}
    </div>
    <button class="cart-btn" onclick="openCart()">🛒 Cart <span class="cart-count">0</span></button>
</nav>

<div class="breadcrumb">
    <a href="/store">Home</a><span>›</span>
    <a href="/store?category={{ category }}">{{ category }}</a><span>›</span>
    <a href="/store/browse/{{ category }}">All Types</a><span>›</span>
    {{ ptype }}
</div>

<div class="page-hero">
    <h1>{{ te }} <span>{{ ptype }}</span></h1>
</div>

<div class="products-section">
    {% if products %}
    <div class="products-grid">
        {% for p in products %}
        <div class="product-card" {% if p.all_out_of_stock %}style="cursor:not-allowed;position:relative;opacity:0.85;"{% else %}onclick="window.location='/store/product/{{ p.id }}'" style="cursor:pointer;position:relative;"{% endif %} data-type="{{ p.type|lower }}" data-category="{{ p.category|lower }}">
            <button class="wish-btn" data-id="{{ p.id }}" onclick="event.stopPropagation();toggleWishlist({{ p.id }},'{{ p.name }}',{{ p.price }},'{{ p.image if p.image and p.image.startswith('http') else '' }}','{{ p.category }}')">🤍</button>
            <div class="product-img">
                {% if p.image %}
                    {% if p.image.startswith('http') %}
                        <img src="{{ p.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% else %}
                        <img src="data:image/jpeg;base64,{{ p.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% endif %}
                {% else %}
                    {{ emoji(p.category) }}
                {% endif %}
                <span class="product-category">{{ p.category }}</span>
                {% if p.all_out_of_stock %}
                <div style="position:absolute;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;">
                    <span style="background:#dc2626;color:white;font-size:13px;font-weight:900;padding:8px 20px;border-radius:20px;letter-spacing:1.5px;">OUT OF STOCK</span>
                </div>
                {% endif %}
            </div>
            <div class="product-info">
                <div class="product-name">{{ p.name }}
                    {% if p.variant_count > 1 %}<span style="font-size:11px;background:var(--gold);color:var(--black);padding:2px 8px;border-radius:20px;margin-left:6px;font-weight:700;vertical-align:middle;">{{ p.variant_count }} styles</span>{% endif %}
                </div>
                <div style="display:flex;align-items:center;gap:4px;margin-bottom:6px;">
                    <span class="stars" id="stars-{{ p.id }}">★★★★☆</span>
                    <span class="review-count" id="rc-{{ p.id }}"></span>
                </div>
                <div class="product-desc">{{ p.description }}</div>
                <div class="product-footer">
                    <span class="product-price" data-usd="{{ p.price }}">{% if p.variant_count > 1 %}From {% endif %}${{ "%.2f"|format(p.price) }}</span>
                    {% if p.all_out_of_stock %}
                    <button class="add-to-cart" disabled style="opacity:0.4;cursor:not-allowed;background:#dc2626;color:#fff;font-weight:900;letter-spacing:1px;">OUT OF STOCK</button>
                    {% elif p.variant_count > 1 %}
                    <button class="add-to-cart" onclick="event.stopPropagation();window.location='/store/product/{{ p.id }}'" style="background:var(--black);color:var(--gold);">View Styles</button>
                    {% else %}
                    <button class="add-to-cart atc-btn" data-id="{{ p.id }}" data-name="{{ p.name|e }}" data-price="{{ p.price }}" data-emoji="{{ emoji(p.category) }}" onclick="event.stopPropagation();atcClick(this)">Add to Cart</button>
                    {% endif %}
                </div>
            </div>
        </div>
        {% endfor %}
    </div>
    {% else %}
    <div style="text-align:center;padding:80px;color:var(--gray);">
        <div style="font-size:60px;margin-bottom:16px;">👕</div>
        <p>No products found in this category yet.</p>
    </div>
    {% endif %}
</div>

<!-- CART SIDEBAR -->
<div class="cart-overlay" id="cartOverlay" onclick="closeCart()"></div>
<div class="cart-sidebar" id="cartSidebar">
    <div class="cart-header"><h2>Your Cart</h2><button class="cart-close" onclick="closeCart()">×</button></div>
    <div class="cart-items" id="cartItems"></div>
    <div class="cart-footer" id="cartFooter" style="display:none">
        <div class="cart-total"><span>Total</span><span id="cartTotal">$0.00</span></div>
        <button class="checkout-btn" onclick="checkout()">Checkout</button>
    </div>
</div>

<script>''' + STORE_SCRIPT + '''

function getCartCurrency() {
    const RATES = { USD: 1, NGN: 1600, GBP: 0.79, EUR: 0.92, GHS: 15.5 };
    const SYMBOLS = { USD: '$', NGN: '₦', GBP: '£', EUR: '€', GHS: '₵' };
    const saved = JSON.parse(localStorage.getItem('elite_settings') || '{}');
    const currency = saved.currency || 'USD';
    return { rate: RATES[currency] || 1, symbol: SYMBOLS[currency] || '$' };
}
function formatPrice(usdPrice) {
    const { rate, symbol } = getCartCurrency();
    const converted = usdPrice * rate;
    if (rate >= 100) return symbol + converted.toLocaleString(undefined, {maximumFractionDigits: 0});
    return symbol + converted.toFixed(2);
}
</script>
</body></html>'''

HOME_HTML = '''<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
@keyframes fadeIn { from { opacity:0; transform: translateY(10px); } to { opacity:1; transform:translateY(0); } }
</style>
</head>
<body data-logged-in="{{ 'true' if session.get('user') else 'false' }}" data-user-email="{{ session.get('user', '') }}" data-auth-event="{{ 'login' if session.pop('just_logged_in', False) else ('logout' if session.pop('just_logged_out', False) else '') }}">

{% with messages = get_flashed_messages(with_categories=true) %}
  {% if messages %}{% for cat, msg in messages %}
    <div class="flash-msg {{ cat }}">{{ msg }}</div>
  {% endfor %}{% endif %}
{% endwith %}

<div class="promo-banner" id="promoBanner" style="display:none;">
    🚚 <span>Free shipping on orders over <strong>₦50,000</strong></span>
    &nbsp;·&nbsp; 🎉 Use code <strong>ELITE10</strong> for 10% off your first order!
    <button class="promo-close" onclick="dismissPromo()" title="Close">×</button>
</div>

<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <button class="hamburger" onclick="this.nextElementSibling.classList.toggle('open')" aria-label="Menu">
        <span></span><span></span><span></span>
    </button>
    <div class="nav-links">
        <a href="/store" class="active">Home</a>
        <a href="/store/browse/Men">Men</a>
        <a href="/store/browse/Women">Women</a>
        <a href="/store/browse/Kids">Kids</a>
        {% if session.get('user') %}
            <a href="/store/profile">My Profile</a>
            <a href="/store/orders">My Orders</a>
            <a href="/store/wishlist">❤️ Wishlist</a>
            <a href="/store/settings">Settings</a>
            <a href="/store/logout" style="color:#e74c3c;">Logout</a>
        {% else %}
            <a href="/store/login">Login</a>
        {% endif %}
        {% if session.get('store_admin') %}
            <a href="/store/admin" style="color:var(--gold);">Admin</a>
        {% endif %}
    </div>
    <button class="cart-btn" onclick="openCart()">🛒 Cart <span class="cart-count">0</span></button>
</nav>

<div class="hero">
    <div class="hero-slideshow" id="heroSlideshow"></div>
    <div class="hero-content">
        <h1>ELITE<br><span>CLOTH</span><br>STORE</h1>
        <p>Premium Fashion for Everyone</p>
        <div class="hero-btns">
            <a href="/store?category=All" class="btn-gold">Shop Now</a>
            <a href="/store/wishlist" class="btn-outline">❤️ Wishlist <span class="wish-count" style="background:#e74c3c;color:white;border-radius:50%;width:18px;height:18px;font-size:11px;font-weight:700;display:none;align-items:center;justify-content:center;margin-left:4px;">0</span></a>
        </div>
    </div>
</div>
<script>
(function(){
  var imgs=[
    'https://images.unsplash.com/photo-1521572163474-6864f9cf17ab?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1544022613-e87ca75a784a?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1591047139829-d91aecb6caea?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1624378439575-d8705ad7ae80?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1583496661160-fb5218afa9a0?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1596755094514-f87e34085b2c?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1620799140408-edc6dcb6d633?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1551488831-00ddcb6c6bd3?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1503342217505-b0a15ec3261c?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1523381210434-271e8be1f52b?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1516762689617-e1cffcef479d?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1552902865-b72c031ac5ea?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1503344423814-d5e0983a95a5?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1558769132-cb1aea458c5e?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1512436991641-6745cdb1723f?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1525507119028-ed4c629a60a3?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1434389677669-e08b4cac3105?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=600&q=80&auto=format&fit=crop',
    'https://images.unsplash.com/photo-1469334031218-e382a71b716b?w=600&q=80&auto=format&fit=crop',
  ];

  function shuffle(a){var b=a.slice();for(var i=b.length-1;i>0;i--){var j=Math.floor(Math.random()*(i+1));var t=b[i];b[i]=b[j];b[j]=t;}return b;}

  var pool=shuffle(imgs);
  var imgIdx=0;
  var TILES=8; // 4 cols x 2 rows
  var stage=document.getElementById('heroSlideshow');
  if(!stage) return;

  // Build tiles — each tile has two image layers stacked
  var tiles=[];
  for(var i=0;i<TILES;i++){
    var tile=document.createElement('div');
    tile.className='hero-tile';
    // Bottom layer (current image, always visible)
    var bot=document.createElement('div');
    bot.className='hero-tile-img visible';
    bot.style.backgroundImage='url('+pool[imgIdx%pool.length]+')';
    imgIdx++;
    // Top layer (incoming image, starts below)
    var top=document.createElement('div');
    top.className='hero-tile-img';
    top.style.backgroundImage='url('+pool[imgIdx%pool.length]+')';
    imgIdx++;
    tile.appendChild(bot);
    tile.appendChild(top);
    tiles.push({tile:tile, bot:bot, top:top});
    stage.appendChild(tile);
  }

  // Cycle through tiles one at a time, sliding new image in from below
  var tileIdx=0;
  function updateNextTile(){
    var t=tiles[tileIdx];
    // Pre-load new image into top layer (off-screen below)
    if(imgIdx>=pool.length){pool=shuffle(imgs);imgIdx=0;}
    t.top.style.transition='none';
    t.top.style.transform='translateY(100%)';
    t.top.style.backgroundImage='url('+pool[imgIdx%pool.length]+')';
    imgIdx++;
    // Force reflow
    t.top.offsetHeight;
    // Slide top layer up into view
    t.top.style.transition='transform 0.9s cubic-bezier(0.77,0,0.175,1)';
    t.top.style.transform='translateY(0)';
    // After slide completes, make top the new bottom
    setTimeout(function(tile){
      tile.bot.style.backgroundImage=tile.top.style.backgroundImage;
      tile.top.style.transition='none';
      tile.top.style.transform='translateY(100%)';
    }, 950, t);
    // Move to next tile
    tileIdx=(tileIdx+1)%TILES;
  }

  // Update a tile every 500ms — so all 8 tiles cycle smoothly
  setInterval(updateNextTile, 500);
})();
</script>

<div class="categories">
    <h2 class="section-title">Shop by <span>Category</span></h2>
    <div class="cat-grid">
        <a href="/store/browse/Men" class="cat-card">
            <div class="icon">👔</div>
            <h3>Men</h3>
            <p>Shirts, Trousers & More</p>
        </a>
        <a href="/store/browse/Women" class="cat-card">
            <div class="icon">👗</div>
            <h3>Women</h3>
            <p>Dresses, Tops & More</p>
        </a>
        <a href="/store/browse/Kids" class="cat-card">
            <div class="icon">🧒</div>
            <h3>Kids</h3>
            <p>Fun & Comfortable Wear</p>
        </a>
    </div>
</div>

<!-- SEARCH + FILTER BAR -->
<div class="search-filter-bar">
    <div style="position:relative;flex:1;min-width:200px;">
    <input class="sfb-input" id="liveSearch" placeholder="Search products, brands, types..." value="{{ request.args.get('search','') }}" oninput="liveFilter();showSuggestions(this.value)" onblur="setTimeout(()=>hideSuggestions(),200)" autocomplete="off" style="width:100%;">
    <div class="search-suggestions" id="searchSuggestions"></div>
    </div>
    <select class="sfb-select" id="filterCat" onchange="liveFilter()">
        <option value="">All Categories</option>
        <option value="Men" {% if request.args.get('category')=='Men' %}selected{% endif %}>👔 Men</option>
        <option value="Women" {% if request.args.get('category')=='Women' %}selected{% endif %}>👗 Women</option>
        <option value="Kids" {% if request.args.get('category')=='Kids' %}selected{% endif %}>🧒 Kids</option>
    </select>
    <select class="sfb-select" id="filterPrice" onchange="liveFilter()">
        <option value="">Any Price</option>
        <option value="0-20">Under ₦32,000</option>
        <option value="20-40">₦32,000 – ₦64,000</option>
        <option value="40-60">₦64,000 – ₦96,000</option>
        <option value="60-999">Above ₦96,000</option>
    </select>
    <select class="sfb-select" id="filterSort" onchange="liveFilter()">
        <option value="">Sort By</option>
        <option value="price-asc">Price: Low to High</option>
        <option value="price-desc">Price: High to Low</option>
        <option value="name-asc">Name: A–Z</option>
    </select>
    <button class="sfb-clear" id="clearFilters" onclick="clearFilters()">✕ Clear</button>
</div>
<div class="results-count" id="resultsCount"></div>

{% if not request.args.get('search') and not request.args.get('category') and not request.args.get('min_price') %}
<div class="products-section" style="padding-bottom:0;">
    <h2 class="section-title">New <span>Arrivals</span></h2>
    <div class="products-grid" id="newArrivalsGrid">
        {% for p in new_arrivals %}
        <div class="product-card" {% if p.all_out_of_stock %}style="cursor:not-allowed;position:relative;opacity:0.85;"{% else %}onclick="window.location='/store/product/{{ p.id }}'" style="cursor:pointer;position:relative;"{% endif %} data-type="{{ p.type|lower }}" data-category="{{ p.category|lower }}">
            <button class="wish-btn" data-id="{{ p.id }}" onclick="event.stopPropagation();toggleWishlist({{ p.id }},'{{ p.name }}',{{ p.price }},'{{ p.image if p.image and p.image.startswith('http') else '' }}','{{ p.category }}')">🤍</button>
            <div class="product-img">
                {% if p.image %}
                    {% if p.image.startswith('http') %}
                        <img src="{{ p.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% else %}
                        <img src="data:image/jpeg;base64,{{ p.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% endif %}
                {% else %}{{ emoji(p.category) }}{% endif %}
                <span class="product-category">{{ p.category }}</span>
                <span style="position:absolute;top:10px;left:10px;background:#e74c3c;color:white;font-size:10px;font-weight:700;padding:3px 8px;border-radius:20px;letter-spacing:0.5px;">NEW</span>
                {% if p.all_out_of_stock %}
                <div style="position:absolute;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;">
                    <span style="background:#dc2626;color:white;font-size:13px;font-weight:900;padding:8px 20px;border-radius:20px;letter-spacing:1.5px;">OUT OF STOCK</span>
                </div>
                {% endif %}
            </div>
            <div class="product-info">
                <div class="product-name">{{ p.name }}
                    {% if p.variant_count > 1 %}<span style="font-size:11px;background:var(--gold);color:var(--black);padding:2px 8px;border-radius:20px;margin-left:6px;font-weight:700;vertical-align:middle;">{{ p.variant_count }} styles</span>{% endif %}
                </div>
                <div class="product-desc">{{ p.description }}</div>
                <div class="product-footer">
                    <span class="product-price" data-usd="{{ p.price }}">{% if p.variant_count > 1 %}From {% endif %}${{ "%.2f"|format(p.price) }}</span>
                    {% if p.all_out_of_stock %}
                    <button class="add-to-cart" disabled style="opacity:0.4;cursor:not-allowed;background:#dc2626;color:#fff;font-weight:900;letter-spacing:1px;">OUT OF STOCK</button>
                    {% elif p.variant_count > 1 %}
                    <button class="add-to-cart" onclick="event.stopPropagation();window.location='/store/product/{{ p.id }}'" style="background:var(--black);color:var(--gold);">View Styles</button>
                    {% else %}
                    <button class="add-to-cart atc-btn" data-id="{{ p.id }}" data-name="{{ p.name|e }}" data-price="{{ p.price }}" data-emoji="{{ emoji(p.category) }}" onclick="event.stopPropagation();atcClick(this)">Add to Cart</button>
                    {% endif %}
                </div>
            </div>
        </div>
        {% endfor %}
    </div>
</div>
{% endif %}

<div class="products-section">
    <h2 class="section-title">Our <span>Collection</span></h2>
    <div class="filters" style="display:none;">
        <button class="filter-btn {% if not request.args.get('category') or request.args.get('category') == 'All' %}active{% endif %}" onclick="filterProducts('All')">All</button>
        <button class="filter-btn {% if request.args.get('category') == 'Men' %}active{% endif %}" onclick="filterProducts('Men')">Men</button>
        <button class="filter-btn {% if request.args.get('category') == 'Women' %}active{% endif %}" onclick="filterProducts('Women')">Women</button>
        <button class="filter-btn {% if request.args.get('category') == 'Kids' %}active{% endif %}" onclick="filterProducts('Kids')">Kids</button>
        <form method="GET" action="/store" style="display:inline">
            <input class="search-input" name="search" placeholder="🔍 Search products..." value="{{ request.args.get('search', '') }}">
        </form>
    </div>

    <div class="products-grid">
        {% for p in products %}
        <div class="product-card" {% if p.all_out_of_stock %}style="cursor:not-allowed;position:relative;opacity:0.85;"{% else %}onclick="window.location='/store/product/{{ p.id }}'" style="cursor:pointer;position:relative;"{% endif %} data-type="{{ p.type|lower }}" data-category="{{ p.category|lower }}">
            <button class="wish-btn" data-id="{{ p.id }}" onclick="event.stopPropagation();toggleWishlist({{ p.id }},'{{ p.name }}',{{ p.price }},'{{ p.image if p.image and p.image.startswith('http') else '' }}','{{ p.category }}')">🤍</button>
            <div class="product-img">
                {% if p.image %}
                    {% if p.image.startswith('http') %}
                        <img src="{{ p.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% else %}
                        <img src="data:image/jpeg;base64,{{ p.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% endif %}
                {% else %}
                    {{ emoji(p.category) }}
                {% endif %}
                <span class="product-category">{{ p.category }}</span>
                {% if p.all_out_of_stock %}
                <div style="position:absolute;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;">
                    <span style="background:#dc2626;color:white;font-size:13px;font-weight:900;padding:8px 20px;border-radius:20px;letter-spacing:1.5px;">OUT OF STOCK</span>
                </div>
                {% elif p.stock > 0 and p.stock <= 5 and p.variant_count <= 1 %}
                <div style="position:absolute;bottom:8px;left:8px;">
                    <span style="background:#f59e0b;color:white;font-size:10px;font-weight:800;padding:3px 10px;border-radius:20px;">Only {{ p.stock }} left!</span>
                </div>
                {% endif %}
            </div>
            <div class="product-info">
                <div class="product-name">{{ p.name }}{% if p.variant_count > 1 %}<span style="font-size:11px;background:var(--gold);color:var(--black);padding:2px 8px;border-radius:20px;margin-left:6px;font-weight:700;vertical-align:middle;">{{ p.variant_count }} styles</span>{% endif %}</div>
                <div style="display:flex;align-items:center;gap:4px;margin-bottom:6px;">
                    <span class="stars" id="stars-{{ p.id }}">★★★★☆</span>
                    <span class="review-count" id="rc-{{ p.id }}"></span>
                </div>
                <div class="product-desc">{{ p.description }}</div>
                <div class="product-footer">
                    <span class="product-price" data-usd="{{ p.price }}">{% if p.variant_count > 1 %}From {% endif %}${{ "%.2f"|format(p.price) }}</span>
                    {% if p.all_out_of_stock %}
                    <button class="add-to-cart" disabled style="opacity:0.4;cursor:not-allowed;background:#dc2626;color:#fff;font-weight:900;letter-spacing:1px;">OUT OF STOCK</button>
                    {% elif p.variant_count > 1 %}
                    <button class="add-to-cart" onclick="event.stopPropagation();window.location='/store/product/{{ p.id }}'" style="background:var(--black);color:var(--gold);">View Styles</button>
                    {% else %}
                    <button class="add-to-cart atc-btn" data-id="{{ p.id }}" data-name="{{ p.name|e }}" data-price="{{ p.price }}" data-emoji="{{ emoji(p.category) }}" onclick="event.stopPropagation();atcClick(this)">Add to Cart</button>
                    {% endif %}
                </div>
            </div>
        </div>
        {% endfor %}
    </div>
</div>

<!-- CART SIDEBAR -->
<div class="cart-overlay" id="cartOverlay" onclick="closeCart()"></div>
<div class="cart-sidebar" id="cartSidebar">
    <div class="cart-header">
        <h2>Your Cart</h2>
        <button class="cart-close" onclick="closeCart()">×</button>
    </div>
    <div class="cart-items" id="cartItems"></div>
    <div class="cart-footer" id="cartFooter" style="display:none">
        <div class="cart-total"><span>Total</span><span id="cartTotal">$0.00</span></div>
        <button class="checkout-btn" onclick="checkout()">Checkout</button>
    </div>
</div>

<!-- RECENTLY VIEWED -->
<div id="rvSection" class="recently-viewed" style="display:none;">
    <div style="max-width:1200px;margin:0 auto;">
        <h2 style="font-family:'Playfair Display',serif;font-size:24px;margin-bottom:20px;">Recently <span style="color:var(--gold)">Viewed</span></h2>
        <div class="rv-grid" id="recentlyViewed"></div>
    </div>
</div>

<!-- Recently Viewed Section -->
<div id="recentlyViewedSection" style="display:none;padding:40px;background:var(--light);">
    <h2 style="font-family:'Playfair Display',serif;font-size:28px;margin-bottom:24px;text-align:center;">Recently <span style="color:var(--gold);">Viewed</span></h2>
    <div id="recentlyViewedGrid" class="products-grid" style="max-width:1200px;margin:0 auto;"></div>
</div>

<footer>
    <p>© 2026 <span>Elite Cloth Store</span> — Premium Fashion for Everyone</p>
</footer>

<!-- WhatsApp Floating Button -->
<a href="https://wa.me/2348000000000?text=Hello!%20I%20need%20help%20with%20my%20order%20on%20Elite%20Cloth%20Store"
   target="_blank" id="whatsappBtn"
   style="position:fixed;bottom:28px;right:28px;width:56px;height:56px;background:#25D366;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:28px;box-shadow:0 4px 16px rgba(37,211,102,0.4);z-index:300;text-decoration:none;transition:transform 0.2s;"
   onmouseover="this.style.transform='scale(1.1)'" onmouseout="this.style.transform='scale(1)'">
   💬
</a>
<div style="position:fixed;bottom:92px;right:28px;background:#0a0a0a;color:white;padding:6px 12px;border-radius:20px;font-size:12px;font-weight:600;z-index:300;opacity:0;transition:opacity 0.3s;" id="whatsappLabel">Chat with us!</div>
<script>
const wb = document.getElementById('whatsappBtn');
const wl = document.getElementById('whatsappLabel');
if(wb){wb.addEventListener('mouseover',()=>wl.style.opacity='1');wb.addEventListener('mouseout',()=>wl.style.opacity='0');}
</script>

<!-- WHATSAPP BUTTON -->
<a class="wa-btn" href="https://wa.me/2348000000000?text=Hi! I need help with my order on Elite Cloth Store" target="_blank">
    <span class="wa-tooltip">Chat with us</span>
    💬
</a>

<script>''' + STORE_SCRIPT + '''

// ── PROMO BANNER ──
function dismissPromo() {
    document.getElementById('promoBanner').style.display = 'none';
    sessionStorage.setItem('elite_promo_dismissed', '1');
}
(function() {
    if (!sessionStorage.getItem('elite_promo_dismissed')) {
        const b = document.getElementById('promoBanner');
        if (b) b.style.display = 'flex';
    }
})();

// ── LIVE SEARCH & FILTER ──
// ── Search Suggestions ──
let _suggestCache = {};
async function showSuggestions(q) {
    const box = document.getElementById('searchSuggestions');
    if (!box) return;
    q = q.trim();
    if (q.length < 2) { box.style.display='none'; return; }
    if (_suggestCache[q]) { renderSuggestions(_suggestCache[q], box); return; }
    try {
        const res = await fetch('/store/api/suggestions?q=' + encodeURIComponent(q));
        const data = await res.json();
        _suggestCache[q] = data.results;
        renderSuggestions(data.results, box);
    } catch(e) { box.style.display='none'; }
}
function renderSuggestions(results, box) {
    if (!results || results.length === 0) { box.style.display='none'; return; }
    box.innerHTML = results.map(p => `
        <div class="search-suggestion-item" onmousedown="window.location='/store/product/${p.id}'">
            <div class="ssi-img">${p.image && p.image.startsWith('http') ? `<img src="${p.image}">` : (p.image ? `<img src="data:image/jpeg;base64,${p.image}">` : '👕')}</div>
            <div>
                <div class="ssi-name">${p.name}</div>
                <div class="ssi-meta">${p.category} · ${p.type} · ${formatPrice(p.price)}</div>
            </div>
        </div>`).join('');
    box.style.display = 'block';
}
function hideSuggestions() {
    const box = document.getElementById('searchSuggestions');
    if (box) box.style.display = 'none';
}

function liveFilter() {
    const q = document.getElementById('liveSearch').value.toLowerCase().trim();
    const cat = document.getElementById('filterCat').value;
    const price = document.getElementById('filterPrice').value;
    const sort = document.getElementById('filterSort').value;
    const cards = document.querySelectorAll('.product-card');
    const clearBtn = document.getElementById('clearFilters');
    if (q || cat || price || sort) clearBtn.style.display='inline-block';
    else clearBtn.style.display='none';
    let visible = 0;
    const cardArr = Array.from(cards);
    // Sort first
    const grid = document.querySelector('.products-grid');
    if (sort && grid) {
        cardArr.sort((a,b) => {
            const pa = parseFloat(a.querySelector('[data-usd]')?.dataset.usd || 0);
            const pb = parseFloat(b.querySelector('[data-usd]')?.dataset.usd || 0);
            const na = a.querySelector('.product-name')?.textContent || '';
            const nb = b.querySelector('.product-name')?.textContent || '';
            if (sort==='price-asc') return pa-pb;
            if (sort==='price-desc') return pb-pa;
            if (sort==='name-asc') return na.localeCompare(nb);
            return 0;
        });
        cardArr.forEach(c => grid.appendChild(c));
    }
    cardArr.forEach(card => {
        const name = card.querySelector('.product-name')?.textContent.toLowerCase() || '';
        const desc = card.querySelector('.product-desc')?.textContent.toLowerCase() || '';
        const badge = card.querySelector('.product-category')?.textContent || '';
        const usd = parseFloat(card.querySelector('[data-usd]')?.dataset.usd || 0);
        let show = true;
        const ptype = (card.dataset.type || '').toLowerCase();
        const pcat = (card.dataset.category || '').toLowerCase();
        if (q && !name.includes(q) && !desc.includes(q) && !ptype.includes(q) && !pcat.includes(q)) show = false;
        if (cat && badge !== cat) show = false;
        if (price) {
            const [min,max] = price.split('-').map(Number);
            if (usd < min || usd > max) show = false;
        }
        card.style.display = show ? 'block' : 'none';
        if (show) visible++;
    });
    const rc = document.getElementById('resultsCount');
    if (rc) rc.textContent = (q||cat||price) ? `Showing ${visible} product${visible!==1?'s':''}`  : '';
}

function clearFilters() {
    document.getElementById('liveSearch').value='';
    document.getElementById('filterCat').value='';
    document.getElementById('filterPrice').value='';
    document.getElementById('filterSort').value='';
    document.getElementById('clearFilters').style.display='none';
    document.querySelectorAll('.product-card').forEach(c => c.style.display='block');
    document.getElementById('resultsCount').textContent='';
}

document.addEventListener('DOMContentLoaded', () => { initWishButtons(); renderRecentlyViewed(); loadReviews(); });

// ── LOAD REVIEW STARS FROM LOCALSTORAGE ──
function loadReviews() {
    // Collect all product IDs visible on page
    const ids = [];
    document.querySelectorAll('.stars[id^="stars-"]').forEach(el => {
        ids.push(el.id.replace('stars-',''));
    });
    if (!ids.length) return;
    fetch('/store/api/bulk-reviews?ids=' + ids.join(','))
    .then(r => r.json())
    .then(data => {
        ids.forEach(id => {
            const info = data[id];
            const starEl = document.getElementById('stars-' + id);
            const rcEl = document.getElementById('rc-' + id);
            if (info && info.count > 0) {
                if (starEl) starEl.innerHTML = getStarHTML(info.avg);
                if (rcEl) rcEl.textContent = '(' + info.count + ')';
            } else {
                if (starEl) starEl.style.color = '#ddd';
                if (rcEl) rcEl.textContent = '';
            }
        });
    }).catch(() => {});
}

function getStarHTML(rating) {
    let s = '';
    for(let i=1;i<=5;i++) s += i<=Math.round(rating) ? '★' : '☆';
    return s;
}

// ── Recently Viewed ──
(function loadRecentlyViewed() {
    const viewed = JSON.parse(localStorage.getItem('elite_viewed') || '[]');
    if(viewed.length === 0) return;
    const saved = JSON.parse(localStorage.getItem('elite_settings') || '{}');
    const RATES = {USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5};
    const SYMBOLS = {USD:'$',NGN:'₦',GBP:'£',EUR:'€',GHS:'₵'};
    const rate = RATES[saved.currency] || 1;
    const symbol = SYMBOLS[saved.currency] || '$';
    fetch('/store/api/products?ids=' + viewed.join(','))
        .then(r => r.json())
        .then(products => {
            if(!products.length) return;
            const section = document.getElementById('recentlyViewedSection');
            const grid = document.getElementById('recentlyViewedGrid');
            if(!section || !grid) return;
            section.style.display = 'block';
            grid.innerHTML = products.map(p => {
                const price = rate >= 100 ? symbol + (p.price * rate).toLocaleString(undefined,{maximumFractionDigits:0}) : symbol + (p.price * rate).toFixed(2);
                return `<div class="product-card" onclick="window.location='/store/product/${p.id}'" style="cursor:pointer;">
                    <div class="product-img">
                        ${p.image ? `<img src="${p.image}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">` : '👕'}
                        <span class="product-category">${p.category}</span>
                    </div>
                    <div class="product-info">
                        <div class="product-name">${p.name}</div>
                        <div class="product-desc">${p.description}</div>
                        <div class="product-footer">
                            <span class="product-price">${price}</span>
                            <button class="add-to-cart atc-btn" data-id="${p.id}" data-name="${p.name.replace(/"/g,'&quot;')}" data-price="${p.price}" data-emoji="👕" onclick="event.stopPropagation();atcClick(this)">Add to Cart</button>
                        </div>
                    </div>
                </div>`;
            }).join('');
        }).catch(() => {});
})();

// ── Apply saved settings on every page load ──
(function() {
    const saved = JSON.parse(localStorage.getItem('elite_settings') || '{}');

    // THEMES
    const THEMES = {
        dark:   { '--black':'#0a0a0a', '--white':'#fafafa', '--gold':'#c9a84c', '--gold-light':'#e8c97a', '--gray':'#888', '--light':'#f5f5f0' },
        light:  { '--black':'#1a1a1a', '--white':'#ffffff', '--gold':'#b8860b', '--gold-light':'#daa520', '--gray':'#666', '--light':'#f0f0f0' },
        blue:   { '--black':'#0f172a', '--white':'#f0f7ff', '--gold':'#38bdf8', '--gold-light':'#7dd3fc', '--gray':'#94a3b8', '--light':'#e0f2fe' },
        green:  { '--black':'#052e16', '--white':'#f0fdf4', '--gold':'#22c55e', '--gold-light':'#86efac', '--gray':'#6b7280', '--light':'#dcfce7' },
        purple: { '--black':'#1e0533', '--white':'#faf5ff', '--gold':'#a855f7', '--gold-light':'#d8b4fe', '--gray':'#9ca3af', '--light':'#f3e8ff' },
        red:    { '--black':'#1a0000', '--white':'#fff5f5', '--gold':'#ef4444', '--gold-light':'#fca5a5', '--gray':'#9ca3af', '--light':'#fee2e2' },
        pink:   { '--black':'#500724', '--white':'#fff0f6', '--gold':'#ec4899', '--gold-light':'#f9a8d4', '--gray':'#9ca3af', '--light':'#fce7f3' },
        mono:   { '--black':'#18181b', '--white':'#fafafa', '--gold':'#a1a1aa', '--gold-light':'#d4d4d8', '--gray':'#71717a', '--light':'#f4f4f5' },
    };
    if (saved.theme && THEMES[saved.theme]) {
        const t = THEMES[saved.theme];
        Object.entries(t).forEach(([k, v]) => document.documentElement.style.setProperty(k, v));
    }

    // FONT SIZE
    const fontSizes = { small: '13px', medium: '16px', large: '19px' };
    if (saved.font && fontSizes[saved.font]) {
        document.body.style.fontSize = fontSizes[saved.font];
    }

    // CURRENCY - update all prices on page
    const RATES = { USD: 1, NGN: 1600, GBP: 0.79, EUR: 0.92, GHS: 15.5 };
    const SYMBOLS = { USD: '$', NGN: '₦', GBP: '£', EUR: '€', GHS: '₵' };
    if (saved.currency && saved.currency !== 'USD') {
        const rate = RATES[saved.currency] || 1;
        const symbol = SYMBOLS[saved.currency] || '$';
        document.addEventListener('DOMContentLoaded', () => {
            document.querySelectorAll('.product-price').forEach(el => {
                const usd = parseFloat(el.dataset.usd || el.textContent.replace('$',''));
                el.dataset.usd = usd;
                el.textContent = symbol + (usd * rate).toLocaleString(undefined, {maximumFractionDigits: 0});
            });
        });
    }
})();
</script>
</body></html>'''

WISHLIST_HTML = '''<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>My Wishlist - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
.wish-wrap{max-width:1100px;margin:40px auto;padding:0 24px;}
.wish-wrap h1{font-family:"Playfair Display",serif;font-size:32px;margin-bottom:28px;}
.wish-wrap h1 span{color:var(--gold);}
.empty-wish{text-align:center;padding:80px 20px;color:var(--gray);}
.empty-wish .icon{font-size:64px;margin-bottom:16px;}
</style></head>
<body data-logged-in="true" data-user-email="{{ session.get('user', '') }}" data-auth-event="{{ 'login' if session.pop('just_logged_in', False) else ('logout' if session.pop('just_logged_out', False) else '') }}">
<nav>
  <a href="/store" class="nav-logo">ELITE CLOTH</a>
  <div class="nav-links">
    <a href="/store">Home</a>
    <a href="/store/wishlist" class="active" style="color:var(--gold);">Wishlist</a>
    <a href="/store/orders">My Orders</a>
    <a href="/store/logout" style="color:#e74c3c;">Logout</a>
  </div>
  <button class="cart-btn" onclick="openCart()">🛒 Cart <span class="cart-count">0</span></button>
</nav>
<div class="wish-wrap">
  {% with messages = get_flashed_messages(with_categories=true) %}
    {% if messages %}{% for cat,msg in messages %}<div class="flash-msg {{cat}}" style="border-radius:8px;margin-bottom:16px;">{{msg}}</div>{% endfor %}{% endif %}
  {% endwith %}
  <h1>My <span>Wishlist</span> ❤️</h1>
  {% if products %}
  <div class="products-grid">
    {% for p in products %}
    <div class="product-card" onclick="window.location='/store/product/{{p.id}}'" style="cursor:pointer;">
      <div class="product-img">
        {% if p.image %}{% if p.image.startswith('http') %}<img src="{{p.image}}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
        {% else %}<img src="data:image/jpeg;base64,{{p.image}}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">{% endif %}
        {% else %}{{emoji(p.category)}}{% endif %}
        <span class="product-category">{{p.category}}</span>
      </div>
      <div class="product-info">
        <div class="product-name">{{p.name}}</div>
        <div class="product-desc">{{p.description}}</div>
        <div class="product-footer">
          <span class="product-price" data-usd="{{p.price}}">${{"%.2f"|format(p.price)}}</span>
          <button class="add-to-cart atc-btn" data-id="{{p.id}}" data-name="{{p.name|e}}" data-price="{{p.price}}" data-emoji="{{emoji(p.category)}}" onclick="event.stopPropagation();atcClick(this)">Add to Cart</button>
        </div>
        <button onclick="event.stopPropagation();removeWish({{p.id}},this)" style="margin-top:8px;width:100%;padding:7px;border:1.5px solid #fee2e2;border-radius:6px;background:#fff5f5;color:#dc2626;font-size:13px;font-weight:600;cursor:pointer;font-family:DM Sans,sans-serif;">❌ Remove from Wishlist</button>
      </div>
    </div>
    {% endfor %}
  </div>
  {% else %}
  <div class="empty-wish">
    <div class="icon">🤍</div>
    <p style="font-size:18px;font-weight:600;margin-bottom:8px;">Your wishlist is empty</p>
    <p style="margin-bottom:24px;">Tap the 🤍 on any product to save it here</p>
    <a href="/store" class="btn-gold">Start Shopping</a>
  </div>
  {% endif %}
</div>
<div class="cart-overlay" id="cartOverlay" onclick="closeCart()"></div>
<div class="cart-sidebar" id="cartSidebar">
  <div class="cart-header"><h2>Your Cart</h2><button class="cart-close" onclick="closeCart()">×</button></div>
  <div class="cart-items" id="cartItems"></div>
  <div class="cart-footer" id="cartFooter" style="display:none">
    <div class="cart-total"><span>Total</span><span id="cartTotal">$0.00</span></div>
    <button class="checkout-btn" onclick="checkout()">Checkout</button>
  </div>
</div>
<script>''' + STORE_SCRIPT + '''
(function(){
  const saved = JSON.parse(localStorage.getItem('elite_settings')||'{}');
  const cur = saved.currency || 'USD';
  const RATES={USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5};
  const SYMBOLS={USD:'$',NGN:'₦',GBP:'£',EUR:'€',GHS:'₵'};
  const rate = RATES[cur]||1, sym = SYMBOLS[cur]||'$';
  document.querySelectorAll('[data-usd]').forEach(el=>{
    const usd = parseFloat(el.dataset.usd);
    if(!isNaN(usd)) el.textContent = rate>=100 ? sym+Math.round(usd*rate).toLocaleString() : sym+(usd*rate).toFixed(2);
  });
})();
function removeWish(pid, btn) {
  fetch('/store/wishlist/toggle/'+pid, {method:'POST'})
    .then(r=>r.json()).then(d=>{ if(d.success){ btn.closest('.product-card').remove(); showToast('Removed from wishlist'); }});
}
</script>
</body></html>'''

# ── ORDER TRACKING PAGE ──
TRACKING_HTML = '''<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Track Order #{{order.id}} - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
.track-wrap{max-width:700px;margin:40px auto;padding:0 24px;}
.track-wrap h1{font-family:"Playfair Display",serif;font-size:28px;margin-bottom:28px;}
.track-wrap h1 span{color:var(--gold);}
.track-card{background:white;border:1px solid #eee;border-radius:12px;overflow:hidden;margin-bottom:24px;}
.track-header{background:var(--black);padding:20px 24px;display:flex;justify-content:space-between;align-items:center;}
.track-header .oid{color:var(--gold);font-family:"Playfair Display",serif;font-size:18px;}
.track-header .status-badge{padding:4px 14px;border-radius:20px;font-size:12px;font-weight:700;}
.track-body{padding:24px;}
.progress-bar{display:flex;justify-content:space-between;position:relative;margin-bottom:36px;padding:0 10px;}
.progress-bar::before{content:'';position:absolute;top:20px;left:10%;right:10%;height:3px;background:#eee;z-index:0;}
.progress-fill{position:absolute;top:20px;left:10%;height:3px;background:var(--gold);z-index:1;transition:width 0.5s ease;}
.step{display:flex;flex-direction:column;align-items:center;gap:8px;z-index:2;flex:1;}
.step-dot{width:42px;height:42px;border-radius:50%;background:#eee;display:flex;align-items:center;justify-content:center;font-size:18px;border:3px solid #eee;transition:all 0.3s;}
.step-dot.done{background:var(--gold);border-color:var(--gold);}
.step-dot.active{background:var(--black);border-color:var(--black);box-shadow:0 0 0 4px rgba(201,168,76,0.2);}
.step-label{font-size:11px;font-weight:600;text-align:center;color:var(--gray);}
.step-label.done,.step-label.active{color:var(--black);}
.items-list{background:var(--light);border-radius:8px;padding:16px;}
.items-list .lbl{font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:var(--gray);font-weight:700;margin-bottom:10px;}
.order-item-row{display:flex;justify-content:space-between;font-size:14px;padding:4px 0;}
</style></head>
<body>
<nav>
  <a href="/store" class="nav-logo">ELITE CLOTH</a>
  <div class="nav-links">
    <a href="/store">Home</a>
    <a href="/store/orders" class="active">My Orders</a>
    <a href="/store/logout" style="color:#e74c3c;">Logout</a>
  </div>
  <button class="cart-btn" onclick="window.location='/store'">🛒 Shop</button>
</nav>
<div class="track-wrap">
  <a href="/store/orders" style="color:var(--gold);font-size:13px;font-weight:600;">← Back to Orders</a>
  <h1 style="margin-top:16px;">Track Order <span>#{{order.id}}</span></h1>

  <div class="track-card">
    <div class="track-header">
      <span class="oid">Order #{{order.id}}</span>
      <span class="track-header" style="background:
        {%if order.status=='delivered'%}#dcfce7;color:#166534;
        {%elif order.status=='shipped'%}#dbeafe;color:#1e40af;
        {%elif order.status=='processing'%}#fef9c3;color:#854d0e;
        {%else%}#f0fdf4;color:#166534;{%endif%}
        padding:4px 14px;border-radius:20px;font-size:12px;font-weight:700;">
        {{order.status|upper}}
      </span>
    </div>
    <div class="track-body">
      <!-- Progress Steps -->
      {% set steps = ['confirmed','processing','shipped','delivered'] %}
      {% set step_icons = ['✅','📦','🚚','🎉'] %}
      {% set step_labels = ['Order Confirmed','Processing','Shipped','Delivered'] %}
      {% set current = steps.index(order.status) if order.status in steps else 0 %}
      <div class="progress-bar">
        <div class="progress-fill" id="progressFill"></div>
        {% for i in range(4) %}
        <div class="step">
          <div class="step-dot {%if i<=current%}{%if i==current%}active{%else%}done{%endif%}{%endif%}">
            {{step_icons[i]}}
          </div>
          <div class="step-label {%if i<=current%}{%if i==current%}active{%else%}done{%endif%}{%endif%}">
            {{step_labels[i]}}
          </div>
        </div>
        {% endfor %}
      </div>

      <!-- Status message -->
      <div style="text-align:center;margin-bottom:24px;padding:16px;background:var(--light);border-radius:8px;">
        {% if order.status=='confirmed' %}
          <div style="font-size:24px;margin-bottom:6px;">✅</div>
          <div style="font-weight:700;margin-bottom:4px;">Order Confirmed!</div>
          <div style="font-size:13px;color:var(--gray);">We've received your order and are preparing it.</div>
        {% elif order.status=='processing' %}
          <div style="font-size:24px;margin-bottom:6px;">📦</div>
          <div style="font-weight:700;margin-bottom:4px;">Being Packed</div>
          <div style="font-size:13px;color:var(--gray);">Your items are being carefully packed.</div>
        {% elif order.status=='shipped' %}
          <div style="font-size:24px;margin-bottom:6px;">🚚</div>
          <div style="font-weight:700;margin-bottom:4px;">On the Way!</div>
          <div style="font-size:13px;color:var(--gray);">Your order is out for delivery. Expected: 1–3 days.</div>
        {% elif order.status=='delivered' %}
          <div style="font-size:24px;margin-bottom:6px;">🎉</div>
          <div style="font-weight:700;margin-bottom:4px;">Delivered!</div>
          <div style="font-size:13px;color:var(--gray);">Your order has been delivered. Enjoy!</div>
        {% else %}
          <div style="font-size:13px;color:var(--gray);">Status: {{order.status}}</div>
        {% endif %}
      </div>

      <!-- Items -->
      <div class="items-list">
        <div class="lbl">Items in this order</div>
        {% for item in order.order_items %}
        <div class="order-item-row">
          <span>
            {{item.name}} × {{item.qty}}
            <div style="font-size:11px;color:#888;font-weight:400;margin-top:2px;">{% if item.size %}Size: {{ item.size }}{% endif %}{% if item.size and item.desc %} · {% endif %}{% if item.desc %}{{ item.desc }}{% endif %}</div>
          </span>
          <span style="font-weight:700;color:var(--gold);" data-usd="{{ item.price * item.qty }}">${{ "%.2f"|format(item.price * item.qty) }}</span>
        </div>
        {% endfor %}
        <div style="border-top:1px solid #ddd;margin-top:10px;padding-top:10px;display:flex;justify-content:space-between;font-weight:700;">
          <span>Total</span><span style="color:var(--gold);" data-usd="{{ order.total }}">${{ "%.2f"|format(order.total) }}</span>
        </div>
      </div>
      <div style="margin-top:16px;font-size:12px;color:var(--gray);text-align:center;">Ordered on {{order.created_at}}</div>
    </div>
  </div>
  <a href="/store" class="btn-gold" style="display:inline-block;margin-top:8px;">Continue Shopping</a>
</div>
<script>
  // Apply correct currency BEFORE paint to avoid $ flash
  (function() {
    const RATES = {USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5};
    const SYMBOLS = {USD:'$',NGN:'₦',GBP:'£',EUR:'€',GHS:'₵'};
    const saved = JSON.parse(localStorage.getItem('elite_settings') || '{}');
    const cur = saved.currency || 'USD';
    const rate = RATES[cur] || 1;
    const sym = SYMBOLS[cur] || '$';
    function convertPrices() {
      document.querySelectorAll('[data-usd]').forEach(function(el) {
        const usd = parseFloat(el.getAttribute('data-usd'));
        const val = usd * rate;
        el.textContent = rate >= 100 ? sym + val.toLocaleString(undefined,{maximumFractionDigits:0}) : sym + val.toFixed(2);
        el.style.visibility = 'visible';
      });
    }
    // Hide all price elements immediately so $ never shows
    document.querySelectorAll('[data-usd]').forEach(function(el) { el.style.visibility = 'hidden'; });
    // Run immediately and again after DOM ready to catch all elements
    document.addEventListener('DOMContentLoaded', convertPrices);
    if (document.readyState !== 'loading') convertPrices();
  })();
  // Animate progress bar
  const steps = ['confirmed','processing','shipped','delivered'];
  const status = '{{order.status}}';
  const idx = steps.indexOf(status);
  const pct = idx <= 0 ? 0 : (idx / 3) * 80;
  document.addEventListener('DOMContentLoaded', function() {
    document.getElementById('progressFill').style.width = pct + '%';
  });
</script>
</body></html>'''

# ── WISHLIST ROUTES ──
@app.route('/store/wishlist')
def store_wishlist():
    if 'user' not in session:
        flash('Please login to view your wishlist.', 'error')
        return redirect(url_for('login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT DISTINCT product_id FROM wishlist WHERE user_email = ?', (session['user'],))
    pids = list(set(r[0] for r in c.fetchall()))
    conn.close()
    products = [p for p in get_products() if p['id'] in pids]
    return render_template_string(WISHLIST_HTML, products=products, emoji=product_emoji)

@app.route('/store/wishlist/toggle/<int:pid>', methods=['POST'])
def toggle_wishlist(pid):
    if 'user' not in session:
        return jsonify({'success': False, 'msg': 'Login required'})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('CREATE TABLE IF NOT EXISTS wishlist (id SERIAL PRIMARY KEY, user_email TEXT, product_id INTEGER, added_at TEXT, UNIQUE(user_email, product_id))' if DATABASE_URL else 'CREATE TABLE IF NOT EXISTS wishlist (id INTEGER PRIMARY KEY AUTOINCREMENT, user_email TEXT, product_id INTEGER, added_at TEXT, UNIQUE(user_email, product_id))')
        c.execute('INSERT INTO wishlist (user_email, product_id, added_at) VALUES (?,?,?)',
                  (session['user'], pid, datetime.now().strftime('%Y-%m-%d %H:%M')))
        conn.commit()
        action = 'added'
    except:
        c.execute('DELETE FROM wishlist WHERE user_email=? AND product_id=?', (session['user'], pid))
        conn.commit()
        action = 'removed'
    conn.close()
    return jsonify({'success': True, 'action': action, 'wishlisted': action == 'added'})

@app.route('/store/wishlist/check/<int:pid>')
def check_wishlist(pid):
    if 'user' not in session:
        return jsonify({'wishlisted': False})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT id FROM wishlist WHERE user_email=? AND product_id=?', (session['user'], pid))
        exists = c.fetchone() is not None
    except:
        exists = False
    conn.close()
    return jsonify({'wishlisted': exists})

@app.route('/store/wishlist/ids')
def wishlist_ids():
    if 'user' not in session:
        return jsonify({'ids': []})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        # Remove duplicates in DB first, keep only latest entry per product
        c.execute('''DELETE FROM wishlist WHERE id NOT IN (
            SELECT MAX(id) FROM wishlist WHERE user_email=? GROUP BY product_id
        ) AND user_email=?''', (session['user'], session['user']))
        conn.commit()
        c.execute('SELECT DISTINCT product_id FROM wishlist WHERE user_email=?', (session['user'],))
        ids = list(set(r[0] for r in c.fetchall()))
    except:
        ids = []
    conn.close()
    return jsonify({'ids': ids})

@app.route('/store/wishlist/clear', methods=['POST'])
def clear_wishlist():
    if 'user' not in session:
        return jsonify({'success': False})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('DELETE FROM wishlist WHERE user_email=?', (session['user'],))
        conn.commit()
    except:
        pass
    conn.close()
    return jsonify({'success': True})

# ── REVIEWS ROUTES ──
@app.route('/store/review/<int:pid>', methods=['POST'])
def store_add_review(pid):
    if 'user' not in session:
        return jsonify({'success': False, 'msg': 'Login required'})
    rating = int(request.form.get('rating', 5))
    comment = request.form.get('comment', '').strip()
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('CREATE TABLE IF NOT EXISTS reviews (id SERIAL PRIMARY KEY, product_id INTEGER, user_email TEXT, rating INTEGER, comment TEXT, created_at TEXT)' if DATABASE_URL else 'CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER, user_email TEXT, rating INTEGER, comment TEXT, created_at TEXT)')
        # One review per user per product
        c.execute('SELECT id FROM reviews WHERE user_email=? AND product_id=?', (session['user'], pid))
        if c.fetchone():
            c.execute('UPDATE reviews SET rating=?, comment=?, created_at=? WHERE user_email=? AND product_id=?',
                      (rating, comment, datetime.now().strftime('%Y-%m-%d %H:%M'), session['user'], pid))
        else:
            c.execute('INSERT INTO reviews (product_id, user_email, rating, comment, created_at) VALUES (?,?,?,?,?)',
                      (pid, session['user'], rating, comment, datetime.now().strftime('%Y-%m-%d %H:%M')))
        conn.commit()
    except Exception as e:
        conn.close()
        return jsonify({'success': False, 'msg': str(e)})
    conn.close()
    flash('Review submitted! ⭐', 'success')
    return redirect(url_for('store_product_detail', pid=pid))

@app.route('/store/api/size-stock/<int:pid>')
def get_size_stock(pid):
    """Return per-size stock for a product. Auto-initialises sizes if missing."""
    SIZES = ['XS','S','M','L','XL','XXL']
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Get current product total stock as reference
    c.execute('SELECT stock FROM products WHERE id=?', (pid,))
    pr = c.fetchone()
    total_stock = pr[0] if pr else 0
    # Get existing size stocks
    c.execute('SELECT size, stock FROM product_size_stock WHERE product_id=?', (pid,))
    rows = c.fetchall()
    existing = {r[0]: r[1] for r in rows}
    # If no size stock set yet, distribute evenly from total
    if not existing:
        per_size = max(0, total_stock // len(SIZES))
        remainder = total_stock - per_size * len(SIZES)
        for i, sz in enumerate(SIZES):
            s = per_size + (1 if i < remainder else 0)
            try:
                c.execute('INSERT INTO product_size_stock (product_id, size, stock) VALUES (?,?,?)', (pid, sz, s))
            except: pass
        conn.commit()
        c.execute('SELECT size, stock FROM product_size_stock WHERE product_id=?', (pid,))
        rows = c.fetchall()
        existing = {r[0]: r[1] for r in rows}
    conn.close()
    result = {sz: existing.get(sz, 0) for sz in SIZES}
    return jsonify(result)

@app.route('/store/api/size-stock/<int:pid>/set', methods=['POST'])
def set_size_stock(pid):
    """Admin: set stock for a specific size."""
    if not session.get('store_admin'):
        return jsonify({'success': False})
    data = request.get_json()
    size = data.get('size')
    stock = int(data.get('stock', 0))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('INSERT INTO product_size_stock (product_id, size, stock) VALUES (?,?,?) ON CONFLICT(product_id,size) DO UPDATE SET stock=?',
                  (pid, size, stock, stock)) if DATABASE_URL else None
        if not DATABASE_URL:
            c.execute('INSERT OR REPLACE INTO product_size_stock (product_id, size, stock) VALUES (?,?,?)', (pid, size, stock))
    except Exception as e:
        conn.close()
        return jsonify({'success': False, 'error': str(e)})
    # Update total product stock to sum of all sizes
    c.execute('SELECT SUM(stock) FROM product_size_stock WHERE product_id=?', (pid,))
    total = c.fetchone()[0] or 0
    c.execute('UPDATE products SET stock=? WHERE id=?', (total, pid))
    conn.commit(); conn.close()
    return jsonify({'success': True, 'total': total})

@app.route('/store/api/bulk-reviews')
def store_bulk_reviews():
    ids_str = request.args.get('ids', '')
    if not ids_str:
        return jsonify({})
    try:
        ids = [int(i) for i in ids_str.split(',') if i.strip().isdigit()]
    except:
        return jsonify({})
    if not ids:
        return jsonify({})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    placeholders = ','.join('?' * len(ids))
    c.execute(f'SELECT product_id, AVG(rating), COUNT(*) FROM reviews WHERE product_id IN ({placeholders}) GROUP BY product_id', ids)
    rows = c.fetchall()
    conn.close()
    result = {}
    for r in rows:
        result[str(r[0])] = {'avg': round(r[1], 1), 'count': r[2]}
    return jsonify(result)

@app.route('/store/reviews/<int:pid>')
def get_reviews(pid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('''SELECT r.rating, r.comment, r.created_at, u.name
                      FROM reviews r LEFT JOIN users u ON r.user_email = u.email
                      WHERE r.product_id = ? ORDER BY r.id DESC''', (pid,))
        rows = c.fetchall()
    except:
        rows = []
    conn.close()
    reviews = [{'rating': r[0], 'comment': r[1], 'created_at': r[2], 'name': r[3] or 'Anonymous'} for r in rows]
    avg = round(sum(r['rating'] for r in reviews) / len(reviews), 1) if reviews else 0
    return jsonify({'reviews': reviews, 'avg': avg, 'count': len(reviews)})

# ── ORDER TRACKING ──
@app.route('/store/order-confirmed/<int:oid>')
def store_order_confirmed(oid):
    if 'user' not in session:
        return redirect(url_for('login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    ph = '%s' if DATABASE_URL else '?'
    try:
        c.execute(f'SELECT id, items, total, status, created_at, payment_method FROM orders WHERE id={ph} AND user_email={ph}', (oid, session['user']))
        r = c.fetchone()
        payment_method = r[5] if r and r[5] else 'Card'
    except:
        try:
            c.execute(f'SELECT id, items, total, status, created_at FROM orders WHERE id={ph} AND user_email={ph}', (oid, session['user']))
            r = c.fetchone()
        except:
            r = None
        payment_method = 'Card'
    conn.close()
    if not r:
        return redirect(url_for('store_orders'))
    import json as _j
    try: items = _j.loads(r[1])
    except: items = []
    if isinstance(items, str):
        try: items = _j.loads(items)
        except: items = []

    # Build items HTML in Python — no Jinja2 needed
    items_html = ''
    for item in items:
        size_part = f"Size: {item.get('size','')}" if item.get('size') else ''
        desc_part = item.get('desc','') or ''
        meta = ' · '.join(filter(None,[size_part, desc_part]))
        meta_html = f'<div class="item-meta">{meta}</div>' if meta else ''
        price = item.get('price',0) * item.get('qty',1)
        items_html += f'''<div class="item-row">
          <div>
            <div class="item-name">{item.get("name","?")} &times; {item.get("qty",1)}</div>
            {meta_html}
          </div>
          <div class="item-price" data-usd="{price}">${price:.2f}</div>
        </div>'''

    pay_icon = {'Bank Transfer':'🏦','PayPal':'🅿️','USSD':'📱','Crypto':'₿','Cash on Delivery':'💵'}.get(payment_method,'💳')

    html = f'''<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Order Confirmed — Elite Cloth Store</title>
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@700&family=DM+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
*{{margin:0;padding:0;box-sizing:border-box;}}
body{{font-family:"DM Sans",sans-serif;background:#f5f5f0;color:#0a0a0a;min-height:100vh;}}
nav{{background:#0a0a0a;padding:0 40px;display:flex;align-items:center;justify-content:space-between;height:70px;}}
.nav-logo{{font-family:"Playfair Display",serif;font-size:22px;color:#c9a84c;letter-spacing:2px;text-decoration:none;}}
.nav-links{{display:flex;gap:28px;}}
.nav-links a{{color:#ccc;font-size:14px;text-decoration:none;}}
.cart-btn{{background:#c9a84c;color:#0a0a0a;padding:8px 20px;border-radius:4px;font-weight:700;font-size:13px;text-decoration:none;}}
.wrap{{max-width:600px;margin:40px auto;padding:0 20px 60px;}}
.hero-card{{text-align:center;padding:48px 24px 32px;background:white;border-radius:16px;border:1px solid #eee;margin-bottom:20px;box-shadow:0 4px 24px rgba(0,0,0,0.06);}}
.big-icon{{font-size:72px;margin-bottom:16px;display:block;animation:bounce 0.6s ease;}}
@keyframes bounce{{0%{{transform:scale(0.5);opacity:0;}}70%{{transform:scale(1.1);}}100%{{transform:scale(1);opacity:1;}}}}
.title{{font-family:"Playfair Display",serif;font-size:28px;font-weight:700;margin-bottom:8px;}}
.sub{{color:#888;font-size:14px;margin-bottom:24px;}}
.badge{{display:inline-flex;align-items:center;gap:8px;background:#f0fdf4;border:1.5px solid #bbf7d0;color:#166534;padding:10px 20px;border-radius:30px;font-size:13px;font-weight:600;margin-bottom:12px;}}
.chip{{display:inline-flex;align-items:center;gap:6px;background:#f5f5f0;border-radius:20px;padding:6px 14px;font-size:12px;font-weight:600;color:#444;margin-top:10px;}}
.steps{{display:flex;gap:8px;margin-bottom:20px;}}
.step{{flex:1;background:white;border:1px solid #eee;border-radius:10px;padding:14px 10px;text-align:center;}}
.step-icon{{font-size:24px;margin-bottom:6px;}}
.step-lbl{{font-size:11px;font-weight:600;color:#444;}}
.step-desc{{font-size:10px;color:#888;margin-top:2px;}}
.order-card{{background:white;border:1px solid #eee;border-radius:12px;overflow:hidden;margin-bottom:16px;box-shadow:0 2px 12px rgba(0,0,0,0.04);}}
.card-hdr{{background:#0a0a0a;color:white;padding:14px 20px;display:flex;justify-content:space-between;align-items:center;}}
.oid{{font-family:"Playfair Display",serif;font-size:16px;color:#c9a84c;}}
.card-body{{padding:20px;}}
.item-row{{display:flex;justify-content:space-between;align-items:flex-start;padding:10px 0;border-bottom:1px solid #f5f5f5;}}
.item-row:last-child{{border-bottom:none;}}
.item-name{{font-size:14px;font-weight:600;}}
.item-meta{{font-size:12px;color:#888;margin-top:2px;}}
.item-price{{font-size:14px;font-weight:700;color:#c9a84c;white-space:nowrap;margin-left:12px;}}
.total-row{{display:flex;justify-content:space-between;font-size:15px;font-weight:700;padding:14px 20px;background:#fafafa;border-top:1px solid #eee;}}
.btn-row{{display:flex;gap:10px;margin-top:20px;}}
.btn-primary{{flex:1;padding:14px;background:#0a0a0a;color:white;border:none;border-radius:8px;font-family:"DM Sans",sans-serif;font-size:14px;font-weight:700;cursor:pointer;text-align:center;text-decoration:none;display:flex;align-items:center;justify-content:center;}}
.btn-secondary{{flex:1;padding:14px;background:white;color:#0a0a0a;border:1.5px solid #ddd;border-radius:8px;font-family:"DM Sans",sans-serif;font-size:14px;font-weight:600;cursor:pointer;text-align:center;text-decoration:none;display:flex;align-items:center;justify-content:center;}}
@media(max-width:520px){{.steps{{flex-wrap:wrap;}}.step{{min-width:calc(50% - 4px);}}.btn-row{{flex-direction:column;}}.nav-links{{display:none;}}}}
</style>
</head>
<body>
<nav>
  <a href="/store" class="nav-logo">ELITE CLOTH</a>
  <div class="nav-links">
    <a href="/store">Home</a>
    <a href="/store/orders">My Orders</a>
  </div>
  <a href="/store" class="cart-btn">🛍️ Shop</a>
</nav>
<div class="wrap">
  <div class="hero-card">
    <span class="big-icon">🎉</span>
    <div class="title">Order Confirmed!</div>
    <div class="sub">Thank you for shopping with Elite Cloth Store</div>
    <div class="badge">✅ Order #{r[0]} has been placed successfully</div>
    <div><span class="chip">{pay_icon} Paid via {payment_method}</span></div>
  </div>
  <div class="steps">
    <div class="step"><div class="step-icon">📋</div><div class="step-lbl">Confirmed</div><div class="step-desc">Order received</div></div>
    <div class="step"><div class="step-icon">📦</div><div class="step-lbl">Packing</div><div class="step-desc">Being prepared</div></div>
    <div class="step"><div class="step-icon">🚚</div><div class="step-lbl">Shipped</div><div class="step-desc">On the way</div></div>
    <div class="step"><div class="step-icon">🎁</div><div class="step-lbl">Delivered</div><div class="step-desc">Enjoy!</div></div>
  </div>
  <div class="order-card">
    <div class="card-hdr">
      <span class="oid">Order #{r[0]}</span>
      <span style="font-size:12px;color:#aaa;">{r[4]}</span>
    </div>
    <div class="card-body">{items_html}</div>
    <div class="total-row">
      <span>Total</span>
      <span data-usd="{r[2]}" style="color:#c9a84c;">${r[2]:.2f}</span>
    </div>
  </div>
  <div class="btn-row">
    <a href="/store/orders/{r[0]}/track" class="btn-primary">📍 Track Order</a>
    <a href="/store" class="btn-secondary">🛍️ Continue Shopping</a>
  </div>
</div>
<script>
(function() {{
  var RATES = {{USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5}};
  var SYMBOLS = {{USD:"$",NGN:"₦",GBP:"£",EUR:"€",GHS:"₵"}};
  var saved = JSON.parse(localStorage.getItem("elite_settings") || "{{}}");
  var cur = saved.currency || "USD";
  var rate = RATES[cur] || 1;
  var sym = SYMBOLS[cur] || "$";
  function convert() {{
    document.querySelectorAll("[data-usd]").forEach(function(el) {{
      var usd = parseFloat(el.getAttribute("data-usd"));
      var val = usd * rate;
      el.textContent = rate >= 100 ? sym + val.toLocaleString(undefined,{{maximumFractionDigits:0}}) : sym + val.toFixed(2);
    }});
  }}
  document.addEventListener("DOMContentLoaded", convert);
  if (document.readyState !== "loading") convert();
}})();
</script>
</body></html>'''
    return html




@app.route('/store/orders/<int:oid>/track')
def store_track_order(oid):
    if 'user' not in session:
        return redirect(url_for('login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT id, items, total, status, created_at FROM orders WHERE id=? AND user_email=?', (oid, session['user']))
    r = c.fetchone()
    conn.close()
    if not r:
        flash('Order not found.', 'error')
        return redirect(url_for('store_orders'))
    import json as _j
    try: items = _j.loads(r[1])
    except: items = []
    order = {'id': r[0], 'order_items': items, 'total': r[2], 'status': r[3], 'created_at': r[4]}
    return render_template_string(TRACKING_HTML, order=order)


@app.route('/store/api/products')
def store_api_products():
    ids_str = request.args.get('ids', '')
    if not ids_str:
        return jsonify([])
    try:
        ids = [int(i) for i in ids_str.split(',') if i.strip().isdigit()]
    except:
        return jsonify([])
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    placeholders = ','.join('?' for _ in ids)
    c.execute(f'SELECT * FROM products WHERE id IN ({placeholders})', ids)
    rows = c.fetchall()
    conn.close()
    products = []
    for r in rows:
        name = r[1]; ptype = r[5] if len(r) > 5 else ''; category = r[4]
        db_image = r[6] if len(r) > 6 else None
        image = db_image if db_image else get_product_image(name, ptype, category)
        products.append({'id': r[0], 'name': name, 'description': r[2], 'price': r[3],
                         'category': category, 'type': ptype, 'image': image,
                         'stock': r[7] if len(r) > 7 else 0})
    # Return in the order they were requested
    id_order = {pid: i for i, pid in enumerate(ids)}
    products.sort(key=lambda p: id_order.get(p['id'], 99))
    return jsonify(products)

PRODUCT_DETAIL_HTML = '''<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ p.name }} - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
.detail-wrap{max-width:1100px;margin:0 auto;padding:40px 24px;display:grid;grid-template-columns:1fr 1fr;gap:60px;align-items:start;}
@media(max-width:768px){.detail-wrap{grid-template-columns:1fr;gap:30px;padding:20px 16px;}}
.detail-img-box{border-radius:16px;overflow:hidden;background:#f5f5f0;aspect-ratio:4/5;position:relative;}
.detail-img-box img{width:100%;height:100%;object-fit:cover;}
.detail-img-placeholder{width:100%;height:100%;display:flex;align-items:center;justify-content:center;font-size:120px;}
.detail-badge{position:absolute;top:16px;left:16px;background:var(--gold);color:var(--black);padding:5px 14px;border-radius:20px;font-size:12px;font-weight:700;letter-spacing:0.5px;}
.detail-info{}
.detail-category{font-size:12px;font-weight:700;color:var(--gold);text-transform:uppercase;letter-spacing:1px;margin-bottom:8px;}
.detail-name{font-family:"Playfair Display",serif;font-size:34px;line-height:1.2;margin-bottom:12px;}
.detail-price{font-size:30px;font-weight:800;color:var(--black);margin-bottom:20px;}
.detail-desc{font-size:15px;color:#666;line-height:1.7;margin-bottom:28px;border-bottom:1px solid #eee;padding-bottom:24px;}
.size-label{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:10px;color:#444;}
.sizes{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:24px;}
.size-btn{width:44px;height:44px;border:2px solid #ddd;border-radius:8px;background:white;font-size:13px;font-weight:700;cursor:pointer;transition:all 0.2s;}
.size-btn.sold-out{background:#f5f5f5;color:#bbb;border-color:#e0e0e0;cursor:not-allowed;text-decoration:line-through;opacity:0.6;}
@keyframes shake{0%,100%{transform:translateX(0)}20%{transform:translateX(-6px)}40%{transform:translateX(6px)}60%{transform:translateX(-4px)}80%{transform:translateX(4px)}}
.size-btn:hover,.size-btn.active{border-color:var(--black);background:var(--black);color:white;}
.qty-row{display:flex;align-items:center;gap:16px;margin-bottom:28px;}
.qty-control{display:flex;align-items:center;gap:0;border:2px solid #ddd;border-radius:8px;overflow:hidden;}
.qty-control button{width:40px;height:42px;border:none;background:white;font-size:20px;cursor:pointer;font-weight:700;transition:background 0.2s;}
.qty-control button:hover{background:#f5f5f0;}
.qty-control span{width:44px;text-align:center;font-weight:700;font-size:15px;}
.detail-actions{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:28px;}
.btn-add-cart{flex:1;padding:16px 24px;background:var(--black);color:var(--gold);border:none;border-radius:8px;font-size:15px;font-weight:700;cursor:pointer;font-family:"DM Sans",sans-serif;transition:all 0.2s;letter-spacing:0.3px;}
.btn-add-cart:hover{background:var(--gold);color:var(--black);}
.btn-wish{width:56px;height:56px;border:2px solid #ddd;border-radius:8px;background:white;font-size:22px;cursor:pointer;transition:all 0.2s;}
.btn-wish:hover,.btn-wish.wished{border-color:#e74c3c;background:#fff5f5;}
.detail-meta{display:flex;flex-direction:column;gap:10px;font-size:13px;color:#666;}
.detail-meta-row{display:flex;gap:8px;align-items:center;}
.detail-meta-row strong{color:var(--black);}
.related-section{max-width:1100px;margin:0 auto 60px;padding:0 24px;}
.related-section h2{font-family:"Playfair Display",serif;font-size:26px;margin-bottom:24px;}
.breadcrumb{max-width:1100px;margin:0 auto;padding:20px 24px 0;font-size:13px;color:#888;}
.breadcrumb a{color:var(--gold);}
.breadcrumb span{margin:0 6px;}
.stock-badge{display:inline-block;padding:5px 14px;border-radius:20px;font-size:12px;font-weight:700;margin-bottom:20px;}
.in-stock{background:#dcfce7;color:#166534;}
.low-stock{background:#fef9c3;color:#854d0e;}
.out-stock{background:#fee2e2;color:#dc2626;}
</style>
</head>
<body data-logged-in="{{ 'true' if session.get('user') else 'false' }}" data-user-email="{{ session.get('user', '') }}" data-auth-event="{{ 'login' if session.pop('just_logged_in', False) else ('logout' if session.pop('just_logged_out', False) else '') }}">
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Home</a>
        <a href="/store/browse/Men">Men</a>
        <a href="/store/browse/Women">Women</a>
        <a href="/store/browse/Kids">Kids</a>
        {% if session.get('user') %}
            <a href="/store/wishlist">❤️ Wishlist</a>
            <a href="/store/orders">My Orders</a>
            <a href="/store/profile">Profile</a>
            <a href="/store/logout" style="color:#e74c3c;">Logout</a>
        {% else %}
            <a href="/store/login">Login</a>
        {% endif %}
    </div>
    <button class="cart-btn" onclick="openCart()">🛒 Cart <span class="cart-count">0</span></button>
</nav>

<div style="padding:12px 40px 0;">
    <button onclick="history.back()" style="display:inline-flex;align-items:center;gap:7px;background:none;border:1.5px solid #ddd;border-radius:8px;padding:8px 16px;font-size:13px;font-weight:600;cursor:pointer;color:var(--black);font-family:'DM Sans',sans-serif;transition:all 0.15s;" onmouseover="this.style.background='#f5f5f0';this.style.borderColor='#bbb'" onmouseout="this.style.background='none';this.style.borderColor='#ddd'">← Back</button>
</div>

<div class="breadcrumb">
    <a href="/store">Home</a><span>›</span>
    <a href="/store/browse/{{ p.category }}">{{ p.category }}</a><span>›</span>
    <a href="/store/browse/{{ p.category }}/{{ p.type }}">{{ p.type }}</a><span>›</span>
    {{ p.name }}
</div>

<div class="detail-wrap">
    <!-- Image -->
    <div class="detail-img-box">
        {% if p.image %}
            {% if p.image.startswith('http') %}
                <img src="{{ p.image }}" alt="{{ p.name }}">
            {% else %}
                <img src="data:image/jpeg;base64,{{ p.image }}" alt="{{ p.name }}">
            {% endif %}
        {% else %}
            <div class="detail-img-placeholder">{{ emoji(p.category) }}</div>
        {% endif %}
        <div class="detail-badge">{{ p.category }}</div>
    </div>

    <!-- Info -->
    <div class="detail-info">
        <div class="detail-category">{{ p.type }}</div>
        <div class="detail-name">{{ p.name }}</div>

        {% if p.stock > 10 %}
            <div class="stock-badge in-stock">✓ In Stock ({{ p.stock }} left)</div>
        {% elif p.stock > 0 %}
            <div class="stock-badge low-stock">⚠️ Only {{ p.stock }} left!</div>
        {% else %}
            <div class="stock-badge out-stock">✗ Out of Stock</div>
        {% endif %}

        <div class="detail-price" id="detailPrice" data-usd="{{ p.price }}">${{ "%.2f"|format(p.price) }}</div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px;">
            <span style="background:#dcfce7;color:#166534;font-size:11px;font-weight:700;padding:4px 12px;border-radius:20px;">🚚 Free Shipping over ₦50,000</span>
            <span style="background:#dbeafe;color:#1e40af;font-size:11px;font-weight:700;padding:4px 12px;border-radius:20px;">↩️ Easy Returns</span>
            <span style="background:#fef9c3;color:#854d0e;font-size:11px;font-weight:700;padding:4px 12px;border-radius:20px;">🔒 Secure Checkout</span>
        </div>
        <div class="detail-desc">{{ p.description }}</div>

        {% if p.type not in ['Belts', 'Socks'] %}
        <div class="size-label">Select Size <span id="sizeStockNote" style="font-size:11px;color:#888;font-weight:400;margin-left:8px;"></span></div>
        <div class="sizes" id="sizesContainer">
            {% for sz in ['XS','S','M','L','XL','XXL'] %}
            <button class="size-btn" id="sizebtn-{{ sz }}" onclick="selectSize(this,'{{ sz }}')">{{ sz }}</button>
            {% endfor %}
        </div>
        {% endif %}

        <div class="qty-row">
            <div class="size-label" style="margin:0;">Quantity</div>
            <div class="qty-control">
                <button onclick="changeDetailQty(-1)">−</button>
                <span id="detailQty">1</span>
                <button onclick="changeDetailQty(1)">+</button>
            </div>
        </div>

        <div class="detail-actions">
            <button class="btn-add-cart" id="detailAddBtn" data-id="{{ p.id }}" data-name="{{ p.name|e }}" data-price="{{ p.price }}" data-emoji="{{ emoji(p.category) }}" data-desc="{{ p.description|e }}" onclick="addFromDetail(this)" {% if p.stock == 0 %}disabled style="opacity:0.5;cursor:not-allowed;"{% endif %}>
                🛒 Add to Cart
            </button>
            <button class="btn-wish" id="wishBtn" onclick="toggleWishlistDetail({{ p.id }}, '{{ p.name|replace("'","\\\'") }}', {{ p.price }}, '{{ p.category }}')" title="Wishlist">🤍</button>
        </div>

        {% if variants|length > 1 %}
        <div style="margin:24px 0 28px;border-top:1px solid #eee;padding-top:24px;">
            <div style="font-family:'Playfair Display',serif;font-size:20px;font-weight:700;margin-bottom:4px;">
                You May Also <span style="color:var(--gold);">Like</span>
            </div>
            <div style="font-size:12px;color:#888;margin-bottom:20px;">{{ variants|length - 1 }} other style{{ 's' if variants|length - 1 > 1 else '' }} of this product</div>
            <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:20px;">
            {% for v in variants %}{% if v.id != p.id %}
            <div class="product-card" style="cursor:pointer;position:relative;"
                onclick="window.location='/store/product/{{ v.id }}'"
                onmouseover="this.style.transform='translateY(-6px)';this.style.boxShadow='0 20px 40px rgba(0,0,0,0.12)';this.style.borderColor='var(--gold)'"
                onmouseout="this.style.transform='translateY(0)';this.style.boxShadow='none';this.style.borderColor='#eee'">
                <div class="product-img">
                    {% if v.image and v.image.startswith('http') %}
                    <img src="{{ v.image }}" style="width:100%;height:100%;object-fit:cover;" loading="lazy">
                    {% elif v.image %}
                    <img src="data:image/jpeg;base64,{{ v.image }}" style="width:100%;height:100%;object-fit:cover;" loading="lazy">
                    {% else %}
                    {{ emoji(v.category) }}
                    {% endif %}
                    <span class="product-category">{{ v.category }}</span>
                </div>
                <div class="product-info">
                    <div class="product-name">{{ v.description if v.description else v.name }}</div>
                    <div class="product-desc">{{ v.name }}</div>
                    <div class="product-footer">
                        <span class="product-price" data-usd="{{ v.price }}">${{ "%.2f"|format(v.price) }}</span>
                        {% if v.stock == 0 %}
                        <span style="font-size:11px;color:#e74c3c;font-weight:600;">Out of Stock</span>
                        {% elif v.stock <= 5 %}
                        <span style="font-size:11px;color:#d97706;font-weight:600;">⚠ Only {{ v.stock }} left</span>
                        {% else %}
                        <button class="add-to-cart atc-btn" data-id="{{ v.id }}" data-name="{{ v.name|e }}" data-price="{{ v.price }}" data-emoji="{{ emoji(v.category) }}" data-desc="{{ v.description|e }}" onclick="event.stopPropagation();atcClick(this)">Add to Cart</button>
                        {% endif %}
                    </div>
                </div>
            </div>
            {% endif %}{% endfor %}
            </div>
        </div>
        {% endif %}

        <div class="detail-meta">
            <div class="detail-meta-row">🏷️ <strong>SKU:</strong> ECS-{{ "%04d"|format(p.id) }}</div>
            <div class="detail-meta-row">📦 <strong>Delivery:</strong> 3–5 business days</div>
            <div class="detail-meta-row">↩️ <strong>Returns:</strong> Free returns within 14 days</div>
        </div>

        <!-- Reviews -->
        <div style="margin-top:28px;border-top:1px solid #eee;padding-top:24px;">
            <div style="font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:14px;">Customer Reviews</div>
            <div id="reviewSummary" style="margin-bottom:16px;display:flex;align-items:center;gap:12px;">
                <span style="font-size:28px;font-weight:800;" id="avgRating">—</span>
                <div><div id="avgStars" style="color:#f59e0b;font-size:18px;letter-spacing:2px;">☆☆☆☆☆</div><div id="reviewCountText" style="font-size:12px;color:#888;"></div></div>
            </div>
            {% if session.get('user') %}
            <div style="background:#f5f5f0;border-radius:10px;padding:16px;margin-bottom:16px;">
                <div style="font-size:13px;font-weight:700;margin-bottom:10px;">Leave a Review</div>
                <div style="display:flex;gap:6px;margin-bottom:10px;" id="starPicker">
                    {% for i in range(1,6) %}<span style="font-size:26px;cursor:pointer;color:#ddd;transition:color 0.1s;" onclick="setRating({{ i }})" id="star{{ i }}">★</span>{% endfor %}
                </div>
                <textarea id="reviewText" rows="2" placeholder="Share your thoughts..." style="width:100%;padding:10px;border:1px solid #ddd;border-radius:6px;font-family:'DM Sans',sans-serif;font-size:13px;resize:vertical;box-sizing:border-box;"></textarea>
                <button onclick="submitReview({{ p.id }})" style="margin-top:10px;padding:10px 24px;background:var(--black);color:var(--gold);border:none;border-radius:6px;font-weight:700;font-size:13px;cursor:pointer;font-family:'DM Sans',sans-serif;">Submit Review</button>
            </div>
            {% endif %}
            <div id="reviewsList"></div>
        </div>
    </div>
</div>

{% if related %}
<div class="related-section">
    <h2>More <span style="color:var(--gold)">{{ p.type }}</span> You May Like</h2>
    <div class="products-grid">
        {% for r in related %}
        <div class="product-card" {% if r.all_out_of_stock is defined and r.all_out_of_stock %}style="cursor:not-allowed;position:relative;opacity:0.85;"{% else %}onclick="window.location='/store/product/{{ r.id }}'" style="cursor:pointer;position:relative;"{% endif %}>
            <div class="product-img">
                {% if r.image %}
                    {% if r.image.startswith('http') %}
                        <img src="{{ r.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% else %}
                        <img src="data:image/jpeg;base64,{{ r.image }}" loading="lazy" style="width:100%;height:100%;object-fit:cover;">
                    {% endif %}
                {% else %}{{ emoji(r.category) }}{% endif %}
                <span class="product-category">{{ r.category }}</span>
                {% if r.all_out_of_stock is defined and r.all_out_of_stock %}
                <div style="position:absolute;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;">
                    <span style="background:#dc2626;color:white;font-size:13px;font-weight:900;padding:8px 20px;border-radius:20px;letter-spacing:1.5px;">OUT OF STOCK</span>
                </div>
                {% endif %}
            </div>
            <div class="product-info">
                <div class="product-name">{{ r.name }}
                    {% if r.variant_count is defined and r.variant_count > 1 %}<span style="font-size:10px;background:var(--gold);color:var(--black);padding:2px 7px;border-radius:20px;margin-left:5px;font-weight:700;vertical-align:middle;">{{ r.variant_count }} styles</span>{% endif %}
                </div>
                <div class="product-desc">{{ r.description }}</div>
                <div class="product-footer">
                    <span class="product-price" data-usd="{{ r.price }}">{% if r.variant_count is defined and r.variant_count > 1 %}From {% endif %}${{ "%.2f"|format(r.price) }}</span>
                    {% if r.all_out_of_stock is defined and r.all_out_of_stock %}
                    <button class="add-to-cart" disabled style="opacity:0.4;cursor:not-allowed;background:#dc2626;color:#fff;font-weight:900;letter-spacing:1px;">OUT OF STOCK</button>
                    {% elif r.variant_count is defined and r.variant_count > 1 %}
                    <button class="add-to-cart" onclick="event.stopPropagation();window.location='/store/product/{{ r.id }}'" style="background:var(--black);color:var(--gold);">View Styles</button>
                    {% elif r.stock is defined and r.stock == 0 %}
                    <button class="add-to-cart" disabled style="opacity:0.4;cursor:not-allowed;background:#ccc;color:#666;">Out of Stock</button>
                    {% else %}
                    <button class="add-to-cart atc-btn" data-id="{{ r.id }}" data-name="{{ r.name|e }}" data-price="{{ r.price }}" data-emoji="{{ emoji(r.category) }}" onclick="event.stopPropagation();atcClick(this)">Add to Cart</button>
                    {% endif %}
                </div>
            </div>
        </div>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- CART SIDEBAR -->
<div class="cart-overlay" id="cartOverlay" onclick="closeCart()"></div>
<div class="cart-sidebar" id="cartSidebar">
    <div class="cart-header"><h2>Your Cart</h2><button class="cart-close" onclick="closeCart()">×</button></div>
    <div class="cart-items" id="cartItems"></div>
    <div class="cart-footer" id="cartFooter" style="display:none">
        <div class="cart-total"><span>Total</span><span id="cartTotal">$0.00</span></div>
        <button class="checkout-btn" onclick="checkout()">Checkout</button>
    </div>
</div>

<script>''' + STORE_SCRIPT + '''
let selectedSize = null;
let detailQty = 1;

function selectSize(btn, size) {
    if (btn.dataset.stock === '0') {
        showToast('⚠️ Sorry, ' + size + ' is out of stock for this style!');
        // Shake the button
        btn.style.animation = 'shake 0.4s ease';
        setTimeout(() => btn.style.animation = '', 500);
        return;
    }
    document.querySelectorAll('.size-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    selectedSize = size;
    const s = parseInt(btn.dataset.stock || 99);
    const noteEl = document.getElementById('sizeStockNote');
    if (noteEl) {
        if (s === 0) noteEl.textContent = '';
        else if (s <= 3) noteEl.textContent = '⚠️ Only ' + s + ' left in ' + size;
        else if (s <= 8) noteEl.textContent = s + ' available in ' + size;
        else noteEl.textContent = '✓ ' + s + ' available in ' + size;
    }
}
function changeDetailQty(delta) {
    let sizeStock = null;
    if (selectedSize) {
        const activeBtn = document.querySelector('.size-btn.active');
        if (activeBtn && activeBtn.dataset.stock !== undefined) {
            sizeStock = parseInt(activeBtn.dataset.stock);
        }
    }
    const newQty = detailQty + delta;
    if (newQty < 1) { detailQty = 1; }
    else if (sizeStock !== null && newQty > sizeStock) {
        showToast('\u26a0\ufe0f Unavailable \u2014 only ' + sizeStock + ' available in size ' + selectedSize + ' at the moment');
    } else {
        detailQty = newQty;
    }
    document.getElementById('detailQty').textContent = detailQty;
}

function loadSizeStock(pid) {
    const container = document.getElementById('sizesContainer');
    if (!container) return;
    fetch('/store/api/size-stock/' + pid)
    .then(r => r.json())
    .then(sizeData => {
        container.querySelectorAll('.size-btn').forEach(btn => {
            const sz = btn.textContent.trim();
            const stock = sizeData[sz] !== undefined ? sizeData[sz] : 99;
            btn.dataset.stock = stock;
            if (stock === 0) {
                btn.classList.add('sold-out');
                btn.title = sz + ' — Out of stock';
            } else if (stock <= 3) {
                btn.style.borderColor = '#f59e0b';
                btn.title = sz + ' — Only ' + stock + ' left!';
            } else {
                btn.title = sz + ' — In stock (' + stock + ' available)';
            }
        });
    }).catch(() => {});
}
function addFromDetail(btn) {
    const id    = parseInt(btn.dataset.id);
    const name  = btn.dataset.name;
    const price = parseFloat(btn.dataset.price);
    const emoji = btn.dataset.emoji || '👕';
    const desc  = btn.dataset.desc || '';
    const sizeBtns = document.querySelectorAll('.size-btn');
    if (sizeBtns.length > 0 && !selectedSize) {
        showToast('\u26a0\ufe0f Please select a size first!');
        const sizeWrap = sizeBtns[0].closest('div');
        if (sizeWrap) { sizeWrap.style.outline = '2px solid #e74c3c'; sizeWrap.style.borderRadius = '8px'; setTimeout(() => { sizeWrap.style.outline = ''; }, 2000); }
        return;
    }
    // Stock check: validate requested qty against available size stock
    if (selectedSize) {
        const activeBtn = document.querySelector('.size-btn.active');
        if (activeBtn && activeBtn.dataset.stock !== undefined) {
            const sizeStock = parseInt(activeBtn.dataset.stock);
            const cartKey = id + '_' + selectedSize;
            const existing = cart.find(i => i.cartKey === cartKey);
            const alreadyInCart = existing ? existing.qty : 0;
            if (detailQty + alreadyInCart > sizeStock) {
                const remaining = Math.max(0, sizeStock - alreadyInCart);
                if (remaining === 0) {
                    showToast('\u26a0\ufe0f Unavailable \u2014 only ' + sizeStock + ' available in size ' + selectedSize + ' and you already have them in your cart');
                } else {
                    showToast('\u26a0\ufe0f Unavailable \u2014 only ' + remaining + ' more available in size ' + selectedSize + ' at the moment');
                }
                return;
            }
        }
    }
    const cartKey = selectedSize ? id + '_' + selectedSize : String(id);
    const existing = cart.find(i => i.cartKey === cartKey);
    if (existing) { existing.qty += detailQty; }
    else { cart.push({ id, cartKey, name, price, emoji, desc, size: selectedSize || '', qty: detailQty }); }
    saveCart(); updateCartCount();
    const sizeLabel = selectedSize ? ' \u00b7 Size ' + selectedSize : '';
    const label = (desc ? name + ' (' + desc + ')' : name) + sizeLabel;
    showToast('🛒 ' + label + ' added!');
    renderCart(); openCart();
}
function selectVariant(id, name, price, desc) {
    // Update add to cart button
    const btn = document.getElementById('detailAddBtn');
    if (btn) {
        btn.dataset.id = id;
        btn.dataset.name = name;
        btn.dataset.price = price;
        btn.dataset.desc = desc || '';
    }
    // Update price display
    const priceEl = document.getElementById('detailPrice');
    if (priceEl) {
        const saved = JSON.parse(localStorage.getItem('elite_settings') || '{}');
        const RATES = {USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5};
        const SYMBOLS = {USD:'$',NGN:'₦',GBP:'£',EUR:'€',GHS:'₵'};
        const cur = saved.currency || 'USD';
        const rate = RATES[cur] || 1;
        const sym = SYMBOLS[cur] || '$';
        const converted = price * rate;
        priceEl.dataset.usd = price;
        priceEl.textContent = rate >= 100
            ? sym + converted.toLocaleString(undefined, {maximumFractionDigits:0})
            : sym + converted.toFixed(2);
    }
    // Highlight selected variant card
    document.querySelectorAll('[id^="variant-"]').forEach(el => {
        el.style.border = '2px solid #eee';
        el.style.background = '';
    });
    const sel = document.getElementById('variant-'+id);
    if (sel) { sel.style.border = '2px solid var(--gold)'; sel.style.background = '#fffbf0'; }
    // Navigate to the variant's product page
    window.location.href = '/store/product/' + id;
}

function toggleWishlistDetail(pid, name, price, category) {
    fetch('/store/wishlist/toggle/' + pid, { method:'POST', headers:{'Content-Type':'application/json'} })
    .then(r=>r.json()).then(d=>{
        const btn = document.getElementById('wishBtn');
        if (d.wishlisted) { btn.textContent='❤️'; btn.classList.add('wished'); showToast('Added to wishlist!'); }
        else { btn.textContent='🤍'; btn.classList.remove('wished'); showToast('Removed from wishlist'); }
    }).catch(()=>{ if(document.body.dataset.loggedIn!=='true'){ showToast('Please login to use wishlist'); setTimeout(()=>window.location='/store/login',1500); }});
}
// Check wishlist state
fetch('/store/wishlist/check/{{ p.id }}').then(r=>r.json()).then(d=>{
    if(d.wishlisted){ const b=document.getElementById('wishBtn'); b.textContent='❤️'; b.classList.add('wished'); }
}).catch(()=>{});

// Reviews
let selectedRating = 0;
function setRating(n) {
    selectedRating = n;
    for(let i=1;i<=5;i++){
        const s=document.getElementById('star'+i);
        if(s) s.style.color = i<=n ? '#f59e0b' : '#ddd';
    }
}
function submitReview(pid) {
    if (!selectedRating) { showToast('Please select a star rating!'); return; }
    const text = document.getElementById('reviewText').value.trim();
    fetch('/store/review/'+pid, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({rating:selectedRating,text:text}) })
    .then(r=>r.json()).then(d=>{ showToast('Review submitted!'); loadReviews(pid); })
    .catch(()=>{});
}
function loadReviews(pid) {
    fetch('/store/reviews/'+pid).then(r=>r.json()).then(reviews=>{
        const avg = reviews.length ? (reviews.reduce((s,r)=>s+r.rating,0)/reviews.length) : 0;
        const el = document.getElementById('avgRating');
        const starsEl = document.getElementById('avgStars');
        const countEl = document.getElementById('reviewCountText');
        if(el) el.textContent = avg ? avg.toFixed(1) : '—';
        if(starsEl) starsEl.textContent = avg ? '★'.repeat(Math.round(avg))+'☆'.repeat(5-Math.round(avg)) : '☆☆☆☆☆';
        if(countEl) countEl.textContent = reviews.length ? reviews.length+' review'+(reviews.length>1?'s':'') : 'No reviews yet';
        const list = document.getElementById('reviewsList');
        if(list) list.innerHTML = reviews.map(r=>`
            <div style="padding:14px 0;border-bottom:1px solid #f0f0f0;">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                    <span style="font-weight:700;font-size:13px;">${r.user_name}</span>
                    <span style="font-size:11px;color:#888;">${r.created_at}</span>
                </div>
                <div style="color:#f59e0b;letter-spacing:2px;font-size:14px;margin-bottom:6px;">${'★'.repeat(r.rating)}${'☆'.repeat(5-r.rating)}</div>
                <div style="font-size:13px;color:#555;">${r.text||''}</div>
            </div>`).join('') || '<p style="color:#888;font-size:13px;">No reviews yet. Be the first!</p>';
    }).catch(()=>{});
}
loadReviews({{ p.id }});
loadSizeStock({{ p.id }});

// Currency conversion for detail price
(function(){
    const RATES = { USD:1, NGN:1600, GBP:0.79, EUR:0.92, GHS:15.5 };
    const SYMBOLS = { USD:'$', NGN:'₦', GBP:'£', EUR:'€', GHS:'₵' };
    const saved = JSON.parse(localStorage.getItem('elite_settings')||'{}');
    const currency = saved.currency || 'USD';
    const rate = RATES[currency]||1, symbol = SYMBOLS[currency]||'$';
    if(currency !== 'USD'){
        const el = document.getElementById('detailPrice');
        if(el){ const usd=parseFloat(el.dataset.usd); el.textContent = rate>=100 ? symbol+(usd*rate).toLocaleString(undefined,{maximumFractionDigits:0}) : symbol+(usd*rate).toFixed(2); }
        document.querySelectorAll('.product-price').forEach(el=>{
            const usd=parseFloat(el.dataset.usd||0);
            el.textContent = rate>=100 ? symbol+(usd*rate).toLocaleString(undefined,{maximumFractionDigits:0}) : symbol+(usd*rate).toFixed(2);
        });
    }
    // Apply theme
    const THEMES = {dark:{'--black':'#0a0a0a','--white':'#fafafa','--gold':'#c9a84c'},light:{'--black':'#1a1a1a','--white':'#ffffff','--gold':'#b8860b'}};
    if(saved.theme && THEMES[saved.theme]){const t=THEMES[saved.theme];Object.entries(t).forEach(([k,v])=>document.documentElement.style.setProperty(k,v));}
})();
</script>
</body></html>'''

@app.route('/store/product/<int:pid>')
def store_product_detail(pid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Sync this product's stock from size table first (if it has size rows)
    try:
        c.execute('SELECT SUM(stock) FROM product_size_stock WHERE product_id=?', (pid,))
        size_sum = c.fetchone()[0]
        if size_sum is not None:
            c.execute('UPDATE products SET stock=? WHERE id=?', (size_sum, pid))
            conn.commit()
    except: pass
    c.execute('SELECT * FROM products WHERE id = ?', (pid,))
    r = c.fetchone()
    if not r:
        conn.close()
        return redirect(url_for('store_home'))
    ptype = r[5] if len(r) > 5 else ''
    category = r[4]
    db_image = r[6] if len(r) > 6 else None
    image = db_image if db_image else get_product_image(r[1], ptype, category)
    p = {'id': r[0], 'name': r[1], 'description': r[2], 'price': r[3], 'category': category, 'type': ptype, 'image': image, 'stock': r[7] if len(r) > 7 else 0}
    # Fetch all variants (same name, different IDs)
    c.execute('SELECT * FROM products WHERE name = ? ORDER BY id ASC', (r[1],))
    var_rows = c.fetchall()
    variants = []
    for vr in var_rows:
        vi = vr[6] if len(vr) > 6 else None
        vi_img = vi if vi else get_product_image(vr[1], vr[5] if len(vr)>5 else '', vr[4])
        variants.append({'id': vr[0], 'name': vr[1], 'description': vr[2], 'price': vr[3],
                         'category': vr[4], 'type': vr[5] if len(vr)>5 else '',
                         'image': vi_img, 'stock': vr[7] if len(vr)>7 else 0})
    # Related products: same type, exclude all variants of current product
    variant_ids = [v['id'] for v in variants]
    placeholders = ','.join('?' * len(variant_ids))
    c.execute(f'SELECT * FROM products WHERE type = ? AND id NOT IN ({placeholders}) LIMIT 20', [ptype] + variant_ids)
    rel_rows = c.fetchall()
    conn.close()
    raw_related = []
    for rr in rel_rows:
        ri_type = rr[5] if len(rr) > 5 else ''
        ri_cat = rr[4]
        ri_img = rr[6] if len(rr) > 6 else None
        ri_image = ri_img if ri_img else get_product_image(rr[1], ri_type, ri_cat)
        raw_related.append({'id': rr[0], 'name': rr[1], 'description': rr[2], 'price': rr[3],
                             'category': ri_cat, 'type': ri_type, 'image': ri_image,
                             'stock': rr[7] if len(rr) > 7 else 0})
    # Group related by name so same-name products merge into one card
    related = group_products(raw_related)
    return render_template_string(PRODUCT_DETAIL_HTML, p=p, variants=variants, related=related, emoji=product_emoji, session=session)

@app.route('/store/browse/<category>')
def store_browse(category):
    if category not in ['Men', 'Women', 'Kids']:
        return redirect(url_for('store_home'))
    type_names = get_types_for_category(category)
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    types = []
    for t in type_names:
        c.execute('SELECT COUNT(*) FROM products WHERE category = ? AND type = ?', (category, t))
        count = c.fetchone()[0]
        types.append({'name': t, 'emoji': type_emoji(t), 'count': count})
    conn.close()
    return render_template_string(SUBCATEGORY_HTML, category=category, types=types, emoji=EMOJIS.get(category,'👕'))

@app.route('/store/browse/<category>/<ptype>')
def store_browse_type(category, ptype):
    products = group_products(get_products(ptype=ptype))
    return render_template_string(TYPE_PRODUCTS_HTML, category=category, ptype=ptype, products=products, emoji=product_emoji, te=type_emoji(ptype))


# ─────────────────────────────────────────
# SEARCH SUGGESTIONS API
# ─────────────────────────────────────────
@app.route('/store/api/suggestions')
def store_suggestions():
    q = request.args.get('q', '').strip()
    if len(q) < 2:
        return jsonify({'results': []})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('''SELECT id, name, category, type, price, image FROM products
                 WHERE name LIKE ? OR category LIKE ? OR type LIKE ?
                 ORDER BY name LIMIT 8''',
              (f'%{q}%', f'%{q}%', f'%{q}%'))
    rows = c.fetchall()
    conn.close()
    results = [{'id': r[0], 'name': r[1], 'category': r[2], 'type': r[3] or '', 'price': r[4], 'image': r[5] or ''} for r in rows]
    return jsonify({'results': results})

# ─────────────────────────────────────────
# COUPON CODES
# ─────────────────────────────────────────
def init_coupons_db():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS coupons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        discount_type TEXT NOT NULL DEFAULT 'percent',
        discount_value REAL NOT NULL,
        min_order REAL DEFAULT 0,
        max_uses INTEGER DEFAULT 100,
        used_count INTEGER DEFAULT 0,
        active INTEGER DEFAULT 1,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )''')
    conn.commit()
    conn.close()
init_coupons_db()

# ── NOTIFICATION ROUTES ──
@app.route('/store/api/notifications')
def get_notifications():
    if 'user' not in session:
        return jsonify({'notifications': [], 'unread': 0})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT id, type, title, message, is_read, created_at FROM notifications WHERE user_email=? ORDER BY id DESC LIMIT 30', (session['user'],))
    rows = c.fetchall()
    conn.close()
    notifs = [{'id': r[0], 'type': r[1], 'title': r[2], 'message': r[3], 'is_read': r[4], 'created_at': r[5]} for r in rows]
    unread = sum(1 for n in notifs if not n['is_read'])
    return jsonify({'notifications': notifs, 'unread': unread})

@app.route('/store/api/notifications/read', methods=['POST'])
def mark_notifications_read():
    if 'user' not in session:
        return jsonify({'success': False})
    data = request.get_json() or {}
    nid = data.get('id')
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    if nid:
        c.execute('UPDATE notifications SET is_read=1 WHERE id=? AND user_email=?', (nid, session['user']))
    else:
        c.execute('UPDATE notifications SET is_read=1 WHERE user_email=?', (session['user'],))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/store/api/notifications/clear', methods=['POST'])
def clear_notifications():
    if 'user' not in session:
        return jsonify({'success': False})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('DELETE FROM notifications WHERE user_email=? AND is_read=1', (session['user'],))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/store/admin/send-promo', methods=['POST'])
def store_admin_send_promo():
    if not session.get('store_admin'):
        return jsonify({'success': False})
    data = request.get_json()
    title = data.get('title', '🎉 Special Offer!')
    message = data.get('message', '')
    if not message:
        return jsonify({'success': False, 'error': 'No message'})
    push_notification_all('promo', title, message)
    return jsonify({'success': True})

@app.route('/store/api/coupon', methods=['POST'])
def apply_coupon():
    data = request.get_json()
    code = (data.get('code', '') or '').strip().upper()
    order_total = float(data.get('total', 0))
    if not code:
        return jsonify({'success': False, 'message': 'Enter a coupon code'})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT * FROM coupons WHERE UPPER(code)=? AND active=1', (code,))
    row = c.fetchone()
    conn.close()
    if not row:
        return jsonify({'success': False, 'message': 'Invalid or expired coupon code'})
    coupon = {'id': row[0], 'code': row[1], 'type': row[2], 'value': row[3], 'min_order': row[4], 'max_uses': row[5], 'used_count': row[6]}
    if coupon['used_count'] >= coupon['max_uses']:
        return jsonify({'success': False, 'message': 'This coupon has reached its usage limit'})
    if order_total < coupon['min_order']:
        return jsonify({'success': False, 'message': f"Minimum order of ${coupon['min_order']:.2f} required"})
    if coupon['type'] == 'percent':
        discount = round(order_total * coupon['value'] / 100, 2)
        label = f"{coupon['value']}% off"
    else:
        discount = min(coupon['value'], order_total)
        label = f"${coupon['value']:.2f} off"
    return jsonify({'success': True, 'discount': discount, 'label': label, 'code': coupon['code']})

@app.route('/store/admin/coupons')
def store_admin_coupons():
    if not session.get('store_admin'):
        return redirect(url_for('store_login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT * FROM coupons ORDER BY id DESC')
    coupons = c.fetchall()
    conn.close()
    rows_html = ''.join(f'''<tr>
        <td><strong style="letter-spacing:1px;">{r[1]}</strong></td>
        <td>{"%" if r[2]=="percent" else "$"}{r[3]} {"discount" if r[2]=="percent" else "off"}</td>
        <td>${r[4]:.2f} min</td>
        <td>{r[6]}/{r[5]}</td>
        <td><span style="color:{"green" if r[7] else "red"};font-weight:700;">{"Active" if r[7] else "Inactive"}</span></td>
        <td><a href="/store/admin/coupons/{r[0]}/delete" onclick="return confirm(\'Delete this coupon?\')" style="color:red;font-weight:600;">Delete</a></td>
    </tr>''' for r in coupons)
    return render_template_string(f'''<!DOCTYPE html><html><head><title>Coupons</title>
    <style>body{{font-family:sans-serif;padding:40px;background:#f5f5f0;}}
    table{{border-collapse:collapse;width:100%;background:white;border-radius:8px;overflow:hidden;}}
    th,td{{padding:12px 16px;text-align:left;border-bottom:1px solid #eee;}}
    th{{background:#0a0a0a;color:#c9a84c;}}
    input,select{{padding:8px 12px;border:1.5px solid #ddd;border-radius:6px;font-size:13px;margin-right:8px;}}
    .btn{{padding:10px 20px;border:none;border-radius:6px;cursor:pointer;font-weight:700;}}
    h1{{margin-bottom:24px;}}
    .form-row{{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:24px;background:white;padding:24px;border-radius:8px;}}
    </style></head><body>
    <h1>Coupon Codes</h1>
    <form class="form-row" method="POST" action="/store/admin/coupons/add">
        <input name="code" placeholder="Code e.g. SAVE20" required style="text-transform:uppercase;">
        <select name="discount_type"><option value="percent">Percent %</option><option value="fixed">Fixed $</option></select>
        <input name="discount_value" type="number" step="0.01" placeholder="Value e.g. 20" required>
        <input name="min_order" type="number" step="0.01" placeholder="Min order" value="0">
        <input name="max_uses" type="number" placeholder="Max uses" value="100">
        <button type="submit" class="btn" style="background:#c9a84c;color:#0a0a0a;">Add Coupon</button>
        <a href="/store/admin" style="padding:10px 20px;background:#eee;border-radius:6px;font-weight:700;text-decoration:none;">Back</a>
    </form>
    <table><thead><tr><th>Code</th><th>Discount</th><th>Min Order</th><th>Used</th><th>Status</th><th>Action</th></tr></thead>
    <tbody>{rows_html}</tbody></table></body></html>''')

@app.route('/store/admin/coupons/add', methods=['POST'])
def store_admin_add_coupon():
    if not session.get('store_admin'):
        return redirect(url_for('store_login'))
    code = request.form.get('code','').strip().upper()
    dtype = request.form.get('discount_type','percent')
    dvalue = float(request.form.get('discount_value',0))
    min_order = float(request.form.get('min_order',0))
    max_uses = int(request.form.get('max_uses',100))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('INSERT INTO coupons (code,discount_type,discount_value,min_order,max_uses) VALUES (?,?,?,?,?)',
                  (code, dtype, dvalue, min_order, max_uses))
        conn.commit()
    except: pass
    conn.close()
    return redirect(url_for('store_admin_coupons'))

@app.route('/store/admin/coupons/<int:cid>/delete')
def store_admin_delete_coupon(cid):
    if not session.get('store_admin'):
        return redirect(url_for('store_login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('DELETE FROM coupons WHERE id=?', (cid,))
    conn.commit(); conn.close()
    return redirect(url_for('store_admin_coupons'))

# ─────────────────────────────────────────
# ORDER TRACKING
# ─────────────────────────────────────────
@app.route('/store/track')
def store_track():
    if 'user' not in session:
        return redirect(url_for('login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT id,items,total,status,created_at,payment_method FROM orders WHERE user_email=? ORDER BY id DESC', (session['user'],))
    except:
        c.execute('SELECT id,items,total,status,created_at FROM orders WHERE user_email=? ORDER BY id DESC', (session['user'],))
    rows = c.fetchall()
    conn.close()
    import json as _j
    orders = []
    STATUS_STEPS = ['confirmed','processing','shipped','delivered']
    STATUS_ICONS = {'confirmed':'✅','processing':'⚙️','shipped':'🚚','delivered':'📦','cancelled':'❌'}
    for r in rows:
        try: items = _j.loads(r[1])
        except: items = []
        status = r[3]
        step = STATUS_STEPS.index(status) if status in STATUS_STEPS else 0
        orders.append({'id':r[0],'items':items,'total':r[2],'status':status,
                       'created_at':r[4],'step':step,'icon':STATUS_ICONS.get(status,'📦'),
                       'pm':r[5] if len(r)>5 else ''})
    return render_template_string(TRACK_HTML, orders=orders)

TRACK_HTML = '''<!DOCTYPE html><html><head><title>Track Orders - Elite Cloth</title>
<style>''' + STORE_STYLE + '''
.track-wrap{max-width:800px;margin:40px auto;padding:0 24px;}
.track-card{background:white;border:1px solid #eee;border-radius:12px;margin-bottom:20px;overflow:hidden;}
.track-hdr{padding:20px 24px;border-bottom:1px solid #eee;display:flex;justify-content:space-between;align-items:center;}
.track-bdy{padding:24px;}
.steps{display:flex;align-items:flex-start;margin-bottom:20px;position:relative;}
.step{display:flex;flex-direction:column;align-items:center;flex:1;position:relative;}
.step-dot{width:34px;height:34px;border-radius:50%;border:3px solid #eee;background:white;display:flex;align-items:center;justify-content:center;font-size:14px;z-index:1;}
.step-dot.done{background:#0a0a0a;border-color:#0a0a0a;color:white;}
.step-dot.active{background:var(--gold);border-color:var(--gold);}
.step-line{position:absolute;top:16px;left:50%;width:100%;height:3px;background:#eee;z-index:0;}
.step-line.done{background:#0a0a0a;}
.step:last-child .step-line{display:none;}
.step-lbl{font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;color:#888;margin-top:8px;text-align:center;}
.step-lbl.active{color:var(--gold);}
.step-lbl.done{color:#0a0a0a;}
</style></head><body>
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Home</a>
        <a href="/store/track" style="color:var(--gold);">Track Orders</a>
        <a href="/store/orders">History</a>
        {% if session.get("user") %}<a href="/store/logout" style="color:#e74c3c;">Logout</a>{% endif %}
    </div>
</nav>
<div class="track-wrap">
    <h1 style="font-family:\'Playfair Display\',serif;font-size:28px;margin-bottom:8px;">Track Your <span style="color:var(--gold);">Orders</span></h1>
    <p style="color:#888;margin-bottom:28px;">Live status updates for all your orders</p>
    {% if not orders %}
    <div style="text-align:center;padding:60px;background:white;border-radius:12px;border:1px solid #eee;">
        <div style="font-size:60px;margin-bottom:16px;">📦</div>
        <p style="color:#888;">No orders yet. <a href="/store" style="color:var(--gold);font-weight:600;">Start shopping!</a></p>
    </div>
    {% else %}
    {% for o in orders %}
    <div class="track-card">
        <div class="track-hdr">
            <div>
                <div style="font-weight:700;font-size:16px;">Order #{{ o.id }} {{ o.icon }}</div>
                <div style="font-size:12px;color:#888;margin-top:2px;">{{ o.created_at }}{% if o.pm %} · {{ o.pm }}{% endif %}</div>
            </div>
            <div style="text-align:right;">
                <div style="font-weight:700;font-size:18px;color:var(--gold);">&#8358;{{ "{:,.0f}".format(o.total * 1600) }}</div>
                <div style="font-size:12px;color:#888;">{{ o.items|length }} item(s)</div>
            </div>
        </div>
        <div class="track-bdy">
            {% if o.status == "cancelled" %}
            <div style="background:#fee2e2;color:#dc2626;padding:12px 16px;border-radius:8px;font-weight:600;margin-bottom:12px;">&#10060; This order was cancelled</div>
            {% else %}
            <div class="steps">
                {% set steps = [("Confirmed","✅"), ("Processing","⚙️"), ("Shipped","🚚"), ("Delivered","📦")] %}
                {% for sname, sicon in steps %}
                {% set si = loop.index0 %}
                <div class="step">
                    {% if not loop.last %}<div class="step-line {{ 'done' if o.step > si else '' }}"></div>{% endif %}
                    <div class="step-dot {{ 'done' if o.step > si else ('active' if o.step == si else '') }}">{{ sicon }}</div>
                    <div class="step-lbl {{ 'done' if o.step > si else ('active' if o.step == si else '') }}">{{ sname }}</div>
                </div>
                {% endfor %}
            </div>
            {% endif %}
            <div style="font-size:13px;color:#888;margin-top:4px;">
                <strong style="color:#0a0a0a;">Items: </strong>
                {% for item in o.items %}{{ item.name }}{% if item.size %} [{{ item.size }}]{% endif %}{% if not loop.last %}, {% endif %}{% endfor %}
            </div>
        </div>
    </div>
    {% endfor %}
    {% endif %}
</div>
</body></html>'''



@app.route('/store')
def store_home():
    category = request.args.get('category')
    search = request.args.get('search')
    min_price = request.args.get('min_price', type=float)
    max_price = request.args.get('max_price', type=float)
    sort = request.args.get('sort', 'default')
    products = get_products(category, search)
    # Apply price filter
    if min_price is not None:
        products = [p for p in products if p['price'] >= min_price]
    if max_price is not None:
        products = [p for p in products if p['price'] <= max_price]
    # Apply sort
    if sort == 'price_asc':
        products.sort(key=lambda p: p['price'])
    elif sort == 'price_desc':
        products.sort(key=lambda p: p['price'], reverse=True)
    elif sort == 'name':
        products.sort(key=lambda p: p['name'])
    # Group same-name products into one card
    products = group_products(products)
    # New arrivals = products added in the last 24 hours (max 8 grouped cards)
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute("SELECT * FROM products WHERE created_at >= datetime('now', '-24 hours') ORDER BY id DESC LIMIT 64")
    rows = c.fetchall()
    conn.close()
    raw_arrivals = []
    for r in rows:
        nm = r[1]; pt = r[5] if len(r) > 5 else ''; ct = r[4]
        db_img = r[6] if len(r) > 6 else None
        img = db_img if db_img else get_product_image(nm, pt, ct)
        raw_arrivals.append({'id':r[0],'name':nm,'description':r[2],'price':r[3],'category':ct,'type':pt,'image':img,'stock':r[7] if len(r)>7 else 0})
    # Group arrivals same as main products — one card per name
    grouped_arrivals = group_products(raw_arrivals)
    new_arrivals = grouped_arrivals[:8]
    return render_template_string(HOME_HTML, products=products, emoji=product_emoji,
        search=search or '', category=category or 'All', sort=sort,
        min_price=min_price or '', max_price=max_price or '',
        new_arrivals=new_arrivals)

@app.route('/store/login')
def store_login():
    return redirect(url_for('login'))

@app.route('/store/logout')
def store_logout():
    session.clear()
    return redirect(url_for('store_home'))

PROFILE_HTML = '''<!DOCTYPE html>
<html>
<head><title>My Profile - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
.profile-wrap { max-width: 700px; margin: 60px auto; padding: 0 24px; }
.profile-card { background: white; border-radius: 12px; border: 1px solid #eee; overflow: hidden; }
.profile-banner { background: var(--black); height: 120px; position: relative; }
.profile-banner::after { content: ''; position: absolute; inset: 0; background: radial-gradient(ellipse at center, #1a1500, var(--black)); }
.profile-avatar-wrap { padding: 0 32px; margin-top: -50px; position: relative; z-index: 1; }
.profile-avatar {
    width: 100px; height: 100px; border-radius: 50%;
    border: 4px solid white; overflow: hidden;
    background: var(--gold); display: flex; align-items: center;
    justify-content: center; font-size: 40px; font-weight: 700;
    color: var(--black); font-family: "Playfair Display", serif;
}
.profile-avatar img { width: 100%; height: 100%; object-fit: cover; }
.profile-body { padding: 20px 32px 32px; }
.profile-name { font-family: "Playfair Display", serif; font-size: 26px; margin-bottom: 4px; }
.profile-email { color: var(--gray); font-size: 14px; margin-bottom: 20px; }
.profile-badges { display: flex; gap: 10px; margin-bottom: 28px; flex-wrap: wrap; }
.p-badge { padding: 4px 14px; border-radius: 20px; font-size: 12px; font-weight: 600; }
.info-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 28px; }
.info-box { background: var(--light); border-radius: 8px; padding: 16px; }
.info-box .lbl { font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px; color: var(--gray); margin-bottom: 4px; }
.info-box .val { font-size: 15px; font-weight: 600; }
.profile-actions { display: flex; gap: 12px; flex-wrap: wrap; }
</style>
</head>
<body>
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Home</a>
        <a href="/store/profile" class="active">Profile</a>
        <a href="/store/orders">My Orders</a>
        <a href="/store/logout" style="color:#e74c3c;">Logout</a>
    </div>
    <button class="cart-btn" onclick="window.location='/store'">🛒 Shop</button>
</nav>

<div class="profile-wrap">
    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}{% for cat, msg in messages %}
        <div class="flash-msg {{ cat }}" style="border-radius:8px;margin-bottom:16px;">{{ msg }}</div>
      {% endfor %}{% endif %}
    {% endwith %}

    <div class="profile-card">
        <div class="profile-banner"></div>
        <div class="profile-avatar-wrap">
            <div class="profile-avatar">
                {% if user.profile_picture %}
                    <img src="data:image/jpeg;base64,{{ user.profile_picture }}">
                {% else %}
                    {{ user.name[0].upper() }}
                {% endif %}
            </div>
        </div>
        <div class="profile-body">
            <div class="profile-name">{{ user.name }}</div>
            <div class="profile-email">{{ user.email }}</div>
            <div class="profile-badges">
                {% if user.verified %}
                    <span class="p-badge" style="background:#dcfce7;color:#166534;">✓ Verified Account</span>
                {% else %}
                    <span class="p-badge" style="background:#fef9c3;color:#854d0e;">⚠ Unverified</span>
                {% endif %}
                <span class="p-badge" style="background:#dbeafe;color:#1e40af;">🛍️ Customer</span>
                {% if is_admin %}
                    <span class="p-badge" style="background:#1a1500;color:var(--gold);">⭐ Admin</span>
                {% endif %}
            </div>

            <div class="info-grid">
                <div class="info-box">
                    <div class="lbl">Member Since</div>
                    <div class="val">{{ user.registered_at }}</div>
                </div>
                <div class="info-box">
                    <div class="lbl">Total Orders</div>
                    <div class="val">{{ order_count }} order(s)</div>
                </div>
                <div class="info-box">
                    <div class="lbl">Total Spent</div>
                    <div class="val">${{ "%.2f"|format(total_spent) }}</div>
                </div>
                <div class="info-box">
                    <div class="lbl">Account Status</div>
                    <div class="val">{% if user.verified %}Active{% else %}Pending{% endif %}</div>
                </div>
            </div>

            <div class="profile-actions">
                <a href="/store" class="btn-gold">🛍️ Continue Shopping</a>
                <a href="/store/orders" class="btn-outline" style="padding:14px 28px;border-radius:4px;font-weight:600;font-size:14px;letter-spacing:1px;text-transform:uppercase;border:1px solid #ddd;display:inline-block;">📦 My Orders</a>
                <a href="/change-password" class="btn-outline" style="padding:14px 28px;border-radius:4px;font-weight:600;font-size:14px;letter-spacing:1px;text-transform:uppercase;border:1px solid #ddd;display:inline-block;">🔒 Change Password</a>
            </div>

            <!-- PHOTO UPLOAD -->
            <div style="margin-top:28px;padding-top:24px;border-top:1px solid #eee;">
                <h3 style="font-size:15px;font-weight:700;margin-bottom:16px;">📸 Update Profile Photo</h3>
                <form method="POST" action="/store/profile/photo" enctype="multipart/form-data" style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;">
                    <input type="file" name="photo" accept="image/*" required style="padding:8px;border:1.5px solid #e0e0e0;border-radius:6px;font-family:'DM Sans',sans-serif;font-size:13px;">
                    <button type="submit" class="btn-gold" style="padding:10px 24px;">Upload Photo</button>
                </form>
            </div>
        </div>
    </div>
</div>
</body></html>'''

@app.route('/store/profile/photo', methods=['POST'])
def store_profile_photo():
    if 'user' not in session:
        return redirect(url_for('login'))
    if 'photo' in request.files and request.files['photo'].filename:
        photo = base64.b64encode(request.files['photo'].read()).decode('utf-8')
        conn = sqlite3.connect(USERS_DB)
        c = conn.cursor()
        c.execute('UPDATE users SET profile_picture=? WHERE email=?', (photo, session['user']))
        conn.commit()
        conn.close()
        flash('Profile photo updated!', 'success')
    else:
        flash('Please select a photo.', 'error')
    return redirect(url_for('store_profile'))

@app.route('/store/profile')
def store_profile():
    if 'user' not in session:
        flash('Please login to view your profile.', 'error')
        return redirect(url_for('store_login'))
    user = get_user(session['user'])
    if not user:
        return redirect(url_for('store_login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT COUNT(*), SUM(total) FROM orders WHERE user_email = ?', (session['user'],))
    result = c.fetchone()
    conn.close()
    order_count = result[0] or 0
    total_spent = result[1] or 0
    is_admin = session.get('store_admin', False)
    return render_template_string(PROFILE_HTML, user=user, order_count=order_count, total_spent=total_spent, is_admin=is_admin)

@app.route('/store/orders')
def store_orders():
    if 'user' not in session:
        return redirect(url_for('store_login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT id, items, total, status, created_at, payment_method, payment_detail FROM orders WHERE user_email = ? ORDER BY id DESC', (session['user'],))
    except:
        try:
            c.execute('SELECT id, items, total, status, created_at, payment_method FROM orders WHERE user_email = ? ORDER BY id DESC', (session['user'],))
        except:
            c.execute('SELECT id, items, total, status, created_at FROM orders WHERE user_email = ? ORDER BY id DESC', (session['user'],))
    rows = c.fetchall()
    conn.close()
    import json as _json
    saved = {}  # currency handled client-side
    orders = []
    STATUS_MAP = {'confirmed':'confirmed','processing':'processing','shipped':'shipped','delivered':'delivered','cancelled':'cancelled','pending':'confirmed'}
    for r in rows:
        try: items_list = _json.loads(r[1])
        except: items_list = []
        status = STATUS_MAP.get(r[3], 'confirmed')
        pm = r[5] if len(r) > 5 else 'card'
        pd = r[6] if len(r) > 6 else ''
        for item in items_list:
            item['price_display'] = '${:.2f}'.format(item.get('price',0) * item.get('qty',1))
        orders.append({
            'id': r[0],
            'items_list': items_list,
            'item_count': len(items_list),
            'total': r[2],
            'total_display': '${:.2f}'.format(r[2]),
            'status': status,
            'created_at': r[4],
            'payment_method': pm,
            'payment_detail': pd
        })
    return render_template_string(ORDERS_HTML, orders=orders)

@app.route('/store/orders/<int:oid>/cancel', methods=['POST'])
def store_cancel_order(oid):
    if 'user' not in session:
        return jsonify({'success': False, 'message': 'Login required'})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Only allow cancel if order belongs to user and status is confirmed or processing
    c.execute('SELECT status, items FROM orders WHERE id=? AND user_email=?', (oid, session['user']))
    row = c.fetchone()
    if not row:
        conn.close()
        return jsonify({'success': False, 'message': 'Order not found.'})
    status, items_json = row
    if status in ('shipped', 'delivered', 'cancelled'):
        conn.close()
        return jsonify({'success': False, 'message': f'This order cannot be cancelled because it is already {status}.'})
    # Cancel the order — mark as cancelled by customer so admin cannot override
    try:
        c.execute('ALTER TABLE orders ADD COLUMN cancelled_by TEXT DEFAULT ""')
        conn.commit()
    except: pass
    c.execute("UPDATE orders SET status='cancelled', cancelled_by='customer' WHERE id=?", (oid,))
    # Restore stock for each item
    try:
        import json as _j
        items_list = _j.loads(items_json)
        if isinstance(items_list, str):
            items_list = _j.loads(items_list)
        for item in items_list:
            item_id = item.get('id')
            qty = item.get('qty', 1)
            if item_id:
                item_size = item.get('size', '')
                if item_size:
                    try:
                        c.execute('UPDATE product_size_stock SET stock = stock + ? WHERE product_id=? AND size=?', (qty, item_id, item_size))
                    except: pass
                    # Resync products.stock to SUM of all sizes (only when size-based)
                    c.execute('SELECT SUM(stock) FROM product_size_stock WHERE product_id=?', (item_id,))
                    size_total = c.fetchone()[0]
                    if size_total is not None:
                        c.execute('UPDATE products SET stock=? WHERE id=?', (size_total, item_id))
                else:
                    # No size — restore directly to products.stock
                    c.execute('UPDATE products SET stock = stock + ? WHERE id = ?', (qty, item_id))
    except Exception as e:
        print(f'Stock restore error: {e}')
    conn.commit()
    conn.close()
    # Push admin notification about the cancellation
    try:
        import json as _jn
        items_parsed = _jn.loads(items_json)
        if isinstance(items_parsed, str):
            items_parsed = _jn.loads(items_parsed)
        item_summary = ', '.join(
            f"{it.get('name','?')}{(' (' + it.get('desc','') + ')') if it.get('desc') else ''} x{it.get('qty',1)} Size {it.get('size','?')}" for it in items_parsed
        ) if isinstance(items_parsed, list) else 'items unknown'
        from datetime import datetime as _dt2
        now2 = _dt2.now().strftime('%Y-%m-%d %H:%M')
        aconn = sqlite3.connect(STORE_DB)
        ac = aconn.cursor()
        ac.execute('''CREATE TABLE IF NOT EXISTS admin_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT DEFAULT "info",
            title TEXT,
            message TEXT,
            is_read INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )''')
        ac.execute(
            'INSERT INTO admin_notifications (type, title, message, is_read, created_at) VALUES (?,?,?,0,?)',
            ('cancel', f'❌ Order #{oid} Cancelled',
             f'Customer {session.get("user","?")} cancelled Order #{oid}. Items restocked: {item_summary}. Product sizes have been restocked back.', now2)
        )
        aconn.commit()
        aconn.close()
    except Exception as _ae:
        print(f'Admin notification error: {_ae}')
    return jsonify({'success': True})

@app.route('/store/checkout', methods=['POST'])
def store_checkout():
    if 'user' not in session:
        return jsonify({'success': False, 'message': 'Login required'})
    data = request.get_json()
    METHOD_NAMES = {'card':'Card','paypal':'PayPal','bank':'Bank Transfer','ussd':'USSD','crypto':'Crypto','cash':'Cash on Delivery'}
    raw_method = data.get('payment_method', 'card')
    payment_method = METHOD_NAMES.get(raw_method.lower(), raw_method.title())
    payment_detail = data.get('payment_detail', '')
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        if DATABASE_URL:
            c.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_method TEXT DEFAULT ''")
        else:
            c.execute('ALTER TABLE orders ADD COLUMN payment_method TEXT DEFAULT ""')
        conn.commit()
    except: pass
    try:
        if DATABASE_URL:
            c.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_detail TEXT DEFAULT ''")
        else:
            c.execute('ALTER TABLE orders ADD COLUMN payment_detail TEXT DEFAULT ""')
        conn.commit()
    except: pass
    try:
        if DATABASE_URL:
            # PostgreSQL — use %s placeholders and RETURNING to get new order ID
            c.execute("INSERT INTO orders (user_email, items, total, status, payment_method, payment_detail, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (session['user'], data['items'], data['total'], 'confirmed', payment_method, payment_detail, datetime.now().strftime('%Y-%m-%d %H:%M')))
            row = c.fetchone()
            new_order_id = row[0] if row else None
            conn.commit()
        else:
            c.execute('INSERT INTO orders (user_email, items, total, status, payment_method, payment_detail, created_at) VALUES (?,?,?,?,?,?,?)',
                      (session['user'], data['items'], data['total'], 'confirmed', payment_method, payment_detail, datetime.now().strftime('%Y-%m-%d %H:%M')))
            conn.commit()
            new_order_id = c._cur.lastrowid if hasattr(c, '_cur') else None
            if not new_order_id:
                c.execute('SELECT id FROM orders WHERE user_email=? ORDER BY id DESC LIMIT 1', (session['user'],))
                oid_row = c.fetchone()
                new_order_id = oid_row[0] if oid_row else None
    except Exception as e:
        print(f'Order insert error: {e}')
        conn.close()
        return jsonify({'success': False, 'message': 'Failed to save order. Please try again.'})
    # Auto-reduce stock for each item ordered
    try:
        import json as _js
        items_list = _js.loads(data['items'])
        if isinstance(items_list, str):
            items_list = _js.loads(items_list)
        ph = '%s' if DATABASE_URL else '?'
        for item in items_list:
            item_id = item.get('id')
            qty = item.get('qty', 1)
            if item_id:
                item_size = item.get('size', '')
                if item_size:
                    try:
                        c.execute(f'UPDATE product_size_stock SET stock = CASE WHEN stock - {ph} < 0 THEN 0 ELSE stock - {ph} END WHERE product_id={ph} AND size={ph}', (qty, qty, item_id, item_size))
                    except: pass
                    try:
                        c.execute(f'SELECT SUM(stock) FROM product_size_stock WHERE product_id={ph}', (item_id,))
                        size_total = c.fetchone()[0]
                        if size_total is not None:
                            c.execute(f'UPDATE products SET stock={ph} WHERE id={ph}', (size_total, item_id))
                    except: pass
                else:
                    try:
                        c.execute(f'UPDATE products SET stock = CASE WHEN stock - {ph} < 0 THEN 0 ELSE stock - {ph} END WHERE id = {ph}', (qty, qty, item_id))
                    except: pass
    except Exception as e:
        print(f'Stock reduction error: {e}')
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'order_id': new_order_id})
def store_admin():
    if not session.get('store_admin'):
        return redirect(url_for('store_login'))
    import json
    products = get_products()
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM orders')
    total_orders = c.fetchone()[0]
    c.execute('SELECT SUM(total) FROM orders')
    total_revenue = c.fetchone()[0] or 0
    c.execute('SELECT id, user_email, items, total, status, created_at FROM orders ORDER BY id DESC')
    order_rows = c.fetchall()
    conn.close()
    all_orders = []
    for r in order_rows:
        try:
            items_list = json.loads(r[2])
        except:
            items_list = []
        all_orders.append({'id': r[0], 'user_email': r[1], 'items_list': items_list, 'total': r[3], 'status': r[4], 'created_at': r[5]})
    # Get users with order stats
    uconn = sqlite3.connect(USERS_DB)
    uc = uconn.cursor()
    uc.execute('SELECT name, email, verified FROM users')
    user_rows = uc.fetchall()
    uconn.close()
    all_users = []
    for u in user_rows:
        conn2 = sqlite3.connect(STORE_DB)
        c2 = conn2.cursor()
        c2.execute('SELECT COUNT(*), SUM(total) FROM orders WHERE user_email = ?', (u[1],))
        stats = c2.fetchone()
        conn2.close()
        all_users.append({'name': u[0], 'email': u[1], 'verified': u[2], 'order_count': stats[0] or 0, 'total_spent': stats[1] or 0})
    low_stock_products = [p for p in products if p['stock'] <= 5]
    low_stock_count = len(low_stock_products)
    return render_template_string(ADMIN_HTML, products=products, total_products=len(products), total_orders=total_orders, total_revenue=total_revenue, all_orders=all_orders, all_users=all_users, low_stock_products=low_stock_products, low_stock_count=low_stock_count)

@app.route('/store/admin/order/<int:oid>/status', methods=['POST'])
def store_admin_order_status(oid):
    if not session.get('store_admin'):
        return redirect(url_for('store_login'))
    status = request.form.get('status')
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Get user email before updating
    c.execute('SELECT user_email FROM orders WHERE id=?', (oid,))
    row = c.fetchone()
    c.execute('UPDATE orders SET status = ? WHERE id = ?', (status, oid))
    conn.commit()
    conn.close()
    # Push notification to user
    if row:
        user_email = row[0]
        notif_map = {
            'confirmed':   ('✅', 'Order Confirmed',   f'Your order #{oid} has been confirmed and is being prepared.'),
            'processing':  ('📦', 'Order Processing',  f'Your order #{oid} is now being packed.'),
            'shipped':     ('🚚', 'Order Shipped!',    f'Great news! Your order #{oid} is on its way to you.'),
            'delivered':   ('🎉', 'Order Delivered!',  f'Your order #{oid} has been delivered. Enjoy your purchase!'),
            'cancelled':   ('❌', 'Order Cancelled',   f'Your order #{oid} has been cancelled.'),
        }
        if status in notif_map:
            icon, title, msg = notif_map[status]
            push_notification(user_email, 'order', f'{icon} {title}', msg)
    flash(f'Order #{oid} updated to {status}!', 'success')
    return redirect(url_for('store_admin'))

@app.route('/store/admin/add', methods=['POST'])
def store_admin_add():
    if not session.get('store_admin'):
        return redirect(url_for('store_login'))
    name = request.form.get('name')
    price = float(request.form.get('price'))
    category = request.form.get('category')
    stock = int(request.form.get('stock', 10))
    description = request.form.get('description', '')
    image = None
    if 'image' in request.files and request.files['image'].filename:
        image = base64.b64encode(request.files['image'].read()).decode('utf-8')
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('INSERT INTO products (name, description, price, category, image, stock, created_at) VALUES (?,?,?,?,?,?,?)',
              (name, description, price, category, image, stock, datetime.now().strftime('%Y-%m-%d')))
    conn.commit()
    conn.close()
    flash(f'{name} added successfully!', 'success')
    return redirect(url_for('store_admin'))

@app.route('/store/admin/product/<int:pid>/edit', methods=['POST'])
def admin_edit_product(pid):
    if not session.get('store_admin'):
        return jsonify({'success': False})
    data = request.get_json()
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    if 'price' in data:
        c.execute('UPDATE products SET price=? WHERE id=?', (float(data['price']), pid))
    if 'stock' in data:
        c.execute('UPDATE products SET stock=? WHERE id=?', (int(data['stock']), pid))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/store/admin/delete/<int:pid>')
def store_admin_delete(pid):
    if not session.get('store_admin'):
        return redirect(url_for('store_login'))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('DELETE FROM products WHERE id = ?', (pid,))
    conn.commit()
    conn.close()
    flash('Product deleted!', 'success')
    return redirect(url_for('store_admin'))

ORDERS_HTML = '''<!DOCTYPE html>
<html>
<head><title>My Orders - Elite Cloth Store</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + STORE_STYLE + '''
.order-card { background:white; border:1px solid #eee; border-radius:12px; margin-bottom:20px; overflow:hidden; transition:box-shadow 0.2s; }
.order-card:hover { box-shadow:0 8px 24px rgba(0,0,0,0.08); }
.order-header { background:var(--black); padding:16px 24px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; }
.order-header-id { color:var(--gold); font-weight:700; font-size:15px; }
.order-header-date { color:#888; font-size:12px; }
.order-header-total { color:white; font-weight:700; font-size:16px; }
.order-body { padding:24px; }
.order-items-list { margin-bottom:20px; }
.order-item-row { display:flex; justify-content:space-between; font-size:13px; padding:6px 0; border-bottom:1px solid #f5f5f5; }
.track-steps { display:flex; align-items:flex-start; gap:0; margin:28px 0; position:relative; }
.track-steps::before { content:''; position:absolute; top:20px; left:20px; right:20px; height:2px; background:#eee; z-index:0; }
.track-step { flex:1; display:flex; flex-direction:column; align-items:center; gap:8px; position:relative; z-index:1; }
.track-dot { width:40px; height:40px; border-radius:50%; border:3px solid #eee; background:white; display:flex; align-items:center; justify-content:center; font-size:18px; transition:all 0.3s; }
.track-dot.done { background:var(--gold); border-color:var(--gold); }
.track-dot.active { background:var(--black); border-color:var(--black); }
.track-label { font-size:11px; font-weight:600; text-align:center; color:var(--gray); text-transform:uppercase; letter-spacing:0.3px; }
.track-label.done, .track-label.active { color:var(--black); }
</style>
</head>
<body>
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Home</a>
        <a href="/store/orders" class="active" style="color:var(--gold)">My Orders</a>
        <a href="/store/profile">Profile</a>
        <a href="/store/wishlist">❤️ Wishlist</a>
        <a href="/store/logout" style="color:#e74c3c;">Logout</a>
    </div>
    <button class="cart-btn" onclick="window.location='/store'">🛒 Shop</button>
</nav>
<div style="max-width:820px;margin:48px auto;padding:0 24px;">
    <h1 style="font-family:'Playfair Display',serif;font-size:32px;margin-bottom:8px;">My <span style="color:var(--gold)">Orders</span></h1>
    <p style="color:var(--gray);margin-bottom:32px;">Track and manage your purchases</p>
    {% if orders %}
        {% for o in orders %}
        <div class="order-card" id="order-card-{{ o.id }}">
            <div class="order-header">
                <span class="order-header-id">Order #{{ o.id }}</span>
                <span class="order-header-date">📅 {{ o.created_at }}</span>
                <span class="order-header-total" data-usd="{{ o.total }}">${{ "%.2f"|format(o.total) }}</span>
            </div>
            <div class="order-body">
                {% set steps = [('confirmed','✅','Confirmed'),('processing','⚙️','Processing'),('shipped','🚚','Shipped'),('delivered','📦','Delivered')] %}
                {% set status_order = ['confirmed','processing','shipped','delivered'] %}
                <div class="track-steps" style="margin-bottom:24px;">
                    {% for s_key, s_icon, s_label in steps %}
                    {% set is_done = status_order.index(s_key) < status_order.index(o.status) if o.status in status_order else false %}
                    {% set is_active = o.status == s_key %}
                    <div class="track-step">
                        <div class="track-dot {% if is_done %}done{% elif is_active %}active{% endif %}">
                            {% if is_done %}✓{% else %}{{ s_icon }}{% endif %}
                        </div>
                        <div class="track-label {% if is_done or is_active %}done{% endif %}">{{ s_label }}</div>
                    </div>
                    {% endfor %}
                </div>
                {% if o.status == 'cancelled' %}
                <div style="background:#fee2e2;border-radius:8px;padding:12px 16px;margin-bottom:16px;color:#dc2626;font-size:13px;font-weight:600;">❌ This order was cancelled</div>
                {% endif %}
                <div class="order-items-list">
                    <div style="font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;color:#888;margin-bottom:8px;">Items Ordered</div>
                    {% for item in o.items_list %}
                    <div class="order-item-row">
                        <span>
                            {{ item.name }} × {{ item.qty }}
                            <div style="font-size:11px;color:#888;font-weight:400;margin-top:2px;">{% if item.size %}Size: {{ item.size }}{% endif %}{% if item.size and item.desc %} · {% endif %}{% if item.desc %}{{ item.desc }}{% endif %}</div>
                        </span>
                        <span style="font-weight:600;" data-usd="{{ item.price * item.qty }}">${{ "%.2f"|format(item.price * item.qty) }}</span>
                    </div>
                    {% endfor %}
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
                    <span style="font-size:12px;color:var(--gray);">Payment: <strong>{{ o.payment_method or 'Card' }}</strong>{% if o.payment_detail %} · <span style="color:#555;">{{ o.payment_detail }}</span>{% endif %}</span>
                    <div style="display:flex;gap:8px;flex-wrap:wrap;">
                        {% if o.status not in ('shipped','delivered','cancelled') %}
                        <button data-cancel-btn onclick="confirmCancel({{ o.id }})" style="padding:10px 18px;background:#fee2e2;color:#dc2626;border:1.5px solid #fca5a5;border-radius:4px;font-size:13px;font-weight:700;cursor:pointer;font-family:inherit;">❌ Cancel Order</button>
                        {% endif %}
                        <a href="/store/orders/{{ o.id }}/track" style="padding:10px 20px;background:var(--black);color:var(--gold);border-radius:4px;font-size:13px;font-weight:700;display:inline-block;text-decoration:none;">📍 Track Order</a>
                        <a href="/store" class="btn-gold" style="padding:10px 24px;border-radius:4px;font-size:13px;font-weight:700;display:inline-block;">🛍️ Shop Again</a>
                    </div>
                </div>
            </div>
        </div>
        {% endfor %}
    {% else %}
    <div style="text-align:center;padding:80px 0;color:#888;">
        <div style="font-size:60px;margin-bottom:16px;">📦</div>
        <p style="font-size:18px;font-weight:600;margin-bottom:8px;">No orders yet</p>
        <p style="margin-bottom:24px;">Start shopping to see your orders here!</p>
        <a href="/store" class="btn-gold">Start Shopping</a>
    </div>
    {% endif %}
</div>

<!-- Cancel Confirmation Modal -->
<div id="cancelModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:999;align-items:center;justify-content:center;padding:20px;">
  <div style="background:white;border-radius:16px;padding:36px 28px;max-width:380px;width:100%;text-align:center;box-shadow:0 20px 60px rgba(0,0,0,0.3);">
    <!-- Confirm state -->
    <div id="cancelConfirmState">
      <div style="font-size:48px;margin-bottom:12px;">⚠️</div>
      <div style="font-family:'Playfair Display',serif;font-size:20px;font-weight:700;margin-bottom:8px;">Cancel Order?</div>
      <div style="font-size:14px;color:#888;margin-bottom:24px;line-height:1.6;">Are you sure you want to cancel this order? This action cannot be undone. Your items will be restocked.</div>
      <div style="display:flex;gap:10px;">
        <button onclick="closeCancelModal()" style="flex:1;padding:13px;background:#f5f5f5;color:#333;border:none;border-radius:8px;font-size:14px;font-weight:600;cursor:pointer;font-family:inherit;">Keep Order</button>
        <button id="confirmCancelBtn" onclick="doCancel()" style="flex:1;padding:13px;background:#dc2626;color:white;border:none;border-radius:8px;font-size:14px;font-weight:700;cursor:pointer;font-family:inherit;">Yes, Cancel</button>
      </div>
    </div>
    <!-- Processing state -->
    <div id="cancelProcessingState" style="display:none;">
      <div style="font-size:48px;margin-bottom:16px;">⏳</div>
      <div style="font-family:'Playfair Display',serif;font-size:20px;font-weight:700;margin-bottom:8px;">Processing Cancellation</div>
      <div style="font-size:14px;color:#888;margin-bottom:20px;line-height:1.6;">Please wait, this may take up to 2 minutes...</div>
      <div style="background:#f5f5f5;border-radius:8px;height:6px;overflow:hidden;">
        <div id="cancelProgressBar" style="height:100%;background:#dc2626;width:0%;transition:width 0.5s ease;border-radius:8px;"></div>
      </div>
      <div style="font-size:12px;color:#aaa;margin-top:10px;">Do not close this page</div>
    </div>
  </div>
</div>

<script>
let _cancelOid = null;
function confirmCancel(oid) {
  _cancelOid = oid;
  const m = document.getElementById('cancelModal');
  m.style.display = 'flex';
}
function closeCancelModal() {
  document.getElementById('cancelModal').style.display = 'none';
  _cancelOid = null;
}
function doCancel() {
  if (!_cancelOid) return;
  // Switch to processing state
  document.getElementById('cancelConfirmState').style.display = 'none';
  document.getElementById('cancelProcessingState').style.display = 'block';
  // Animate progress bar over ~10 seconds (actual cancel is instant, but show UX)
  let progress = 0;
  const bar = document.getElementById('cancelProgressBar');
  const interval = setInterval(() => {
    progress += Math.random() * 8 + 2;
    if (progress > 90) progress = 90;
    bar.style.width = progress + '%';
  }, 400);
  // Show loading banner on the order card immediately
  const card = document.getElementById('order-card-' + _cancelOid);
  let loadingBanner = null;
  if (card) {
    const body = card.querySelector('.order-body');
    if (body) {
      loadingBanner = document.createElement('div');
      loadingBanner.id = 'loading-banner-' + _cancelOid;
      loadingBanner.style.cssText = 'background:#fef9c3;border:1.5px solid #fcd34d;border-radius:8px;padding:12px 16px;margin-bottom:16px;color:#854d0e;font-size:13px;font-weight:600;display:flex;align-items:center;gap:8px;';
      loadingBanner.innerHTML = '<span style="font-size:18px;">⏳</span> Cancellation in progress... please wait up to 2 minutes.';
      body.insertBefore(loadingBanner, body.firstChild);
    }
  }
  fetch('/store/orders/' + _cancelOid + '/cancel', { method: 'POST' })
    .then(r => r.json()).then(d => {
      clearInterval(interval);
      bar.style.width = '100%';
      setTimeout(() => {
        document.getElementById('cancelModal').style.display = 'none';
        // Reset modal states for next use
        document.getElementById('cancelConfirmState').style.display = 'block';
        document.getElementById('cancelProcessingState').style.display = 'none';
        bar.style.width = '0%';
        if (d.success) {
          // Remove loading banner, add cancelled banner
          if (card) {
            if (loadingBanner) loadingBanner.remove();
            const cancelBtn = card.querySelector('[data-cancel-btn]');
            if (cancelBtn) cancelBtn.remove();
            const body = card.querySelector('.order-body');
            if (body && !body.querySelector('.cancelled-banner')) {
              const banner = document.createElement('div');
              banner.className = 'cancelled-banner';
              banner.style.cssText = 'background:#fee2e2;border-radius:8px;padding:12px 16px;margin-bottom:16px;color:#dc2626;font-size:13px;font-weight:600;';
              banner.textContent = '❌ This order was cancelled';
              body.insertBefore(banner, body.firstChild);
            }
          }
          showToast('Order #' + _cancelOid + ' has been cancelled.');
        } else {
          if (loadingBanner) loadingBanner.remove();
          showToast('❌ ' + (d.message || 'Could not cancel order.'));
        }
        _cancelOid = null;
      }, 600);
    }).catch(() => {
      clearInterval(interval);
      document.getElementById('cancelModal').style.display = 'none';
      document.getElementById('cancelConfirmState').style.display = 'block';
      document.getElementById('cancelProcessingState').style.display = 'none';
      bar.style.width = '0%';
      if (loadingBanner) loadingBanner.remove();
      showToast('Something went wrong. Try again.');
      _cancelOid = null;
    });
}
// Close modal on backdrop click
document.getElementById('cancelModal').addEventListener('click', function(e) {
  if (e.target === this) closeCancelModal();
});
(function(){
  const saved = JSON.parse(localStorage.getItem('elite_settings')||'{}');
  const cur = saved.currency || 'USD';
  const RATES={USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5};
  const SYMBOLS={USD:'$',NGN:'₦',GBP:'£',EUR:'€',GHS:'₵'};
  const rate = RATES[cur]||1, sym = SYMBOLS[cur]||'$';
  document.querySelectorAll('[data-usd]').forEach(el=>{
    const usd = parseFloat(el.dataset.usd);
    if(!isNaN(usd)) el.textContent = rate>=100 ? sym+Math.round(usd*rate).toLocaleString() : sym+(usd*rate).toFixed(2);
  });
})();
</script>
</body></html>'''

ADMIN_HTML = '''<!DOCTYPE html>
<html>
<head><title>Store Admin - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''</style>
</head>
<body>
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Store</a>
        <a href="/store/admin" class="active" style="color:var(--gold)">Admin</a>
        <a href="/store/logout" style="color:#e74c3c;">Logout</a>
    </div>
    <button class="cart-btn" onclick="window.location='/store'">View Store</button>
</nav>
<div class="admin-wrap">
    <div class="admin-topbar">
        <h1>Store <span style="color:var(--gold)">Admin</span></h1>
        <div style="font-size:12px;color:#888;margin-top:4px;">All amounts shown in: <strong id="adminCurLabel" style="color:var(--gold)">USD</strong> &nbsp;·&nbsp; <a href="/store/settings" style="color:var(--gold);font-size:12px;">Change currency</a></div>
    </div>
    {% if low_stock_count > 0 %}
    <div style="background:#fef9c3;border:1.5px solid #fcd34d;border-radius:10px;padding:14px 20px;margin-bottom:24px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;">
        <div style="display:flex;align-items:center;gap:10px;">
            <span style="font-size:22px;">⚠️</span>
            <div>
                <div style="font-weight:700;font-size:14px;color:#854d0e;">Low Stock Alert</div>
                <div style="font-size:13px;color:#92400e;">{{ low_stock_count }} product(s) have 5 or fewer items left</div>
            </div>
        </div>
        <button onclick="showTab('products')" style="padding:8px 18px;background:#854d0e;color:white;border:none;border-radius:6px;font-size:12px;font-weight:700;cursor:pointer;font-family:DM Sans,sans-serif;">View Products</button>
    </div>
    {% endif %}
    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}{% for cat, msg in messages %}
        <div class="flash-msg {{ cat }}">{{ msg }}</div>
      {% endfor %}{% endif %}
    {% endwith %}
    <div class="admin-grid">
        <div class="admin-stat"><div class="num">{{ total_products }}</div><div class="lbl">Total Products</div></div>
        <div class="admin-stat"><div class="num">{{ total_orders }}</div><div class="lbl">Total Orders</div></div>
        <div class="admin-stat"><div class="num admin-money" data-usd="{{ total_revenue }}">${{ "%.2f"|format(total_revenue) }}</div><div class="lbl">Total Revenue</div></div>
    </div>
    <div class="form-card">
        <h2>Add New Product</h2>
        <form method="POST" action="/store/admin/add" enctype="multipart/form-data">
            <div class="form-row">
                <div class="form-group"><label>Product Name</label><input type="text" name="name" required></div>
                <div class="form-group"><label>Price ($)</label><input type="number" name="price" step="0.01" required></div>
            </div>
            <div class="form-row">
                <div class="form-group"><label>Category</label>
                    <select name="category"><option>Men</option><option>Women</option><option>Kids</option></select>
                </div>
                <div class="form-group"><label>Type</label><input type="text" name="type" placeholder="e.g. T-Shirts, Jeans..."></div>
            </div>
            <div class="form-row">
                <div class="form-group"><label>Stock</label><input type="number" name="stock" value="10"></div>
            </div>
            <div class="form-group"><label>Description</label><textarea name="description" rows="2"></textarea></div>
            <div class="form-group"><label>Product Image</label><input type="file" name="image" accept="image/*"></div>
            <button type="submit" class="btn-gold" style="padding:12px 32px;">Add Product</button>
        </form>
    </div>
    <div style="display:flex;gap:0;margin-bottom:24px;border-bottom:2px solid #eee;">
        <button onclick="showTab('products')" id="tab-products" style="padding:12px 28px;border:none;background:none;font-family:'DM Sans',sans-serif;font-size:14px;font-weight:700;cursor:pointer;border-bottom:3px solid var(--gold);margin-bottom:-2px;color:var(--black);">🛍️ Products</button>
        <button onclick="showTab('orders')" id="tab-orders" style="padding:12px 28px;border:none;background:none;font-family:'DM Sans',sans-serif;font-size:14px;font-weight:600;cursor:pointer;color:#888;">📦 Orders</button>
        <button onclick="showTab('users')" id="tab-users" style="padding:12px 28px;border:none;background:none;font-family:'DM Sans',sans-serif;font-size:14px;font-weight:600;cursor:pointer;color:#888;">👥 Users</button>
    </div>
    <div id="tab-content-products">
        <h2 style="font-family:'Playfair Display',serif;margin-bottom:20px;">All Products</h2>
        <table>
            <thead><tr><th>Name</th><th>Category</th><th>Type</th><th>Price</th><th>Stock</th><th>Actions</th></tr></thead>
            <tbody>
            {% for p in products %}
            <tr id="row-{{ p.id }}">
                <td>{{ p.name }}</td>
                <td><span class="badge badge-{{ p.category.lower() }}">{{ p.category }}</span></td>
                <td style="font-size:12px;color:#888;">{{ p.type }}</td>
                <td>
                    <span id="price-display-{{ p.id }}" class="admin-money" data-usd="{{ p.price }}" style="font-weight:700;">${{ "%.2f"|format(p.price) }}</span>
                    <input id="price-input-{{ p.id }}" type="number" step="0.01" min="0" value="{{ p.price }}"
                        style="display:none;width:90px;padding:4px 8px;border:1.5px solid #c9a84c;border-radius:6px;font-size:13px;font-family:'DM Sans',sans-serif;">
                    <span id="price-cur-lbl-{{ p.id }}" style="display:none;font-size:11px;color:#c9a84c;font-weight:700;margin-left:3px;"></span>
                    <button id="price-edit-{{ p.id }}" onclick="editPrice({{ p.id }})" style="margin-left:6px;padding:3px 8px;background:#f5f5f0;border:1px solid #ddd;border-radius:4px;font-size:11px;cursor:pointer;">✏️</button>
                    <button id="price-save-{{ p.id }}" onclick="savePrice({{ p.id }})" style="display:none;margin-left:4px;padding:3px 8px;background:#c9a84c;color:white;border:none;border-radius:4px;font-size:11px;cursor:pointer;font-weight:700;">Save</button>
                    <button id="price-cancel-{{ p.id }}" onclick="cancelPrice({{ p.id }})" style="display:none;margin-left:2px;padding:3px 8px;background:#eee;border:none;border-radius:4px;font-size:11px;cursor:pointer;">✕</button>
                </td>
                <td>
                    <span id="stock-display-{{ p.id }}" style="{% if p.stock <= 5 %}color:#dc2626;font-weight:700;{% endif %}">{{ p.stock }} {% if p.stock <= 5 %}⚠️{% endif %}</span>
                    <input id="stock-input-{{ p.id }}" type="number" min="0" value="{{ p.stock }}"
                        style="display:none;width:70px;padding:4px 8px;border:1.5px solid #c9a84c;border-radius:6px;font-size:13px;font-family:'DM Sans',sans-serif;">
                    <button id="stock-edit-{{ p.id }}" onclick="editStock({{ p.id }})" style="margin-left:4px;padding:3px 8px;background:#f5f5f0;border:1px solid #ddd;border-radius:4px;font-size:11px;cursor:pointer;">✏️</button>
                    <button id="stock-save-{{ p.id }}" onclick="saveStock({{ p.id }})" style="display:none;margin-left:4px;padding:3px 8px;background:#c9a84c;color:white;border:none;border-radius:4px;font-size:11px;cursor:pointer;font-weight:700;">Save</button>
                    <button id="stock-cancel-{{ p.id }}" onclick="cancelStock({{ p.id }}, {{ p.stock }})" style="display:none;margin-left:2px;padding:3px 8px;background:#eee;border:none;border-radius:4px;font-size:11px;cursor:pointer;">✕</button>
                </td>
                <td><a href="/store/admin/delete/{{ p.id }}" class="btn-sm btn-danger" onclick="return confirm('Delete {{ p.name }}?')">Delete</a></td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
    </div>
    <div id="tab-content-orders" style="display:none;">
        <h2 style="font-family:'Playfair Display',serif;margin-bottom:20px;">All Orders</h2>
        {% if all_orders %}
        <table>
            <thead><tr><th>#</th><th>Customer</th><th>Items</th><th>Total</th><th>Status</th><th>Date</th><th>Actions</th></tr></thead>
            <tbody>
            {% for o in all_orders %}
            <tr>
                <td style="font-weight:700">#{{ o.id }}</td>
                <td style="font-size:13px;">{{ o.user_email }}</td>
                <td><div style="font-size:12px;color:#555;max-width:180px;">{% for item in o.items_list %}<div>{{ item.name }} × {{ item.qty }}</div>{% endfor %}</div></td>
                <td style="font-weight:700;color:var(--gold)"><span class="admin-money" data-usd="{{ o.total }}">${{ "%.2f"|format(o.total) }}</span></td>
                <td><span class="badge" style="{% if o.status=='delivered' %}background:#dcfce7;color:#166534;{% elif o.status=='shipped' %}background:#dbeafe;color:#1e40af;{% elif o.status=='cancelled' %}background:#fee2e2;color:#dc2626;{% else %}background:#fef9c3;color:#854d0e;{% endif %}">{{ o.status }}</span></td>
                <td style="font-size:12px;color:#888;">{{ o.created_at }}</td>
                <td>
                    <form method="POST" action="/store/admin/order/{{ o.id }}/status" style="display:flex;gap:6px;align-items:center;">
                        <select name="status" style="padding:4px 8px;border:1px solid #ddd;border-radius:4px;font-size:12px;font-family:'DM Sans',sans-serif;">
                            <option {% if o.status=='confirmed' %}selected{% endif %}>confirmed</option>
                            <option {% if o.status=='processing' %}selected{% endif %}>processing</option>
                            <option {% if o.status=='shipped' %}selected{% endif %}>shipped</option>
                            <option {% if o.status=='delivered' %}selected{% endif %}>delivered</option>
                            <option {% if o.status=='cancelled' %}selected{% endif %}>cancelled</option>
                        </select>
                        <button type="submit" class="btn-sm" style="background:#dbeafe;color:#1e40af;">Update</button>
                    </form>
                </td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
        {% else %}
        <div style="text-align:center;padding:60px 0;color:#888;"><div style="font-size:60px;margin-bottom:16px;">📦</div><p>No orders yet!</p></div>
        {% endif %}
    </div>
    <div id="tab-content-users" style="display:none;">
        <h2 style="font-family:'Playfair Display',serif;margin-bottom:20px;">All Users</h2>
        {% if all_users %}
        <table>
            <thead><tr><th>Name</th><th>Email</th><th>Verified</th><th>Orders</th><th>Total Spent</th></tr></thead>
            <tbody>
            {% for u in all_users %}
            <tr>
                <td style="font-weight:600">{{ u.name }}</td>
                <td style="color:#555;font-size:13px;">{{ u.email }}</td>
                <td>{% if u.verified %}<span class="badge" style="background:#dcfce7;color:#166534;">✓ Verified</span>{% else %}<span class="badge" style="background:#fee2e2;color:#dc2626;">✗ Unverified</span>{% endif %}</td>
                <td style="font-weight:600">{{ u.order_count }}</td>
                <td style="font-weight:700;color:var(--gold)"><span class="admin-money" data-usd="{{ u.total_spent }}">${{ "%.2f"|format(u.total_spent) }}</span></td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
        {% else %}
        <div style="text-align:center;padding:60px 0;color:#888;"><div style="font-size:60px;margin-bottom:16px;">👥</div><p>No users yet!</p></div>
        {% endif %}
    </div>
</div>
<script>
function showTab(name) {
    ['products','orders','users'].forEach(t => {
        document.getElementById('tab-content-' + t).style.display = t === name ? 'block' : 'none';
        const btn = document.getElementById('tab-' + t);
        btn.style.borderBottom = t === name ? '3px solid var(--gold)' : 'none';
        btn.style.fontWeight = t === name ? '700' : '600';
        btn.style.color = t === name ? 'var(--black)' : '#888';
    });
}

// ── Currency helpers (shared) ──
const _ADMIN_RATES   = { USD:1, NGN:1600, GBP:0.79, EUR:0.92, GHS:15.5 };
const _ADMIN_SYMBOLS = { USD:'$', NGN:'₦', GBP:'£', EUR:'€', GHS:'₵' };
const _adminSaved    = JSON.parse(localStorage.getItem('elite_settings') || '{}');
const _adminCur      = _adminSaved.currency || 'USD';
const _adminRate     = _ADMIN_RATES[_adminCur]  || 1;
const _adminSymbol   = _ADMIN_SYMBOLS[_adminCur] || '$';

function _fmtAdminPrice(usd) {
    const converted = usd * _adminRate;
    return _adminRate >= 100
        ? _adminSymbol + converted.toLocaleString(undefined, {maximumFractionDigits:0})
        : _adminSymbol + converted.toFixed(2);
}
function _toUSD(displayVal) {
    // Input is in the selected currency — convert back to USD for storage
    return displayVal / _adminRate;
}

// ── Inline price editing ──
function editPrice(id) {
    // Set input placeholder and current value in selected currency
    const usd = parseFloat(document.getElementById('price-display-'+id).dataset.usd || 0);
    const inCurrency = parseFloat((usd * _adminRate).toFixed(_adminRate >= 100 ? 0 : 2));
    const inp = document.getElementById('price-input-'+id);
    inp.value = inCurrency;
    inp.placeholder = _adminSymbol + ' amount in ' + _adminCur;
    // Show suffix label with currency
    const lbl = document.getElementById('price-cur-lbl-'+id);
    if(lbl) { lbl.textContent = _adminCur; lbl.style.display='inline'; }
    document.getElementById('price-display-'+id).style.display='none';
    document.getElementById('price-edit-'+id).style.display='none';
    inp.style.display='inline-block';
    document.getElementById('price-save-'+id).style.display='inline-block';
    document.getElementById('price-cancel-'+id).style.display='inline-block';
    inp.focus();
}
function cancelPrice(id) {
    document.getElementById('price-display-'+id).style.display='inline';
    document.getElementById('price-edit-'+id).style.display='inline-block';
    document.getElementById('price-input-'+id).style.display='none';
    document.getElementById('price-save-'+id).style.display='none';
    document.getElementById('price-cancel-'+id).style.display='none';
    const lbl = document.getElementById('price-cur-lbl-'+id);
    if(lbl) lbl.style.display='none';
}
function savePrice(id) {
    const displayVal = parseFloat(document.getElementById('price-input-'+id).value);
    if (isNaN(displayVal) || displayVal <= 0) { alert('Enter a valid price in ' + _adminCur); return; }
    const usdVal = _toUSD(displayVal);
    fetch('/store/admin/product/'+id+'/edit', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({price: usdVal})
    }).then(r=>r.json()).then(d=>{
        if(d.success){
            const disp = document.getElementById('price-display-'+id);
            disp.dataset.usd = usdVal;
            disp.textContent = _fmtAdminPrice(usdVal);
            cancelPrice(id);
            showAdminToast('✅ Price updated to ' + _fmtAdminPrice(usdVal));
        }
    });
}

// ── Inline stock editing ──
function editStock(id) {
    document.getElementById('stock-display-'+id).style.display='none';
    document.getElementById('stock-edit-'+id).style.display='none';
    document.getElementById('stock-input-'+id).style.display='inline-block';
    document.getElementById('stock-save-'+id).style.display='inline-block';
    document.getElementById('stock-cancel-'+id).style.display='inline-block';
    document.getElementById('stock-input-'+id).focus();
}
function cancelStock(id, orig) {
    document.getElementById('stock-input-'+id).value = orig;
    document.getElementById('stock-display-'+id).style.display='inline';
    document.getElementById('stock-edit-'+id).style.display='inline-block';
    document.getElementById('stock-input-'+id).style.display='none';
    document.getElementById('stock-save-'+id).style.display='none';
    document.getElementById('stock-cancel-'+id).style.display='none';
}
function saveStock(id) {
    const val = parseInt(document.getElementById('stock-input-'+id).value);
    if (isNaN(val) || val < 0) { alert('Enter a valid stock number'); return; }
    fetch('/store/admin/product/'+id+'/edit', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({stock: val})
    }).then(r=>r.json()).then(d=>{
        if(d.success){
            const disp = document.getElementById('stock-display-'+id);
            disp.textContent = val + (val <= 5 ? ' ⚠️' : '');
            disp.style.color = val <= 5 ? '#dc2626' : '';
            disp.style.fontWeight = val <= 5 ? '700' : '';
            cancelStock(id, val);
            showAdminToast('Stock updated!');
        }
    });
}

function showAdminToast(msg) {
    const t = document.createElement('div');
    t.style.cssText = 'position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#0a0a0a;color:#c9a84c;padding:12px 28px;border-radius:40px;font-size:14px;font-weight:700;z-index:9999;';
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 2500);
}

// ── Currency conversion ──
(function() {
    const RATES   = { USD:1, NGN:1600, GBP:0.79, EUR:0.92, GHS:15.5 };
    const SYMBOLS = { USD:'$', NGN:'₦', GBP:'£', EUR:'€', GHS:'₵' };
    const saved   = JSON.parse(localStorage.getItem('elite_settings') || '{}');
    const cur     = saved.currency || 'USD';
    const rate    = RATES[cur]  || 1;
    const symbol  = SYMBOLS[cur] || '$';
    document.querySelectorAll('.admin-money').forEach(el => {
        const usd = parseFloat(el.dataset.usd || 0);
        const converted = usd * rate;
        el.textContent = rate >= 100
            ? symbol + converted.toLocaleString(undefined, {maximumFractionDigits:0})
            : symbol + converted.toFixed(2);
    });
    // Update the currency label in the header
    const lbl = document.getElementById('adminCurLabel');
    if (lbl) lbl.textContent = cur;
})();
</script>
</body></html>'''

SETTINGS_HTML = '''<!DOCTYPE html>
<html>
<head><title>Settings - Elite Cloth Store</title>
<style>''' + STORE_STYLE + '''
.settings-wrap { max-width: 700px; margin: 60px auto; padding: 0 24px; }
.settings-wrap h1 { font-family: "Playfair Display", serif; font-size: 32px; margin-bottom: 32px; }
.settings-wrap h1 span { color: var(--gold); }
.settings-card { background: white; border: 1px solid #eee; border-radius: 12px; margin-bottom: 24px; overflow: hidden; }
.settings-card-header { padding: 18px 24px; border-bottom: 1px solid #eee; font-weight: 700; font-size: 15px; background: #fafafa; display: flex; align-items: center; gap: 10px; }
.settings-card-body { padding: 24px; }
.setting-row { display: flex; justify-content: space-between; align-items: center; padding: 14px 0; border-bottom: 1px solid #f5f5f5; }
.setting-row:last-child { border-bottom: none; }
.setting-label { font-size: 14px; font-weight: 600; }
.setting-desc { font-size: 12px; color: var(--gray); margin-top: 2px; }

/* Toggle Switch */
.toggle { position: relative; display: inline-block; width: 48px; height: 26px; }
.toggle input { opacity: 0; width: 0; height: 0; }
.slider { position: absolute; cursor: pointer; inset: 0; background: #ddd; border-radius: 26px; transition: 0.3s; }
.slider:before { position: absolute; content: ""; height: 20px; width: 20px; left: 3px; bottom: 3px; background: white; border-radius: 50%; transition: 0.3s; }
input:checked + .slider { background: var(--gold); }
input:checked + .slider:before { transform: translateX(22px); }

/* Theme Grid */
.theme-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
.theme-btn {
    border-radius: 8px; height: 60px; cursor: pointer;
    border: 3px solid transparent; transition: all 0.2s;
    position: relative; overflow: hidden;
}
.theme-btn.active { border-color: var(--gold); }
.theme-btn span { position: absolute; bottom: 6px; left: 0; right: 0; text-align: center; font-size: 11px; font-weight: 700; }

/* Font Size */
.font-btns { display: flex; gap: 8px; }
.font-btn { padding: 8px 20px; border-radius: 6px; border: 1.5px solid #ddd; background: white; cursor: pointer; font-family: "DM Sans", sans-serif; font-weight: 600; transition: all 0.2s; }
.font-btn.active, .font-btn:hover { background: var(--black); color: white; border-color: var(--black); }

/* Currency */
.currency-select { padding: 8px 16px; border: 1.5px solid #ddd; border-radius: 6px; font-family: "DM Sans", sans-serif; font-size: 14px; outline: none; cursor: pointer; }
.currency-select:focus { border-color: var(--gold); }

.save-btn { width: 100%; padding: 14px; background: var(--black); color: white; border: none; border-radius: 8px; font-size: 15px; font-weight: 700; cursor: pointer; font-family: "DM Sans", sans-serif; letter-spacing: 1px; text-transform: uppercase; transition: background 0.2s; margin-top: 8px; }
.save-btn:hover { background: var(--gold); color: var(--black); }
</style>
</head>
<body id="settingsBody">
<nav>
    <a href="/store" class="nav-logo">ELITE CLOTH</a>
    <div class="nav-links">
        <a href="/store">Home</a>
        <a href="/store/profile">Profile</a>
        <a href="/store/settings" class="active" style="color:var(--gold)">Settings</a>
        <a href="/store/logout" style="color:#e74c3c;">Logout</a>
    </div>
    <button class="cart-btn" onclick="window.location='/store'">🛒 Shop</button>
</nav>

<div class="settings-wrap">
    <h1>⚙️ <span>Settings</span></h1>

    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}{% for cat, msg in messages %}
        <div class="flash-msg {{ cat }}" style="border-radius:8px;margin-bottom:16px;">{{ msg }}</div>
      {% endfor %}{% endif %}
    {% endwith %}

    <!-- THEME -->
    <div class="settings-card">
        <div class="settings-card-header">🎨 Theme</div>
        <div class="settings-card-body">
            <div class="theme-grid">
                <div class="theme-btn active" id="theme-dark" onclick="setTheme('dark')" style="background:linear-gradient(135deg,#0a0a0a,#1a1500);">
                    <span style="color:white">Dark Gold</span>
                </div>
                <div class="theme-btn" id="theme-light" onclick="setTheme('light')" style="background:linear-gradient(135deg,#ffffff,#f5f5f0);">
                    <span style="color:#333">Light</span>
                </div>
                <div class="theme-btn" id="theme-blue" onclick="setTheme('blue')" style="background:linear-gradient(135deg,#0f172a,#1e3a5f);">
                    <span style="color:white">Ocean</span>
                </div>
                <div class="theme-btn" id="theme-green" onclick="setTheme('green')" style="background:linear-gradient(135deg,#052e16,#14532d);">
                    <span style="color:white">Forest</span>
                </div>
                <div class="theme-btn" id="theme-purple" onclick="setTheme('purple')" style="background:linear-gradient(135deg,#1e0533,#4c1d95);">
                    <span style="color:white">Royal</span>
                </div>
                <div class="theme-btn" id="theme-red" onclick="setTheme('red')" style="background:linear-gradient(135deg,#1a0000,#7f1d1d);">
                    <span style="color:white">Crimson</span>
                </div>
                <div class="theme-btn" id="theme-pink" onclick="setTheme('pink')" style="background:linear-gradient(135deg,#fff0f6,#fce7f3);">
                    <span style="color:#9d174d">Rose</span>
                </div>
                <div class="theme-btn" id="theme-mono" onclick="setTheme('mono')" style="background:linear-gradient(135deg,#18181b,#3f3f46);">
                    <span style="color:white">Mono</span>
                </div>
            </div>
        </div>
    </div>

    <!-- DISPLAY -->
    <div class="settings-card">
        <div class="settings-card-header">🖥️ Display</div>
        <div class="settings-card-body">
            <div class="setting-row">
                <div>
                    <div class="setting-label">Font Size</div>
                    <div class="setting-desc">Adjust the text size across the store</div>
                </div>
                <div class="font-btns">
                    <button class="font-btn" id="font-small" onclick="setFont('small')">S</button>
                    <button class="font-btn active" id="font-medium" onclick="setFont('medium')">M</button>
                    <button class="font-btn" id="font-large" onclick="setFont('large')">L</button>
                </div>
            </div>
            <div class="setting-row">
                <div>
                    <div class="setting-label">Currency</div>
                    <div class="setting-desc">Display prices in your preferred currency</div>
                </div>
                <select class="currency-select" id="currencySelect" onchange="setCurrency(this.value)">
                    <option value="USD">🇺🇸 USD ($)</option>
                    <option value="NGN">🇳🇬 NGN (₦)</option>
                    <option value="GBP">🇬🇧 GBP (£)</option>
                    <option value="EUR">🇪🇺 EUR (€)</option>
                    <option value="GHS">🇬🇭 GHS (₵)</option>
                </select>
            </div>
        </div>
    </div>

    <!-- NOTIFICATIONS -->
    <div class="settings-card">
        <div class="settings-card-header">🔔 Notifications</div>
        <div class="settings-card-body">
            <div class="setting-row">
                <div>
                    <div class="setting-label">Order Updates</div>
                    <div class="setting-desc">Get notified when your order status changes</div>
                </div>
                <label class="toggle"><input type="checkbox" id="notif-orders" checked><span class="slider"></span></label>
            </div>
            <div class="setting-row">
                <div>
                    <div class="setting-label">New Arrivals</div>
                    <div class="setting-desc">Be the first to know about new products</div>
                </div>
                <label class="toggle"><input type="checkbox" id="notif-arrivals"><span class="slider"></span></label>
            </div>
            <div class="setting-row">
                <div>
                    <div class="setting-label">Promotions & Sales</div>
                    <div class="setting-desc">Receive alerts about discounts and deals</div>
                </div>
                <label class="toggle"><input type="checkbox" id="notif-promos" checked><span class="slider"></span></label>
            </div>
        </div>
    </div>

    <!-- PRIVACY -->
    <div class="settings-card">
        <div class="settings-card-header">🔒 Privacy</div>
        <div class="settings-card-body">
            <div class="setting-row">
                <div>
                    <div class="setting-label">Show Profile to Others</div>
                    <div class="setting-desc">Allow other users to see your profile</div>
                </div>
                <label class="toggle"><input type="checkbox" id="privacy-profile"><span class="slider"></span></label>
            </div>
            <div class="setting-row">
                <div>
                    <div class="setting-label">Save Cart on Logout</div>
                    <div class="setting-desc">Remember your cart when you come back</div>
                </div>
                <label class="toggle"><input type="checkbox" id="privacy-cart" checked><span class="slider"></span></label>
            </div>
        </div>
    </div>

    <button class="save-btn" onclick="saveSettings()">Save Settings</button>
</div>

<script>
const THEMES = {
    dark:   { '--black':'#0a0a0a', '--white':'#fafafa', '--gold':'#c9a84c', '--gold-light':'#e8c97a', '--gray':'#888', '--light':'#f5f5f0', navBg:'#0a0a0a' },
    light:  { '--black':'#1a1a1a', '--white':'#ffffff', '--gold':'#b8860b', '--gold-light':'#daa520', '--gray':'#666', '--light':'#f0f0f0', navBg:'#1a1a1a' },
    blue:   { '--black':'#0f172a', '--white':'#f0f7ff', '--gold':'#38bdf8', '--gold-light':'#7dd3fc', '--gray':'#94a3b8', '--light':'#e0f2fe', navBg:'#0f172a' },
    green:  { '--black':'#052e16', '--white':'#f0fdf4', '--gold':'#22c55e', '--gold-light':'#86efac', '--gray':'#6b7280', '--light':'#dcfce7', navBg:'#052e16' },
    purple: { '--black':'#1e0533', '--white':'#faf5ff', '--gold':'#a855f7', '--gold-light':'#d8b4fe', '--gray':'#9ca3af', '--light':'#f3e8ff', navBg:'#1e0533' },
    red:    { '--black':'#1a0000', '--white':'#fff5f5', '--gold':'#ef4444', '--gold-light':'#fca5a5', '--gray':'#9ca3af', '--light':'#fee2e2', navBg:'#1a0000' },
    pink:   { '--black':'#500724', '--white':'#fff0f6', '--gold':'#ec4899', '--gold-light':'#f9a8d4', '--gray':'#9ca3af', '--light':'#fce7f3', navBg:'#500724' },
    mono:   { '--black':'#18181b', '--white':'#fafafa', '--gold':'#a1a1aa', '--gold-light':'#d4d4d8', '--gray':'#71717a', '--light':'#f4f4f5', navBg:'#18181b' },
};

function applyTheme(name) {
    const t = THEMES[name] || THEMES.dark;
    const root = document.documentElement;
    Object.entries(t).forEach(([k, v]) => { if(k !== 'navBg') root.style.setProperty(k, v); });
    document.querySelectorAll('.theme-btn').forEach(b => b.classList.remove('active'));
    const btn = document.getElementById('theme-' + name);
    if (btn) btn.classList.add('active');
}

function setTheme(name) {
    applyTheme(name);
    localStorage.setItem('elite_theme', name);
}

function setFont(size) {
    const sizes = { small: '13px', medium: '16px', large: '19px' };
    document.body.style.fontSize = sizes[size];
    document.querySelectorAll('.font-btn').forEach(b => b.classList.remove('active'));
    document.getElementById('font-' + size).classList.add('active');
    localStorage.setItem('elite_font', size);
}

function setCurrency(val) {
    localStorage.setItem('elite_currency', val);
}

function saveSettings() {
    const settings = {
        theme: localStorage.getItem('elite_theme') || 'dark',
        font: localStorage.getItem('elite_font') || 'medium',
        currency: document.getElementById('currencySelect').value,
        notifOrders: document.getElementById('notif-orders').checked,
        notifArrivals: document.getElementById('notif-arrivals').checked,
        notifPromos: document.getElementById('notif-promos').checked,
        privacyProfile: document.getElementById('privacy-profile').checked,
        privacyCart: document.getElementById('privacy-cart').checked,
    };
    localStorage.setItem('elite_settings', JSON.stringify(settings));

    const toast = document.createElement('div');
    toast.style.cssText = 'position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#0a0a0a;color:white;padding:12px 28px;border-radius:40px;font-size:14px;font-weight:600;z-index:999;';
    toast.textContent = '✅ Settings saved!';
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 3000);
}

// Load saved settings on page load
window.addEventListener('DOMContentLoaded', () => {
    const saved = JSON.parse(localStorage.getItem('elite_settings') || '{}');
    if (saved.theme) { applyTheme(saved.theme); }
    if (saved.font) { setFont(saved.font); }
    if (saved.currency) { document.getElementById('currencySelect').value = saved.currency; }
    if (saved.notifOrders !== undefined) document.getElementById('notif-orders').checked = saved.notifOrders;
    if (saved.notifArrivals !== undefined) document.getElementById('notif-arrivals').checked = saved.notifArrivals;
    if (saved.notifPromos !== undefined) document.getElementById('notif-promos').checked = saved.notifPromos;
    if (saved.privacyProfile !== undefined) document.getElementById('privacy-profile').checked = saved.privacyProfile;
    if (saved.privacyCart !== undefined) document.getElementById('privacy-cart').checked = saved.privacyCart;
});
</script>
</body></html>'''

@app.route('/store/settings')
def store_settings():
    if 'user' not in session:
        flash('Please login to access settings.', 'error')
        return redirect(url_for('store_login'))
    return render_template_string(SETTINGS_HTML)

# ============================================================
# AUTH ROUTES (Email Registration System)
# ============================================================

AUTH_STYLE = '''
@import url('https://fonts.googleapis.com/css2?family=Playfair+Display:wght@700&family=DM+Sans:wght@300;400;500;600&display=swap');
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family:'DM Sans',sans-serif; background:linear-gradient(135deg,#0a0a0a,#1a1500); min-height:100vh; display:flex; align-items:center; justify-content:center; padding:16px; }
.auth-card { background:white; border-radius:16px; padding:40px; width:100%; max-width:440px; box-shadow:0 30px 60px rgba(0,0,0,0.4); }
.auth-logo { font-family:'Playfair Display',serif; font-size:26px; color:#c9a84c; text-align:center; margin-bottom:8px; letter-spacing:2px; }
.auth-sub { text-align:center; color:#888; font-size:13px; margin-bottom:32px; }
.auth-card h2 { font-family:'Playfair Display',serif; font-size:22px; margin-bottom:24px; }
.form-group { margin-bottom:18px; }
.form-group label { display:block; font-size:13px; font-weight:600; margin-bottom:6px; color:#444; }
.form-group input { width:100%; padding:12px 14px; border:1.5px solid #e0e0e0; border-radius:8px; font-size:14px; font-family:'DM Sans',sans-serif; outline:none; transition:border-color 0.2s; }
.form-group input:focus { border-color:#c9a84c; }
.pw-wrap { position:relative; }
.pw-wrap input { padding-right:44px; }
.pw-toggle { position:absolute; right:12px; top:50%; transform:translateY(-50%); background:none; border:none; cursor:pointer; font-size:18px; }
.btn-primary { width:100%; padding:14px; background:#0a0a0a; color:white; border:none; border-radius:8px; font-size:15px; font-weight:700; cursor:pointer; font-family:'DM Sans',sans-serif; letter-spacing:0.5px; transition:background 0.2s; margin-top:4px; }
.btn-primary:hover { background:#c9a84c; }
.auth-link { text-align:center; margin-top:20px; font-size:13px; color:#888; }
.auth-link a { color:#c9a84c; font-weight:600; }
.flash { padding:12px 16px; border-radius:8px; margin-bottom:16px; font-size:13px; font-weight:500; }
.flash.success { background:#d4edda; color:#155724; }
.flash.error { background:#f8d7da; color:#721c24; }
.store-link { text-align:center; margin-bottom:24px; }
.store-link a { color:#c9a84c; font-size:13px; font-weight:600; }
@media(max-width:480px){
  body { padding:0; align-items:stretch; background:#0a0a0a; }
  .auth-card { border-radius:0; padding:32px 24px; min-height:100vh; box-shadow:none; display:flex; flex-direction:column; justify-content:center; }
  .auth-logo { font-size:28px; margin-bottom:10px; }
  .auth-sub { margin-bottom:28px; }
  .form-group input { padding:14px; font-size:16px; }
  .btn-primary { padding:16px; font-size:16px; }
}
'''

REGISTER_HTML = '''<!DOCTYPE html><html><head><title>Register - Elite Cloth Store</title>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + AUTH_STYLE + '''</style></head><body>
<div class="auth-card">
    <div class="auth-logo">ELITE CLOTH</div>
    <div class="auth-sub">Create your account to start shopping</div>
    <div class="store-link"><a href="/store">← Back to Store</a></div>
    {% for cat, msg in get_flashed_messages(with_categories=true) %}
    <div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}
    <h2>Create Account</h2>
    <form method="POST" enctype="multipart/form-data">
        <div class="form-group"><label>Full Name</label><input name="name" required placeholder="Your full name"></div>
        <div class="form-group"><label>Email</label><input type="email" name="email" required placeholder="your@email.com"></div>
        <div class="form-group"><label>Password</label>
            <div class="pw-wrap"><input type="password" name="password" id="pw1" required placeholder="Min 6 characters">
            <button type="button" class="pw-toggle" onclick="toggle('pw1',this)">👁️</button></div>
        </div>
        <div class="form-group"><label>Confirm Password</label>
            <div class="pw-wrap"><input type="password" name="confirm" id="pw2" required placeholder="Repeat password">
            <button type="button" class="pw-toggle" onclick="toggle('pw2',this)">👁️</button></div>
        </div>
        <div class="form-group">
            <label>Profile Photo <span style="color:#aaa;font-weight:400;">(optional)</span></label>
            <div style="display:flex;align-items:center;gap:14px;margin-top:6px;">
                <div id="photoPreview" style="width:60px;height:60px;border-radius:50%;background:#f0f0f0;display:flex;align-items:center;justify-content:center;font-size:28px;overflow:hidden;flex-shrink:0;">😊</div>
                <input type="file" name="photo" accept="image/*" id="photoInput" style="display:none" onchange="previewPhoto(this)">
                <button type="button" onclick="document.getElementById('photoInput').click()" style="padding:8px 16px;border:1.5px solid #e0e0e0;border-radius:6px;background:white;cursor:pointer;font-family:DM Sans,sans-serif;font-size:13px;font-weight:600;">📷 Choose Photo</button>
            </div>
        </div>
        <button type="submit" class="btn-primary">Create Account</button>
    </form>
    <div class="auth-link">Already have an account? <a href="/login">Sign in</a></div>
</div>
<script>
function toggle(id,btn){const i=document.getElementById(id);i.type=i.type==='password'?'text':'password';btn.textContent=i.type==='password'?'👁️':'🙈';}
function previewPhoto(input){if(input.files&&input.files[0]){const r=new FileReader();r.onload=e=>{const p=document.getElementById('photoPreview');p.innerHTML='<img src="'+e.target.result+'" style="width:100%;height:100%;object-fit:cover;">';};r.readAsDataURL(input.files[0]);}}
</script>
</body></html>'''

VERIFY_HTML = '''<!DOCTYPE html><html><head><title>Verify Email - Elite Cloth Store</title>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + AUTH_STYLE + '''</style></head><body>
<div class="auth-card">
    <div class="auth-logo">ELITE CLOTH</div>
    <div class="auth-sub">Check your email for the verification code</div>
    {% for cat, msg in get_flashed_messages(with_categories=true) %}
    <div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}
    <h2>Verify Your Email</h2>
    <p style="color:#888;font-size:13px;margin-bottom:20px;">We sent a 6-digit code to <strong>{{ email }}</strong></p>
    {% if session.get('verify_code') %}
    <div style="background:#1a1500;border-radius:8px;padding:20px;text-align:center;margin-bottom:20px;">
        <p style="color:#888;font-size:12px;margin-bottom:8px;">Your verification code is:</p>
        <h2 style="color:#c9a84c;font-size:36px;letter-spacing:12px;">{{ session.get('verify_code') }}</h2>
    </div>
    {% endif %}
    <form method="POST">
        <div class="form-group"><label>Verification Code</label><input name="code" required placeholder="Enter 6-digit code" maxlength="6" style="letter-spacing:8px;font-size:20px;text-align:center;"></div>
        <button type="submit" class="btn-primary">Verify Email</button>
    </form>
    <div class="auth-link"><a href="/register">← Back to Register</a></div>
</div>
</body></html>'''

LOGIN_AUTH_HTML = '''<!DOCTYPE html><html><head><title>Login - Elite Cloth Store</title>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + AUTH_STYLE + '''</style></head><body>
<div class="auth-card">
    <div class="auth-logo">ELITE CLOTH</div>
    <div class="auth-sub">Sign in to your account</div>
    <div class="store-link"><a href="/store">← Back to Store</a></div>
    {% for cat, msg in get_flashed_messages(with_categories=true) %}
    <div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}
    <h2>Welcome Back</h2>
    <form method="POST">
        <div class="form-group"><label>Email</label><input type="email" name="email" required placeholder="your@email.com"></div>
        <div class="form-group"><label>Password</label>
            <div class="pw-wrap"><input type="password" name="password" id="pw1" required placeholder="Your password">
            <button type="button" class="pw-toggle" onclick="toggle('pw1',this)">👁️</button></div>
        </div>
        <button type="submit" class="btn-primary">Sign In</button>
    </form>
    <div class="auth-link">No account? <a href="/register">Register here</a> | <a href="/reset-password">Forgot password?</a></div>
</div>
<script>function toggle(id,btn){const i=document.getElementById(id);i.type=i.type==='password'?'text':'password';btn.textContent=i.type==='password'?'👁️':'🙈';}</script>
</body></html>'''

RESET_HTML = '''<!DOCTYPE html><html><head><title>Reset Password - Elite Cloth Store</title>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + AUTH_STYLE + '''</style></head><body>
<div class="auth-card">
    <div class="auth-logo">ELITE CLOTH</div>
    <div class="auth-sub">Reset your password</div>
    {% for cat, msg in get_flashed_messages(with_categories=true) %}
    <div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}
    <h2>Reset Password</h2>
    <form method="POST">
        <div class="form-group"><label>Email Address</label><input type="email" name="email" required placeholder="your@email.com"></div>
        <button type="submit" class="btn-primary">Send Reset Code</button>
    </form>
    <div class="auth-link"><a href="/login">← Back to Login</a></div>
</div>
</body></html>'''

RESET_CONFIRM_HTML = '''<!DOCTYPE html><html><head><title>New Password - Elite Cloth Store</title>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + AUTH_STYLE + '''</style></head><body>
<div class="auth-card">
    <div class="auth-logo">ELITE CLOTH</div>
    <div class="auth-sub">Enter your reset code and new password</div>
    {% for cat, msg in get_flashed_messages(with_categories=true) %}
    <div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}
    <h2>New Password</h2>
    <form method="POST">
        <div class="form-group"><label>Reset Code</label><input name="code" required placeholder="6-digit code" maxlength="6" style="letter-spacing:8px;font-size:20px;text-align:center;"></div>
        <div class="form-group"><label>New Password</label>
            <div class="pw-wrap"><input type="password" name="password" id="pw1" required placeholder="New password">
            <button type="button" class="pw-toggle" onclick="toggle('pw1',this)">👁️</button></div>
        </div>
        <button type="submit" class="btn-primary">Reset Password</button>
    </form>
</div>
<script>function toggle(id,btn){const i=document.getElementById(id);i.type=i.type==='password'?'text':'password';btn.textContent=i.type==='password'?'👁️':'🙈';}</script>
</body></html>'''

CHANGE_PW_HTML = '''<!DOCTYPE html><html><head><title>Change Password - Elite Cloth Store</title>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + AUTH_STYLE + '''</style></head><body>
<div class="auth-card">
    <div class="auth-logo">ELITE CLOTH</div>
    <div class="auth-sub">Update your password</div>
    {% for cat, msg in get_flashed_messages(with_categories=true) %}
    <div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}
    <h2>Change Password</h2>
    <form method="POST">
        <div class="form-group"><label>Current Password</label>
            <div class="pw-wrap"><input type="password" name="old_password" id="pw0" required>
            <button type="button" class="pw-toggle" onclick="toggle('pw0',this)">👁️</button></div>
        </div>
        <div class="form-group"><label>New Password</label>
            <div class="pw-wrap"><input type="password" name="new_password" id="pw1" required>
            <button type="button" class="pw-toggle" onclick="toggle('pw1',this)">👁️</button></div>
        </div>
        <div class="form-group"><label>Confirm New Password</label>
            <div class="pw-wrap"><input type="password" name="confirm" id="pw2" required>
            <button type="button" class="pw-toggle" onclick="toggle('pw2',this)">👁️</button></div>
        </div>
        <button type="submit" class="btn-primary">Update Password</button>
    </form>
    <div class="auth-link"><a href="/store/profile">← Back to Profile</a></div>
</div>
<script>function toggle(id,btn){const i=document.getElementById(id);i.type=i.type==='password'?'text':'password';btn.textContent=i.type==='password'?'👁️':'🙈';}</script>
</body></html>'''

ADMIN_AUTH_HTML = '''<!DOCTYPE html><html><head><title>Admin - Elite Cloth Store</title>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>''' + AUTH_STYLE + '''</style></head><body>
<div class="auth-card">
    <div class="auth-logo">ELITE CLOTH</div>
    <div class="auth-sub">Admin access only</div>
    {% for cat, msg in get_flashed_messages(with_categories=true) %}
    <div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}
    <h2>Admin Login</h2>
    <form method="POST">
        <div class="form-group"><label>Admin Password</label>
            <div class="pw-wrap"><input type="password" name="password" id="pw1" required>
            <button type="button" class="pw-toggle" onclick="toggle('pw1',this)">👁️</button></div>
        </div>
        <button type="submit" class="btn-primary">Access Dashboard</button>
    </form>
    <div class="auth-link"><a href="/store">← Back to Store</a></div>
</div>
<script>function toggle(id,btn){const i=document.getElementById(id);i.type=i.type==='password'?'text':'password';btn.textContent=i.type==='password'?'👁️':'🙈';}</script>
</body></html>'''

@app.route('/')
def index():
    return redirect(url_for('store_home'))

@app.route('/register', methods=['GET','POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name','').strip()
        email = request.form.get('email','').strip().lower()
        password = request.form.get('password','')
        confirm = request.form.get('confirm','')
        if not name or not email or not password:
            flash('All fields are required.', 'error')
        elif password != confirm:
            flash('Passwords do not match.', 'error')
        elif len(password) < 6:
            flash('Password must be at least 6 characters.', 'error')
        else:
            conn = sqlite3.connect(USERS_DB)
            c = conn.cursor()
            c.execute('SELECT id FROM users WHERE email=?', (email,))
            if c.fetchone():
                flash('Email already registered.', 'error')
                conn.close()
            else:
                code = str(random.randint(100000, 999999))
                hashed = hashlib.sha256(password.encode()).hexdigest()
                now = datetime.now().strftime('%Y-%m-%d %H:%M')
                photo = None
                if 'photo' in request.files and request.files['photo'].filename:
                    photo = base64.b64encode(request.files['photo'].read()).decode('utf-8')
                c.execute('INSERT INTO users (name,email,password,verification_code,registered_at,profile_picture) VALUES (?,?,?,?,?,?)',
                          (name, email, hashed, code, now, photo))
                conn.commit()
                conn.close()
                body = f'''<div style="font-family:sans-serif;max-width:500px;margin:auto;padding:32px;background:#0a0a0a;border-radius:12px;text-align:center;">
                    <h1 style="color:#c9a84c;font-size:28px;">ELITE CLOTH STORE</h1>
                    <p style="color:#ccc;margin:16px 0;">Welcome, {name}! Verify your email to start shopping.</p>
                    <div style="background:#1a1500;border-radius:8px;padding:24px;margin:24px 0;">
                        <p style="color:#888;font-size:13px;">Your verification code</p>
                        <h2 style="color:#c9a84c;font-size:40px;letter-spacing:12px;margin:8px 0;">{code}</h2>
                    </div>
                    <p style="color:#666;font-size:12px;">This code expires in 10 minutes.</p>
                </div>'''
                # send_email(email, 'Verify your Elite Cloth Store account', body)
                print("\n=========================================")
                print(f"  VERIFICATION CODE for {email}")
                print(f"  Code: {code}")
                print("=========================================\n")
                session['verify_email'] = email
                session['verify_code'] = code
                flash(f'Your verification code is: {code}', 'success')
                return redirect(url_for('verify'))
    return render_template_string(REGISTER_HTML)

@app.route('/verify', methods=['GET','POST'])
def verify():
    email = session.get('verify_email')
    if not email:
        return redirect(url_for('register'))
    if request.method == 'POST':
        code = request.form.get('code','').strip()
        conn = sqlite3.connect(USERS_DB)
        c = conn.cursor()
        c.execute('SELECT verification_code FROM users WHERE email=?', (email,))
        row = c.fetchone()
        if row and row[0] == code:
            c.execute('UPDATE users SET verified=1, verification_code=NULL WHERE email=?', (email,))
            conn.commit()
            conn.close()
            session.pop('verify_email', None)
            flash('Email verified! You can now log in.', 'success')
            return redirect(url_for('login'))
        else:
            conn.close()
            flash('Invalid code. Please try again.', 'error')
    return render_template_string(VERIFY_HTML, email=email)

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email','').strip().lower()
        password = request.form.get('password','')
        hashed = hashlib.sha256(password.encode()).hexdigest()
        conn = sqlite3.connect(USERS_DB)
        c = conn.cursor()
        c.execute('SELECT name, password, verified FROM users WHERE email=?', (email,))
        row = c.fetchone()
        conn.close()
        if not row:
            flash('Email not found.', 'error')
        elif not row[2]:
            flash('Please verify your email first.', 'error')
            session['verify_email'] = email
            return redirect(url_for('verify'))
        elif row[1] != hashed:
            flash('Incorrect password.', 'error')
        else:
            session['user'] = email
            session['user_name'] = row[0]
            session['just_logged_in'] = True
            if email == GMAIL_ADDRESS:
                session['store_admin'] = True
            flash(f'Welcome back, {row[0]}!', 'success')
            return redirect(url_for('store_home'))
    return render_template_string(LOGIN_AUTH_HTML)

@app.route('/logout')
def logout():
    session.clear()
    session['just_logged_out'] = True
    return redirect(url_for('store_home'))

@app.route('/reset-password', methods=['GET','POST'])
def reset_password():
    if request.method == 'POST':
        email = request.form.get('email','').strip().lower()
        conn = sqlite3.connect(USERS_DB)
        c = conn.cursor()
        c.execute('SELECT id FROM users WHERE email=?', (email,))
        if c.fetchone():
            code = str(random.randint(100000, 999999))
            c.execute('UPDATE users SET verification_code=? WHERE email=?', (code, email))
            conn.commit()
            body = f'<div style="font-family:sans-serif;text-align:center;padding:32px;background:#0a0a0a;border-radius:12px;"><h2 style="color:#c9a84c;">Password Reset</h2><p style="color:#ccc;">Your reset code:</p><h1 style="color:#c9a84c;letter-spacing:12px;">{code}</h1></div>'
            # Always print to terminal so code is visible even if email fails
            print(f'\n{"="*50}')
            print(f'  PASSWORD RESET CODE for {email}')
            print(f'  Code: {code}')
            print(f'{"="*50}\n', flush=True)
            send_email(email, 'Reset your Elite Cloth Store password', body)
            session['reset_email'] = email
            flash(f'Reset code: {code} (also check your email)', 'success')
            conn.close()
            return redirect(url_for('reset_confirm'))
        else:
            conn.close()
            flash('Email not found.', 'error')
    return render_template_string(RESET_HTML)

@app.route('/reset-confirm', methods=['GET','POST'])
def reset_confirm():
    email = session.get('reset_email')
    if not email:
        return redirect(url_for('reset_password'))
    if request.method == 'POST':
        code = request.form.get('code','').strip()
        password = request.form.get('password','')
        conn = sqlite3.connect(USERS_DB)
        c = conn.cursor()
        c.execute('SELECT verification_code FROM users WHERE email=?', (email,))
        row = c.fetchone()
        if row and row[0] == code:
            hashed = hashlib.sha256(password.encode()).hexdigest()
            c.execute('UPDATE users SET password=?, verification_code=NULL WHERE email=?', (hashed, email))
            conn.commit()
            conn.close()
            session.pop('reset_email', None)
            flash('Password reset successfully! Please log in.', 'success')
            return redirect(url_for('login'))
        else:
            conn.close()
            flash('Invalid code.', 'error')
    return render_template_string(RESET_CONFIRM_HTML)

@app.route('/change-password', methods=['GET','POST'])
def change_password():
    if 'user' not in session:
        return redirect(url_for('login'))
    if request.method == 'POST':
        old_pw = request.form.get('old_password','')
        new_pw = request.form.get('new_password','')
        confirm = request.form.get('confirm','')
        conn = sqlite3.connect(USERS_DB)
        c = conn.cursor()
        c.execute('SELECT password FROM users WHERE email=?', (session['user'],))
        row = c.fetchone()
        if not row or row[0] != hashlib.sha256(old_pw.encode()).hexdigest():
            flash('Current password is incorrect.', 'error')
            conn.close()
        elif new_pw != confirm:
            flash('New passwords do not match.', 'error')
            conn.close()
        elif len(new_pw) < 6:
            flash('Password must be at least 6 characters.', 'error')
            conn.close()
        else:
            hashed = hashlib.sha256(new_pw.encode()).hexdigest()
            c.execute('UPDATE users SET password=? WHERE email=?', (hashed, session['user']))
            conn.commit()
            conn.close()
            flash('Password changed successfully!', 'success')
            return redirect(url_for('store_profile'))
    return render_template_string(CHANGE_PW_HTML)

@app.route('/admin', methods=['GET','POST'])
def admin_login():
    if session.get('email_admin'):
        return redirect(url_for('admin_dashboard'))
    if request.method == 'POST':
        if request.form.get('password') == ADMIN_PASSWORD:
            session['email_admin'] = True
            return redirect(url_for('admin_dashboard'))
        flash('Incorrect password.', 'error')
    return render_template_string(ADMIN_AUTH_HTML)

@app.route('/admin/dashboard')
def admin_dashboard():
    if not session.get('email_admin'):
        return redirect(url_for('admin_login'))
    conn = sqlite3.connect(USERS_DB)
    c = conn.cursor()
    c.execute('SELECT name, email, verified, registered_at FROM users ORDER BY id DESC')
    users = [{'name':r[0],'email':r[1],'verified':r[2],'registered_at':r[3]} for r in c.fetchall()]
    conn.close()
    total = len(users)
    verified = sum(1 for u in users if u['verified'])
    DASH_HTML = f'''<!DOCTYPE html><html><head><title>Email Admin Dashboard</title>
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Playfair+Display:wght@700&family=DM+Sans:wght@400;600&display=swap');
    *{{margin:0;padding:0;box-sizing:border-box;}} body{{font-family:'DM Sans',sans-serif;background:#f5f5f0;}}
    nav{{background:#0a0a0a;padding:0 40px;height:64px;display:flex;align-items:center;justify-content:space-between;}}
    .logo{{font-family:'Playfair Display',serif;color:#c9a84c;font-size:20px;letter-spacing:2px;}}
    .nav-links a{{color:#ccc;text-decoration:none;font-size:13px;margin-left:24px;}}
    .wrap{{max-width:1100px;margin:40px auto;padding:0 24px;}}
    h1{{font-family:'Playfair Display',serif;font-size:28px;margin-bottom:28px;}}
    .stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin-bottom:36px;}}
    .stat{{background:#0a0a0a;color:white;padding:24px;border-radius:8px;}}
    .stat .num{{font-size:36px;font-weight:700;color:#c9a84c;}}
    .stat .lbl{{font-size:13px;color:#888;margin-top:4px;}}
    table{{width:100%;border-collapse:collapse;background:white;border-radius:8px;overflow:hidden;}}
    th{{background:#0a0a0a;color:#c9a84c;padding:12px 16px;text-align:left;font-size:12px;text-transform:uppercase;}}
    td{{padding:12px 16px;border-bottom:1px solid #eee;font-size:14px;}}
    .badge{{padding:3px 10px;border-radius:20px;font-size:12px;font-weight:600;}}
    .verified{{background:#dcfce7;color:#166534;}} .unverified{{background:#fee2e2;color:#dc2626;}}
    .btn-sm{{padding:5px 12px;border-radius:4px;border:none;cursor:pointer;font-size:12px;font-weight:600;font-family:'DM Sans',sans-serif;}}
    </style></head><body>
    <nav><span class="logo">ELITE CLOTH — Email Admin</span>
    <div class="nav-links"><a href="/store">Store</a><a href="/admin/logout" style="color:#e74c3c;">Logout</a></div></nav>
    <div class="wrap">
    <h1>Email Admin Dashboard</h1>
    <div class="stats">
        <div class="stat"><div class="num">{total}</div><div class="lbl">Total Users</div></div>
        <div class="stat"><div class="num">{verified}</div><div class="lbl">Verified</div></div>
        <div class="stat"><div class="num">{total - verified}</div><div class="lbl">Unverified</div></div>
    </div>
    <table><thead><tr><th>Name</th><th>Email</th><th>Status</th><th>Registered</th><th>Actions</th></tr></thead><tbody>
    {''.join(f"""<tr><td><strong>{u['name']}</strong></td><td>{u['email']}</td>
    <td><span class="badge {'verified' if u['verified'] else 'unverified'}">{'✓ Verified' if u['verified'] else '✗ Unverified'}</span></td>
    <td style="color:#888;font-size:12px;">{u['registered_at'] or 'N/A'}</td>
    <td><a href="/admin/delete/{u['email']}" class="btn-sm" style="background:#fee2e2;color:#dc2626;" onclick="return confirm('Delete {u['name']}?')">Delete</a></td></tr>""" for u in users)}
    </tbody></table></div></body></html>'''
    return DASH_HTML

@app.route('/admin/delete/<email>')
def admin_delete_user(email):
    if not session.get('email_admin'):
        return redirect(url_for('admin_login'))
    conn = sqlite3.connect(USERS_DB)
    c = conn.cursor()
    c.execute('DELETE FROM users WHERE email=?', (email,))
    conn.commit(); conn.close()
    conn2 = sqlite3.connect(STORE_DB)
    c2 = conn2.cursor()
    c2.execute('DELETE FROM orders WHERE user_email=?', (email,))
    try: c2.execute('DELETE FROM wishlist WHERE user_email=?', (email,))
    except: pass
    try: c2.execute('DELETE FROM reviews WHERE user_email=?', (email,))
    except: pass
    conn2.commit(); conn2.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/logout')
def admin_logout():
    session.pop('email_admin', None)
    return redirect(url_for('store_home'))

if __name__ == '__main__':
    print("\n" + "="*60)
    print("  🛍️  Elite Cloth Store — All In One")
    print("="*60)
    print("\n  👉 Store:    http://localhost:5000/store")
    print("  👉 Register: http://localhost:5000/register")
    print("  👉 Login:    http://localhost:5000/login")
    print("  👉 Admin:    http://localhost:5000/admin")
    print("\n  Press CTRL+C to stop")
    print("="*60 + "\n")
    app.run(debug=True, host='0.0.0.0', port=5000)
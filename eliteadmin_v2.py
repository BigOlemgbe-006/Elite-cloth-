"""
Elite Cloth Store — Standalone Admin Panel
Connects to the same PostgreSQL database as the main store.
"""

from flask import Flask, render_template_string, request, redirect, url_for, session, jsonify, flash, make_response
import csv, io
import os
import json
import hashlib
from datetime import datetime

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
        # Fix double-quoted string values in WHERE clauses (SQLite allows, PG does not)
        import re as _re
        sql = _re.sub(r'=("[^"]*")', lambda m: "='" + m.group(1)[1:-1] + "'", sql)
        sql = _re.sub(r' IN \("([^"]*)"\)', lambda m: " IN ('" + m.group(1) + "')", sql)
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
            if 'ALTER TABLE' in sql and 'ADD COLUMN' in sql:
                try:
                    if params: self._cur.execute(sql, params)
                    else: self._cur.execute(sql)
                    self._conn.commit()
                except Exception:
                    self._conn.rollback()
                return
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
            return tuple(r) if isinstance(r, (list, tuple)) else tuple(r.values()) if hasattr(r, 'values') else tuple(r)
        def fetchall(self):
            rows = self._cur.fetchall()
            result = []
            for r in rows:
                if isinstance(r, (list, tuple)): result.append(tuple(r))
                elif hasattr(r, 'values'): result.append(tuple(r.values()))
                else: result.append(tuple(r))
            return result
        def __iter__(self):
            return iter(self.fetchall())

    class sqlite3:
        @staticmethod
        def connect(db):
            return _PGConn()

    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    USERS_DB = 'users'
    STORE_DB = 'store'

else:
    import sqlite3
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    USERS_DB = os.path.join(BASE_DIR, 'users.db')
    STORE_DB = os.path.join(BASE_DIR, 'store.db')

app = Flask(__name__)
app.secret_key = 'elite-admin-secret-9912'

ADMIN_PASS = 'Admin@1234'   # same as main app

RATES   = {'USD':1,'NGN':1600,'GBP':0.79,'EUR':0.92,'GHS':15.5}
SYMBOLS = {'USD':'$','NGN':'₦','GBP':'£','EUR':'€','GHS':'₵'}

# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────
def get_currency():
    return session.get('currency', 'USD')

def fmt(usd):
    cur = get_currency()
    rate = RATES.get(cur, 1)
    sym  = SYMBOLS.get(cur, '$')
    val  = usd * rate
    if rate >= 100:
        return sym + f'{val:,.0f}'
    return sym + f'{val:,.2f}'

def patch_payment_labels():
    METHOD_NAMES = {
        'bank':'Bank Transfer','bank transfer':'Bank Transfer',
        'paypal':'PayPal','ussd':'USSD','crypto':'Crypto',
        'cash':'Cash on Delivery','cash on delivery':'Cash on Delivery','card':'Card',
    }
    try:
        conn = sqlite3.connect(STORE_DB)
        c = conn.cursor()
        try: c.execute('ALTER TABLE orders ADD COLUMN payment_method TEXT DEFAULT ""')
        except: pass
        conn.commit()
        for raw, display in METHOD_NAMES.items():
            c.execute("UPDATE orders SET payment_method=? WHERE LOWER(TRIM(COALESCE(payment_method,'')))=?", (display, raw))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f'patch_payment_labels error: {e}')

patch_payment_labels()

# ── Ensure size stock + records tables exist ──
def init_extra_tables():
    try:
        conn = sqlite3.connect(STORE_DB)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS product_size_stock (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            size TEXT NOT NULL,
            stock INTEGER DEFAULT 0,
            UNIQUE(product_id, size)
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS admin_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            detail TEXT,
            admin_user TEXT DEFAULT 'admin',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS admin_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT DEFAULT 'info',
            title TEXT,
            message TEXT,
            is_read INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )''')
        conn.commit()
        conn.close()
    except Exception as e:
        print(f'init_extra_tables error: {e}')

init_extra_tables()

def admin_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated

# ─────────────────────────────────────────
# BASE STYLE
# ─────────────────────────────────────────
BASE_STYLE = """
@import url('https://fonts.googleapis.com/css2?family=Syne:wght@400;600;700;800&family=DM+Mono:wght@400;500&family=Inter:wght@300;400;500;600&display=swap');
*{margin:0;padding:0;box-sizing:border-box;}
:root{
  --bg:#0c0c0f;--surface:#16161a;--border:#2a2a35;--gold:#e8b84b;
  --gold2:#f5d580;--white:#f0f0f5;--gray:#8888a0;--red:#ff4757;
  --green:#2ed573;--blue:#3d8ef8;--purple:#a855f7;
}
[data-theme="dark"]{--bg:#0c0c0f;--surface:#16161a;--border:#2a2a35;--gold:#e8b84b;--gold2:#f5d580;--white:#f0f0f5;--gray:#8888a0;}
[data-theme="midnight"]{--bg:#060714;--surface:#0e0f24;--border:#1e2040;--gold:#818cf8;--gold2:#a5b4fc;--white:#e2e8ff;--gray:#6b7280;}
[data-theme="forest"]{--bg:#061208;--surface:#0d1f10;--border:#1a3a1d;--gold:#4ade80;--gold2:#86efac;--white:#f0fff4;--gray:#6b9970;}
[data-theme="crimson"]{--bg:#120608;--surface:#1f0d10;--border:#3a1a1d;--gold:#f43f5e;--gold2:#fb7185;--white:#fff0f3;--gray:#997080;}
[data-theme="ocean"]{--bg:#040e1a;--surface:#071828;--border:#0d2d45;--gold:#38bdf8;--gold2:#7dd3fc;--white:#f0f9ff;--gray:#607d8b;}
[data-theme="gold"]{--bg:#110e00;--surface:#1c1800;--border:#332e00;--gold:#f59e0b;--gold2:#fcd34d;--white:#fffbeb;--gray:#927c3a;}
[data-theme="purple"]{--bg:#0d0714;--surface:#150e20;--border:#2a1a40;--gold:#c084fc;--gold2:#e9d5ff;--white:#faf5ff;--gray:#9d7ec0;}
[data-theme="light"]{--bg:#f5f5f7;--surface:#ffffff;--border:#e0e0e8;--gold:#c9a84c;--gold2:#e8c97a;--white:#0a0a0a;--gray:#555570;--red:#dc2626;--green:#16a34a;--blue:#2563eb;}
body{font-family:'Inter',sans-serif;background:var(--bg);color:var(--white);min-height:100vh;}
a{text-decoration:none;color:inherit;}
input,select,textarea{font-family:'Inter',sans-serif;}
button{font-family:'Inter',sans-serif;cursor:pointer;}
.layout{display:flex;min-height:100vh;}
.sidebar{width:240px;min-height:100vh;background:var(--surface);border-right:1px solid var(--border);display:flex;flex-direction:column;position:fixed;top:0;left:0;bottom:0;z-index:100;transition:width 0.25s ease;overflow:hidden;}
.sidebar-logo{padding:28px 24px 20px;font-family:'Syne',sans-serif;font-size:15px;font-weight:800;letter-spacing:2px;color:var(--gold);border-bottom:1px solid var(--border);}
.sidebar-logo span{display:block;font-size:10px;color:var(--gray);font-weight:400;letter-spacing:1px;margin-top:3px;}
.nav-section{padding:16px 12px 8px;font-size:10px;font-weight:600;color:var(--gray);letter-spacing:1.5px;text-transform:uppercase;}
.nav-item{display:flex;align-items:center;gap:10px;padding:10px 16px;border-radius:8px;margin:2px 8px;font-size:13px;font-weight:500;color:var(--gray);transition:all 0.15s;cursor:pointer;}
.nav-item:hover{background:rgba(232,184,75,0.08);color:var(--white);}
.nav-item.active{background:rgba(232,184,75,0.12);color:var(--gold);}
.nav-item .icon{font-size:16px;width:20px;text-align:center;}
.sidebar-bottom{margin-top:auto;padding:16px;border-top:1px solid var(--border);}
.cur-select{width:100%;padding:8px 10px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--white);font-size:12px;margin-bottom:10px;}
.admin-bell-btn{position:fixed;top:16px;right:20px;z-index:2000;background:var(--surface);border:1px solid var(--border);border-radius:50%;width:42px;height:42px;display:flex;align-items:center;justify-content:center;cursor:pointer;font-size:18px;transition:background 0.2s;}
.admin-bell-btn:hover{background:rgba(232,184,75,0.15);}
.admin-bell-badge{position:absolute;top:4px;right:4px;background:#ef4444;color:#fff;font-size:10px;font-weight:800;min-width:16px;height:16px;border-radius:8px;display:flex;align-items:center;justify-content:center;padding:0 4px;pointer-events:none;}
.admin-notif-panel{position:fixed;top:64px;right:20px;z-index:1999;width:340px;max-height:480px;overflow-y:auto;background:var(--surface);border:1px solid var(--border);border-radius:14px;box-shadow:0 8px 32px rgba(0,0,0,0.4);display:none;}
.admin-notif-panel.open{display:block;}
.admin-notif-item{padding:14px 16px;border-bottom:1px solid var(--border);cursor:default;}
.admin-notif-item:last-child{border-bottom:none;}
.admin-notif-item.unread{background:rgba(232,184,75,0.06);}
.admin-notif-title{font-size:13px;font-weight:700;color:var(--white);margin-bottom:3px;}
.admin-notif-msg{font-size:11px;color:var(--gray);line-height:1.5;}
.admin-notif-time{font-size:10px;color:var(--gray);margin-top:4px;opacity:0.7;}
.logout-btn{width:100%;padding:9px;background:rgba(255,71,87,0.1);color:var(--red);border:1px solid rgba(255,71,87,0.2);border-radius:6px;font-size:12px;font-weight:600;}
.logout-btn:hover{background:rgba(255,71,87,0.2);}
.theme-dot{width:100%;aspect-ratio:1;border-radius:6px;cursor:pointer;transition:transform 0.15s,box-shadow 0.15s;}
.theme-dot:hover{transform:scale(1.15);}
.theme-dot.active{box-shadow:0 0 0 3px var(--gold);transform:scale(1.1);}
.main{margin-left:240px;padding:32px 36px;min-height:100vh;transition:margin-left 0.25s ease;}
.sidebar.collapsed{width:60px;}
.sidebar.collapsed .nav-label,.sidebar.collapsed .nav-section,.sidebar.collapsed .sidebar-logo span,.sidebar.collapsed .sidebar-bottom{display:none;}
.sidebar.collapsed .sidebar-logo{font-size:18px;padding:20px 0;text-align:center;letter-spacing:0;}
.sidebar.collapsed .nav-item{justify-content:center;padding:13px 0;margin:2px 4px;}
.sidebar.collapsed .nav-item .icon{width:auto;font-size:22px;}
.layout.collapsed .main{margin-left:60px;}
.nav-label{transition:opacity 0.2s;}
.toggle-btn{position:fixed;top:16px;left:208px;z-index:200;width:32px;height:32px;border-radius:50%;background:var(--gold);border:none;cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:18px;font-weight:900;color:#000;line-height:1;transition:left 0.25s ease;box-shadow:0 2px 12px rgba(0,0,0,0.4);}
.toggle-btn.collapsed{left:28px;}
.page-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:32px;}
.page-title{font-family:'Syne',sans-serif;font-size:26px;font-weight:800;}
.page-title span{color:var(--gold);}
.live-badge{display:flex;align-items:center;gap:8px;background:rgba(46,213,115,0.1);border:1px solid rgba(46,213,115,0.25);padding:6px 14px;border-radius:20px;font-size:12px;color:var(--green);font-weight:600;}
.live-dot{width:7px;height:7px;border-radius:50%;background:var(--green);animation:pulse 1.5s infinite;}
@keyframes pulse{0%,100%{opacity:1;}50%{opacity:0.4;}}
@keyframes fadeIn{from{opacity:0;transform:translateY(-4px);}to{opacity:1;transform:translateY(0);}}
.stats-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin-bottom:32px;}
.stat-card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:20px 22px;position:relative;overflow:hidden;}
.stat-card::before{content:'';position:absolute;top:0;right:0;width:60px;height:60px;border-radius:0 0 0 60px;opacity:0.15;}
.stat-card.gold::before{background:var(--gold);}
.stat-card.blue::before{background:var(--blue);}
.stat-card.green::before{background:var(--green);}
.stat-card.red::before{background:var(--red);}
.stat-label{font-size:11px;font-weight:600;color:var(--gray);text-transform:uppercase;letter-spacing:1px;margin-bottom:10px;}
.stat-value{font-family:'Syne',sans-serif;font-size:28px;font-weight:800;color:var(--white);}
.stat-sub{font-size:11px;color:var(--gray);margin-top:4px;}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow:hidden;margin-bottom:24px;}
.card-header{padding:16px 22px;border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;}
.card-title{font-family:'Syne',sans-serif;font-size:15px;font-weight:700;}
.search-input{padding:8px 14px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--white);font-size:13px;width:220px;outline:none;}
.search-input:focus{border-color:var(--gold);}
table{width:100%;border-collapse:collapse;}
th{padding:11px 16px;text-align:left;font-size:10px;font-weight:700;color:var(--gray);text-transform:uppercase;letter-spacing:1px;border-bottom:1px solid var(--border);background:rgba(0,0,0,0.2);}
td{padding:13px 16px;font-size:13px;border-bottom:1px solid rgba(255,255,255,0.04);}
tr:last-child td{border-bottom:none;}
tr:hover td{background:rgba(255,255,255,0.02);}
.badge{padding:3px 10px;border-radius:20px;font-size:11px;font-weight:600;}
.badge-men{background:rgba(61,142,248,0.15);color:var(--blue);}
.badge-women{background:rgba(168,85,247,0.15);color:var(--purple);}
.badge-kids{background:rgba(232,184,75,0.15);color:var(--gold);}
.badge-confirmed{background:rgba(232,184,75,0.15);color:var(--gold);}
.badge-processing{background:rgba(61,142,248,0.15);color:var(--blue);}
.badge-shipped{background:rgba(168,85,247,0.15);color:var(--purple);}
.badge-delivered{background:rgba(46,213,115,0.15);color:var(--green);}
.badge-cancelled{background:rgba(255,71,87,0.15);color:var(--red);}
.badge-verified{background:rgba(46,213,115,0.15);color:var(--green);}
.badge-unverified{background:rgba(255,71,87,0.15);color:var(--red);}
.btn{padding:8px 16px;border-radius:6px;font-size:12px;font-weight:600;border:none;cursor:pointer;transition:all 0.15s;}
.btn-gold{background:var(--gold);color:#000;}
.btn-gold:hover{background:var(--gold2);}
.btn-danger{background:rgba(255,71,87,0.12);color:var(--red);border:1px solid rgba(255,71,87,0.2);}
.btn-danger:hover{background:rgba(255,71,87,0.25);}
.btn-ghost{background:rgba(255,255,255,0.05);color:var(--white);border:1px solid var(--border);}
.btn-ghost:hover{background:rgba(255,255,255,0.1);}
.btn-green{background:rgba(46,213,115,0.12);color:var(--green);border:1px solid rgba(46,213,115,0.2);}
.editable{display:inline-flex;align-items:center;gap:6px;}
.edit-input{padding:4px 8px;background:var(--bg);border:1.5px solid var(--gold);border-radius:5px;color:var(--white);font-size:13px;width:90px;outline:none;font-family:'DM Mono',monospace;display:none;}
.edit-btn{padding:3px 8px;font-size:10px;background:rgba(232,184,75,0.1);color:var(--gold);border:1px solid rgba(232,184,75,0.2);border-radius:4px;}
.save-btn{padding:3px 8px;font-size:10px;background:var(--gold);color:#000;border:none;border-radius:4px;display:none;font-weight:700;}
.cancel-btn{padding:3px 8px;font-size:10px;background:rgba(255,71,87,0.1);color:var(--red);border:1px solid rgba(255,71,87,0.2);border-radius:4px;display:none;}
.modal-overlay{position:fixed;inset:0;background:rgba(0,0,0,0.7);z-index:500;display:none;align-items:center;justify-content:center;overflow-y:auto;padding:24px 0;}
.modal-overlay.open{display:flex;}
.modal{background:var(--surface);border:1px solid var(--border);border-radius:16px;padding:32px;width:480px;max-width:95vw;max-height:90vh;overflow-y:auto;margin:auto;}
.modal h3{font-family:'Syne',sans-serif;font-size:18px;font-weight:700;margin-bottom:20px;}
.form-group{margin-bottom:16px;}
.form-label{font-size:12px;font-weight:600;color:var(--gray);text-transform:uppercase;letter-spacing:0.5px;margin-bottom:6px;display:block;}
.form-input{width:100%;padding:10px 14px;background:var(--bg);border:1px solid var(--border);border-radius:8px;color:var(--white);font-size:14px;outline:none;}
.form-input:focus{border-color:var(--gold);}
.form-row{display:grid;grid-template-columns:1fr 1fr;gap:12px;}
select.form-input{cursor:pointer;}
.flash{padding:12px 18px;border-radius:8px;margin-bottom:20px;font-size:13px;font-weight:500;}
.flash.success{background:rgba(46,213,115,0.1);border:1px solid rgba(46,213,115,0.2);color:var(--green);}
.flash.error{background:rgba(255,71,87,0.1);border:1px solid rgba(255,71,87,0.2);color:var(--red);}
.login-wrap{min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);}
.login-card{background:var(--surface);border:1px solid var(--border);border-radius:20px;padding:48px 44px;width:400px;text-align:center;}
.login-logo{font-family:'Syne',sans-serif;font-size:22px;font-weight:800;color:var(--gold);letter-spacing:3px;margin-bottom:6px;}
.login-sub{font-size:12px;color:var(--gray);margin-bottom:36px;}
.tabs{display:flex;border-bottom:1px solid var(--border);margin-bottom:24px;}
.tab{padding:12px 22px;font-size:13px;font-weight:600;color:var(--gray);cursor:pointer;border-bottom:2px solid transparent;margin-bottom:-1px;transition:all 0.15s;}
.tab.active{color:var(--gold);border-bottom-color:var(--gold);}
@media(max-width:900px){.stats-grid{grid-template-columns:1fr 1fr;}}
"""

# ─────────────────────────────────────────
# SIDEBAR NAV HELPER
# ─────────────────────────────────────────
def sidebar(active='dashboard'):
    cur = session.get('currency', 'USD')
    items = [
        ('dashboard', '📊', 'Dashboard', '/admin-panel'),
        ('products',  '🛍️', 'Products',  '/admin-panel/products'),
        ('orders',    '📦', 'Orders',    '/admin-panel/orders'),
        ('users',     '👥', 'Users',     '/admin-panel/users'),
        ('reviews',   '⭐', 'Reviews',   '/admin-panel/reviews'),
        ('records',   '🗂️', 'Records',   '/admin-panel/records'),
        ('analytics', '📉', 'Analytics', '/admin-panel/analytics'),
    ]
    nav = ''
    for k,icon,label,url in items:
        cls = 'nav-item active' if active==k else 'nav-item'
        nav += f'<a href="{url}" class="{cls}"><span class="icon">{icon}</span><span class="nav-label">{label}</span></a>'
    return f'''
<div class="sidebar" id="adminSidebar">
  <div class="sidebar-logo">ELITE CLOTH<span>ADMIN PANEL · PORT 5001</span></div>
  <div class="nav-section">Main</div>
  {nav}
  <div class="sidebar-bottom">
    <form method="POST" action="/admin-panel/currency">
      <select name="currency" class="cur-select" onchange="this.form.submit()">
        {''.join(f'<option value="{c}" {"selected" if cur==c else ""}>{s} {c}</option>' for c,s in SYMBOLS.items())}
      </select>
    </form>
    <div style="margin-bottom:10px;">
      <div style="font-size:10px;font-weight:600;color:var(--gray);text-transform:uppercase;letter-spacing:1px;margin-bottom:8px;">Theme</div>
      <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:5px;" id="themePicker">
        <div class="theme-dot" data-theme="dark"     title="Dark"     style="background:#0c0c0f;border:2px solid #e8b84b;"></div>
        <div class="theme-dot" data-theme="midnight" title="Midnight" style="background:#060714;border:2px solid #818cf8;"></div>
        <div class="theme-dot" data-theme="forest"   title="Forest"   style="background:#061208;border:2px solid #4ade80;"></div>
        <div class="theme-dot" data-theme="crimson"  title="Crimson"  style="background:#120608;border:2px solid #f43f5e;"></div>
        <div class="theme-dot" data-theme="ocean"    title="Ocean"    style="background:#040e1a;border:2px solid #38bdf8;"></div>
        <div class="theme-dot" data-theme="gold"     title="Gold"     style="background:#110e00;border:2px solid #f59e0b;"></div>
        <div class="theme-dot" data-theme="purple"   title="Purple"   style="background:#0d0714;border:2px solid #c084fc;"></div>
        <div class="theme-dot" data-theme="light"    title="Light"    style="background:#f5f5f7;border:2px solid #c9a84c;"></div>
      </div>
    </div>
    <a href="http://localhost:5000/store" target="_blank" class="btn btn-ghost" style="display:block;text-align:center;margin-bottom:8px;font-size:12px;">🔗 Open Live Store</a>
    <form method="POST" action="/admin-panel/logout"><button class="logout-btn">⬡ Logout</button></form>
  </div>
</div>'''

def page(content, active='dashboard', title='Admin'):
    flashes = ''.join(f'<div class="flash {cat}">{msg}</div>' for cat,msg in (session.pop('_flashes', None) or []))
    return f'''<!DOCTYPE html><html><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} — Elite Admin</title>
<style>{BASE_STYLE}</style>
</head><body>
<button class="toggle-btn" id="sidebarToggle" onclick="toggleSidebar()" title="Toggle Sidebar">❮</button>
<button class="admin-bell-btn" id="adminBellBtn" onclick="toggleAdminNotifs()" title="Notifications">
  🔔<span class="admin-bell-badge" id="adminBellBadge" style="display:none;">0</span>
</button>
<div class="admin-notif-panel" id="adminNotifPanel">
  <div style="padding:14px 16px;border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;">
    <span style="font-size:13px;font-weight:700;color:var(--white);">Notifications</span>
    <button onclick="markAllAdminNotifsRead()" style="font-size:11px;color:var(--gold);background:none;border:none;cursor:pointer;font-weight:600;">Mark all read</button>
  </div>
  <div id="adminNotifList"><div style="padding:24px;text-align:center;color:var(--gray);font-size:13px;">No notifications</div></div>
</div>
<script>
function toggleAdminNotifs(){{
  var panel=document.getElementById('adminNotifPanel');
  panel.classList.toggle('open');
  if(panel.classList.contains('open')){{loadAdminNotifs();}}
}}
function loadAdminNotifs(){{
  fetch('/admin-panel/notifications')
    .then(r=>r.json()).then(d=>{{
      var badge=document.getElementById('adminBellBadge');
      var list=document.getElementById('adminNotifList');
      if(!d.notifications||d.notifications.length===0){{
        badge.style.display='none';
        list.innerHTML='<div style="padding:24px;text-align:center;color:var(--gray);font-size:13px;">No notifications</div>';
        return;
      }}
      var unread=d.notifications.filter(n=>!n.is_read).length;
      if(unread>0){{badge.textContent=unread>99?'99+':unread;badge.style.display='flex';}}
      else{{badge.style.display='none';}}
      list.innerHTML=d.notifications.map(n=>`
        <div class="admin-notif-item ${{n.is_read?'':'unread'}}">
          <div class="admin-notif-title">${{n.title}}</div>
          <div class="admin-notif-msg">${{n.message}}</div>
          <div class="admin-notif-time">${{n.created_at}}</div>
        </div>`).join('');
    }}).catch(()=>{{}});
}}
function markAllAdminNotifsRead(){{
  fetch('/admin-panel/notifications/mark-read',{{method:'POST'}})
    .then(()=>{{loadAdminNotifs();}});
}}
// Poll every 30s for new notifications
setInterval(function(){{
  fetch('/admin-panel/notifications/count')
    .then(r=>r.json()).then(d=>{{
      var badge=document.getElementById('adminBellBadge');
      if(d.count>0){{badge.textContent=d.count>99?'99+':d.count;badge.style.display='flex';}}
      else{{badge.style.display='none';}}
    }}).catch(()=>{{}});
}},30000);
// Load count on page load
fetch('/admin-panel/notifications/count')
  .then(r=>r.json()).then(d=>{{
    var badge=document.getElementById('adminBellBadge');
    if(d.count>0){{badge.textContent=d.count>99?'99+':d.count;badge.style.display='flex';}}
    else{{badge.style.display='none';}}
  }}).catch(()=>{{}});
// Close panel when clicking outside
document.addEventListener('click',function(e){{
  var panel=document.getElementById('adminNotifPanel');
  var bell=document.getElementById('adminBellBtn');
  if(panel&&bell&&!panel.contains(e.target)&&!bell.contains(e.target)){{
    panel.classList.remove('open');
  }}
}});
</script>
<div class="layout" id="adminLayout">
{sidebar(active)}
<div class="main" id="adminMain">
{flashes}
{content}

<!-- RESTOCK MODAL -->
<div class="modal-overlay" id="restockModal">
<div class="modal" style="max-width:440px;">
  <h3>📦 Restock Size</h3>
  <div style="background:rgba(232,184,75,0.08);border:1px solid rgba(232,184,75,0.2);border-radius:10px;padding:14px 16px;margin-bottom:20px;">
    <div style="font-size:14px;font-weight:700;color:var(--white)" id="rsProdName">—</div>
    <div style="font-size:12px;color:var(--gray);margin-top:4px;">Select the size you want to restock below</div>
  </div>
  <div class="form-group">
    <label class="form-label">Select Size</label>
    <div id="rsSizeButtons" style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px;"></div>
    <div id="rsSelectedSizeInfo" style="display:none;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.1);border-radius:8px;padding:10px 14px;margin-bottom:14px;">
      <span style="font-size:12px;color:var(--gray);">Current stock for <strong id="rsSelectedSizeName" style="color:var(--white);">—</strong>: </span>
      <span id="rsCurrentStock" style="font-size:12px;font-weight:700;">—</span>
    </div>
  </div>
  <div class="form-group" id="rsQtyGroup" style="display:none;">
    <label class="form-label">Add Stock Quantity</label>
    <input type="number" id="rsQtyInput" class="form-input" min="1" placeholder="e.g. 20" value="10">
  </div>
  <div id="rsQuickBtns" style="display:none;gap:8px;margin-top:4px;flex-wrap:wrap;">
    <button class="btn btn-ghost" style="font-size:12px;" onclick="var i=document.getElementById('rsQtyInput');i.value=parseInt(i.value||0)+5">+5</button>
    <button class="btn btn-ghost" style="font-size:12px;" onclick="var i=document.getElementById('rsQtyInput');i.value=parseInt(i.value||0)+10">+10</button>
    <button class="btn btn-ghost" style="font-size:12px;" onclick="var i=document.getElementById('rsQtyInput');i.value=parseInt(i.value||0)+20">+20</button>
    <button class="btn btn-ghost" style="font-size:12px;" onclick="var i=document.getElementById('rsQtyInput');i.value=parseInt(i.value||0)+50">+50</button>
  </div>
  <div style="display:flex;gap:10px;margin-top:20px;">
    <button class="btn btn-gold" style="flex:1;" id="rsSubmitBtn" onclick="submitRestock()" disabled>✅ Add Stock</button>
    <button class="btn btn-ghost" onclick="closeModal('restockModal')">Cancel</button>
  </div>
</div></div>

<script>
function openModal(id){{document.getElementById(id).classList.add('open');document.body.style.overflow='hidden';}}
function closeModal(id){{document.getElementById(id).classList.remove('open');document.body.style.overflow='';}}
function showToast(msg){{var t=document.createElement('div');t.style.cssText='position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#e8b84b;color:#000;padding:12px 28px;border-radius:40px;font-size:13px;font-weight:700;z-index:9999;';t.textContent=msg;document.body.appendChild(t);setTimeout(()=>t.remove(),3000);}}
var _rsPid=null,_rsSize=null;
var ALL_SIZES=['XS','S','M','L','XL','XXL'];

function openRestockDirect(pid,name,size,stock){{
  // Dashboard buttons: size already known, skip picker — go straight to qty input
  _rsPid=pid;_rsSize=size;
  var nm=document.getElementById('rsProdName');
  if(nm)nm.textContent=name;
  // Hide size picker, show qty directly
  document.getElementById('rsSizeButtons').innerHTML='';
  var sizeLabel=document.getElementById('rsDirectSizeLabel');
  if(sizeLabel)sizeLabel.textContent='Size: '+size;
  document.getElementById('rsSelectedSizeInfo').style.display='block';
  document.getElementById('rsSelectedSizeName').textContent=size;
  var sc=document.getElementById('rsCurrentStock');
  sc.textContent=stock===0?'🔴 Out of stock':'⚠️ '+stock+' units';
  sc.style.color=stock===0?'var(--red)':'var(--gold)';
  document.getElementById('rsQtyGroup').style.display='block';
  document.getElementById('rsQuickBtns').style.display='flex';
  document.getElementById('rsSubmitBtn').disabled=false;
  if(document.getElementById('rsQtyInput'))document.getElementById('rsQtyInput').value=10;
  openModal('restockModal');
}}
function openRestockModal(pid,name,size,stock){{
  _rsPid=pid;_rsSize=null;
  var nm=document.getElementById('rsProdName');
  if(nm)nm.textContent=name;
  // Reset UI
  document.getElementById('rsSelectedSizeInfo').style.display='none';
  document.getElementById('rsQtyGroup').style.display='none';
  document.getElementById('rsQuickBtns').style.display='none';
  document.getElementById('rsSubmitBtn').disabled=true;
  if(document.getElementById('rsQtyInput'))document.getElementById('rsQtyInput').value=10;
  // Fetch current size stocks for this product then render buttons
  fetch('/admin-panel/products/'+pid+'/size-stocks')
    .then(function(r){{return r.json();}})
    .then(function(d){{
      var container=document.getElementById('rsSizeButtons');
      container.innerHTML='';
      var sizes=d.sizes||{{}};
      ALL_SIZES.forEach(function(sz){{
        var stk=sizes[sz]!==undefined?sizes[sz]:0;
        var btn=document.createElement('button');
        btn.className='btn btn-ghost';
        btn.style.cssText='font-size:12px;padding:6px 14px;display:flex;flex-direction:column;align-items:center;gap:2px;min-width:52px;';
        btn.innerHTML='<span style="font-weight:700;font-size:13px;">'+sz+'</span><span style="font-size:10px;color:'+(stk===0?'var(--red)':'var(--gold)')+';">'+(stk===0?'0 ⚠':stk)+' left</span>';
        btn.onclick=function(){{
          // Deselect all
          container.querySelectorAll('button').forEach(function(b){{b.style.background='';b.style.borderColor='';b.style.color='';}});
          // Highlight selected
          btn.style.background='rgba(232,184,75,0.2)';
          btn.style.borderColor='var(--gold)';
          _rsSize=sz;
          // Show info
          document.getElementById('rsSelectedSizeName').textContent=sz;
          var sc=document.getElementById('rsCurrentStock');
          sc.textContent=stk===0?'🔴 Out of stock':'⚠️ '+stk+' units';
          sc.style.color=stk===0?'var(--red)':'var(--gold)';
          document.getElementById('rsSelectedSizeInfo').style.display='block';
          document.getElementById('rsQtyGroup').style.display='block';
          document.getElementById('rsQuickBtns').style.display='flex';
          document.getElementById('rsSubmitBtn').disabled=false;
        }};
        container.appendChild(btn);
      }});
    }})
    .catch(function(){{
      // Fallback: show static buttons with no stock info
      var container=document.getElementById('rsSizeButtons');
      container.innerHTML='';
      ALL_SIZES.forEach(function(sz){{
        var btn=document.createElement('button');
        btn.className='btn btn-ghost';
        btn.style.cssText='font-size:12px;padding:6px 14px;';
        btn.textContent=sz;
        btn.onclick=function(){{
          container.querySelectorAll('button').forEach(function(b){{b.style.background='';b.style.borderColor='';}});
          btn.style.background='rgba(232,184,75,0.2)';btn.style.borderColor='var(--gold)';
          _rsSize=sz;
          document.getElementById('rsQtyGroup').style.display='block';
          document.getElementById('rsQuickBtns').style.display='flex';
          document.getElementById('rsSubmitBtn').disabled=false;
        }};
        container.appendChild(btn);
      }});
    }});
  openModal('restockModal');
}}
function submitRestock(){{
  if(!_rsSize){{showToast('Please select a size first');return;}}
  var qi=document.getElementById('rsQtyInput');
  var qty=qi?parseInt(qi.value):0;
  if(!qty||qty<1){{showToast('Please enter a valid quantity');return;}}
  fetch('/admin-panel/products/'+_rsPid+'/restock-size',{{
    method:'POST',
    headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{size:_rsSize,stock:qty}})
  }}).then(function(r){{return r.json();}}).then(function(d){{
    if(d.success){{
      showToast('✅ Added '+qty+' to size '+_rsSize+'. New total: '+d.new_stock+' units!');
      closeModal('restockModal');
      setTimeout(function(){{location.reload();}},800);
    }}else{{showToast('❌ Failed to update stock');}}
  }});
}}
document.addEventListener('click',function(e){{
  if(e.target.classList.contains('modal-overlay')&&e.target.classList.contains('open')){{
    e.target.classList.remove('open');document.body.style.overflow='';
  }}
}});
</script>

</div></div>
<script>
function editInline(field, id, currentVal) {{
    document.getElementById('disp-'+field+'-'+id).style.display='none';
    document.getElementById('edit-btn-'+field+'-'+id).style.display='none';
    const inp = document.getElementById('inp-'+field+'-'+id);
    inp.style.display='inline-block'; inp.value=currentVal; inp.focus();
    document.getElementById('save-btn-'+field+'-'+id).style.display='inline-block';
    document.getElementById('cancel-btn-'+field+'-'+id).style.display='inline-block';
}}
function cancelInline(field, id) {{
    document.getElementById('disp-'+field+'-'+id).style.display='inline';
    document.getElementById('edit-btn-'+field+'-'+id).style.display='inline-block';
    document.getElementById('inp-'+field+'-'+id).style.display='none';
    document.getElementById('save-btn-'+field+'-'+id).style.display='none';
    document.getElementById('cancel-btn-'+field+'-'+id).style.display='none';
}}
function saveInline(field, id, route) {{
    const val = document.getElementById('inp-'+field+'-'+id).value;
    fetch(route, {{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{[field]:val}})}})
    .then(r=>r.json()).then(d=>{{
        if(d.success){{
            document.getElementById('disp-'+field+'-'+id).textContent = d.display || val;
            cancelInline(field, id);
            showToast('✅ '+field+' updated');
        }}
    }});
}}
function showToast(msg){{
    const t=document.createElement('div');
    t.style.cssText='position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#e8b84b;color:#000;padding:12px 28px;border-radius:40px;font-size:13px;font-weight:700;z-index:9999;';
    t.textContent=msg; document.body.appendChild(t); setTimeout(()=>t.remove(),2500);
}}
(function updatePriceLabels() {{
    const RATES   = {{USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5}};
    const SYMBOLS = {{USD:'$',NGN:'₦',GBP:'£',EUR:'€',GHS:'₵'}};
    const curSel = document.querySelector('.cur-select');
    const cur = curSel ? curSel.value : 'USD';
    const sym = SYMBOLS[cur] || '$';
    const rate = RATES[cur] || 1;
    function setLabel(id, lbl) {{
        const el = document.getElementById(id);
        if (el) el.textContent = lbl + ' in ' + cur + ' (' + sym + ')';
    }}
    function setPlaceholder(id) {{
        const el = document.getElementById(id);
        if (el) el.placeholder = 'e.g. ' + (rate >= 100 ? Math.round(25 * rate).toLocaleString() : (25 * rate).toFixed(2));
    }}
    document.addEventListener('DOMContentLoaded', () => {{
        setLabel('addPriceLbl', 'Price');
        setLabel('editPriceLbl', 'Price');
        setPlaceholder('addPriceInput');
        setPlaceholder('edit-price');
        const sel = document.querySelector('.cur-select');
        if (sel) sel.addEventListener('change', () => {{
            const c2 = sel.value;
            const s2 = SYMBOLS[c2] || '$';
            ['addPriceLbl','editPriceLbl'].forEach(id => {{
                const el = document.getElementById(id);
                if (el) el.textContent = 'Price in ' + c2 + ' (' + s2 + ')';
            }});
        }});
    }});
}})();

function onCoverSelected(input) {{
    const file = input.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = function(e) {{
        document.getElementById('coverPreviewImg').src = e.target.result;
        document.getElementById('coverFileName').textContent = file.name;
        document.getElementById('coverUploadLabel').style.display = 'none';
        document.getElementById('coverPreviewWrap').style.display = 'block';
        document.getElementById('coverPickerArea').style.borderColor = 'var(--green)';
        document.getElementById('coverPickerArea').style.background = 'rgba(46,213,115,0.04)';
    }};
    reader.readAsDataURL(file);
}}
function removeCover() {{
    document.getElementById('coverFileInput').value = '';
    document.getElementById('coverPreviewImg').src = '';
    document.getElementById('coverFileName').textContent = '';
    document.getElementById('coverUploadLabel').style.display = 'flex';
    document.getElementById('coverPreviewWrap').style.display = 'none';
    document.getElementById('coverPickerArea').style.borderColor = 'var(--gold)';
    document.getElementById('coverPickerArea').style.background = 'rgba(232,184,75,0.04)';
}}
function setVariantCount(n) {{
    document.getElementById('variantCountInput').value = n;
    [1,2,3].forEach(i => {{
        const row = document.getElementById('vrow'+i);
        const btn = document.getElementById('varCount'+i);
        if (row) row.style.display = i <= n ? 'block' : 'none';
        if (btn) {{
            btn.style.borderColor = i === n ? 'var(--gold)' : 'var(--border)';
            btn.style.color = i === n ? 'var(--gold)' : 'var(--gray)';
        }}
        const inp = document.querySelector('input[name="price_'+i+'"]');
        if (inp) inp.required = i <= n && i === 1;
    }});
    updateVariantPriceLabels();
}}
function updateVariantPriceLabels() {{
    const RATES   = {{USD:1,NGN:1600,GBP:0.79,EUR:0.92,GHS:15.5}};
    const SYMBOLS = {{USD:'$',NGN:'₦',GBP:'£',EUR:'€',GHS:'₵'}};
    const saved = JSON.parse(localStorage.getItem('elite_settings') || '{{}}');
    const cur = saved.currency || 'USD';
    const sym = SYMBOLS[cur] || '$';
    [1,2,3].forEach(i => {{
        const lbl = document.getElementById('priceLbl'+i);
        if (lbl) lbl.textContent = 'Price in ' + cur + ' (' + sym + ')';
    }});
}}
function previewVariantImg(input, num) {{
    const file = input.files[0];
    if (!file) return;
    document.getElementById('imgTxt'+num).textContent = file.name;
    const reader = new FileReader();
    reader.onload = e => {{
        const prev = document.getElementById('imgPrev'+num);
        if (prev) {{ prev.src = e.target.result; prev.style.display = 'block'; }}
    }};
    reader.readAsDataURL(file);
}}
document.addEventListener('DOMContentLoaded', () => {{
    setVariantCount(1);
}});
function previewImg(input) {{
    const file = input.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = e => {{
        const preview = document.getElementById('imgPreview');
        if (preview) {{ preview.src = e.target.result; preview.style.display = 'block'; }}
    }};
    reader.readAsDataURL(file);
}}
function toggleSidebar() {{
    const sidebar = document.getElementById('adminSidebar');
    const layout  = document.getElementById('adminLayout');
    const btn     = document.getElementById('sidebarToggle');
    const collapsed = sidebar.classList.toggle('collapsed');
    layout.classList.toggle('collapsed', collapsed);
    btn.classList.toggle('collapsed', collapsed);
    btn.textContent = collapsed ? '❯' : '❮';
    localStorage.setItem('elite_admin_sidebar', collapsed ? '1' : '0');
}}
document.addEventListener('DOMContentLoaded', () => {{
    const savedState = localStorage.getItem('elite_admin_sidebar');
    if (savedState === '1') {{
        const sidebar = document.getElementById('adminSidebar');
        const layout  = document.getElementById('adminLayout');
        const btn     = document.getElementById('sidebarToggle');
        if(sidebar) sidebar.classList.add('collapsed');
        if(layout)  layout.classList.add('collapsed');
        if(btn)  {{ btn.classList.add('collapsed'); btn.textContent = '❯'; }}
    }}
}});
function confirmDelete(msg, url){{if(confirm(msg)) window.location=url;}}
function updateBulkBar(){{
    const checked = document.querySelectorAll('.prod-chk:checked');
    const bar = document.getElementById('bulkBar');
    document.getElementById('bulkCount').textContent = checked.length;
    bar.style.display = checked.length > 0 ? 'flex' : 'none';
}}
function toggleAllProds(chk){{
    document.querySelectorAll('.prod-chk').forEach(c => {{ c.checked = chk.checked; }});
    updateBulkBar();
}}
function selectAllProds(){{
    document.querySelectorAll('.prod-chk').forEach(c => {{ c.checked = true; }});
    updateBulkBar();
}}
function bulkDelete(){{
    const ids = Array.from(document.querySelectorAll('.prod-chk:checked')).map(c => c.value);
    if(ids.length === 0) return;
    if(!confirm('Delete ' + ids.length + ' product(s)? This cannot be undone.')) return;
    fetch('/admin-panel/products/bulk-delete', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{ids}})
    }}).then(r => r.json()).then(d => {{
        if(d.success){{
            ids.forEach(id => {{
                const row = document.getElementById('prow-' + id);
                if(row) row.remove();
            }});
            showToast('✅ ' + ids.length + ' product(s) deleted!');
            document.getElementById('bulkBar').style.display = 'none';
            document.getElementById('selectAllChk').checked = false;
        }}
    }}).catch(() => showToast('❌ Delete failed'));
}}
function openModal(id){{document.getElementById(id).classList.add('open');document.body.style.overflow='hidden';}}
function closeModal(id){{document.getElementById(id).classList.remove('open');document.body.style.overflow='';}}

// ── CLOSE MODAL WHEN CLICKING OUTSIDE (ON THE OVERLAY) ──
document.addEventListener('click', function(e) {{
    if (e.target.classList.contains('modal-overlay') && e.target.classList.contains('open')) {{
        e.target.classList.remove('open');
        document.body.style.overflow='';
    }}
}});

const THEMES = {{
  dark:     {{'--bg':'#0c0c0f','--surface':'#16161a','--border':'#2a2a35','--gold':'#e8b84b','--gold2':'#f5d580','--white':'#f0f0f5','--gray':'#8888a0'}},
  midnight: {{'--bg':'#060714','--surface':'#0e0f24','--border':'#1e2040','--gold':'#818cf8','--gold2':'#a5b4fc','--white':'#e2e8ff','--gray':'#6b7280'}},
  forest:   {{'--bg':'#061208','--surface':'#0d1f10','--border':'#1a3a1d','--gold':'#4ade80','--gold2':'#86efac','--white':'#f0fff4','--gray':'#6b9970'}},
  crimson:  {{'--bg':'#120608','--surface':'#1f0d10','--border':'#3a1a1d','--gold':'#f43f5e','--gold2':'#fb7185','--white':'#fff0f3','--gray':'#997080'}},
  ocean:    {{'--bg':'#040e1a','--surface':'#071828','--border':'#0d2d45','--gold':'#38bdf8','--gold2':'#7dd3fc','--white':'#f0f9ff','--gray':'#607d8b'}},
  gold:     {{'--bg':'#110e00','--surface':'#1c1800','--border':'#332e00','--gold':'#f59e0b','--gold2':'#fcd34d','--white':'#fffbeb','--gray':'#927c3a'}},
  purple:   {{'--bg':'#0d0714','--surface':'#150e20','--border':'#2a1a40','--gold':'#c084fc','--gold2':'#e9d5ff','--white':'#faf5ff','--gray':'#9d7ec0'}},
  light:    {{'--bg':'#f5f5f7','--surface':'#ffffff','--border':'#e0e0e8','--gold':'#c9a84c','--gold2':'#e8c97a','--white':'#0a0a0a','--gray':'#555570','--red':'#dc2626','--green':'#16a34a','--blue':'#2563eb'}},
}};
function applyTheme(name) {{
  const t = THEMES[name];
  if (!t) return;
  document.documentElement.setAttribute('data-theme', name);
  Object.entries(t).forEach(([k,v]) => document.documentElement.style.setProperty(k,v));
  localStorage.setItem('elite_admin_theme', name);
  document.querySelectorAll('.theme-dot').forEach(d => {{
    d.classList.toggle('active', d.dataset.theme === name);
  }});
}}
(function() {{
  const saved = localStorage.getItem('elite_admin_theme') || 'dark';
  applyTheme(saved);
  document.addEventListener('DOMContentLoaded', () => {{
    document.querySelectorAll('.theme-dot').forEach(dot => {{
      dot.addEventListener('click', () => applyTheme(dot.dataset.theme));
    }});
    const current = localStorage.getItem('elite_admin_theme') || 'dark';
    const activeDot = document.querySelector(`.theme-dot[data-theme="${{current}}"]`);
    if (activeDot) activeDot.classList.add('active');
  }});
}})();
</script>
</body></html>'''

# ─────────────────────────────────────────
# AUTH
# ─────────────────────────────────────────
@app.route('/admin-panel', methods=['GET'])
@app.route('/admin-panel/dashboard', methods=['GET'])
@admin_required
def admin_dashboard():
    conn_s = sqlite3.connect(STORE_DB)
    cs = conn_s.cursor()
    cs.execute('SELECT COUNT(*) FROM products')
    total_products = cs.fetchone()[0]
    cs.execute('SELECT COUNT(*) FROM orders')
    total_orders = cs.fetchone()[0]
    cs.execute('SELECT COALESCE(SUM(total),0) FROM orders')
    total_rev = cs.fetchone()[0]
    cs.execute("SELECT COUNT(*) FROM orders WHERE status='confirmed' OR status='processing'")
    pending = cs.fetchone()[0]
    cs.execute('SELECT COUNT(*) FROM products WHERE stock < 20')
    low_stock = cs.fetchone()[0]
    try:
        cs.execute('SELECT id,user_email,total,status,created_at,payment_method FROM orders ORDER BY id DESC LIMIT 8')
    except:
        cs.execute('SELECT id,user_email,total,status,created_at FROM orders ORDER BY id DESC LIMIT 8')
    recent_orders = cs.fetchall()
    conn_s.close()
    conn_u = sqlite3.connect(USERS_DB)
    cu = conn_u.cursor()
    cu.execute('SELECT COUNT(*) FROM users')
    total_users = cu.fetchone()[0]
    conn_u.close()

    orders_html = ''.join(f'''<tr>
        <td><span style="font-family:'DM Mono',monospace;color:var(--gold)">#{r[0]}</span></td>
        <td style="color:var(--gray);font-size:12px">{r[1]}</td>
        <td style="font-weight:600">{fmt(r[2])}</td>
        <td><span class="badge badge-{r[3]}">{r[3]}</span></td>
        <td style="color:var(--gray);font-size:12px">{r[4]}</td>
        <td><a href="/admin-panel/orders/{r[0]}" class="btn btn-ghost" style="padding:5px 10px;font-size:11px;">View</a></td>
    </tr>''' for r in recent_orders)

    # Sales chart data - last 14 days
    from datetime import timedelta
    conn_chart = sqlite3.connect(STORE_DB)
    cc = conn_chart.cursor()
    chart_labels = []
    chart_revenue = []
    chart_orders_data = []
    for i in range(13, -1, -1):
        day = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
        label = (datetime.now() - timedelta(days=i)).strftime('%b %d')
        cc.execute('SELECT COALESCE(SUM(total),0), COUNT(*) FROM orders WHERE created_at LIKE ?', (day+'%',))
        row = cc.fetchone()
        chart_labels.append(label)
        chart_revenue.append(round(row[0] * RATES.get(get_currency(), 1), 2))
        chart_orders_data.append(row[1])
    conn_chart.close()

    # Low stock products (total)
    conn_ls = sqlite3.connect(STORE_DB)
    cls = conn_ls.cursor()
    # Sync each product's stock to the sum of its size stocks first
    try:
        cls.execute('SELECT DISTINCT product_id FROM product_size_stock')
        pids = [r[0] for r in cls.fetchall()]
        for pid in pids:
            cls.execute('SELECT SUM(stock) FROM product_size_stock WHERE product_id=?', (pid,))
            size_sum = cls.fetchone()[0]
            if size_sum is not None:
                cls.execute('UPDATE products SET stock=? WHERE id=?', (size_sum, pid))
        conn_ls.commit()
    except: pass
    cls.execute('SELECT id, name, category, stock, description FROM products WHERE stock < 20 ORDER BY name ASC, stock ASC')
    low_stock_items = cls.fetchall()

    # Per-size stock alerts (stock <= 3)
    size_oos_items = []
    try:
        cls.execute('''SELECT p.id, p.name, p.category, s.size, s.stock, p.description
                       FROM product_size_stock s JOIN products p ON p.id = s.product_id
                       WHERE s.stock <= 3 ORDER BY s.stock ASC, p.name ASC LIMIT 50''')
        size_oos_items = cls.fetchall()
    except: pass
    conn_ls.close()

    # Group low stock items by product name for folder display
    from collections import OrderedDict as _OD
    ls_groups = _OD()
    for ls in low_stock_items:
        ls_groups.setdefault(ls[1], []).append(ls)

    low_stock_html = ''
    if ls_groups:
        for ls_name, ls_variants in ls_groups.items():
            multi = len(ls_variants) > 1
            ls_gid = f'lsg-{abs(hash(ls_name)) % 999999}'
            first = ls_variants[0]
            total_ls_stock = sum(v[3] for v in ls_variants)
            sc = 'color:var(--red);font-weight:700' if total_ls_stock == 0 else ('color:var(--gold);font-weight:700' if total_ls_stock < 20 else '')
            if multi:
                low_stock_html += f'''<tr style="background:rgba(232,184,75,0.04);cursor:pointer;" onclick="toggleLsGroup('{ls_gid}')">
        <td><strong>{ls_name}</strong><div style="font-size:10px;color:var(--gray);margin-top:2px;">📁 {len(ls_variants)} styles</div></td>
        <td><span class="badge badge-{first[2].lower()}">{first[2]}</span></td>
        <td style="{sc}">{total_ls_stock} total <span id="lsarrow-{ls_gid}" style="font-size:10px;color:var(--gray);">▶ expand</span></td>
        <td></td>
    </tr>'''
                for v in ls_variants:
                    vsc = 'color:var(--red);font-weight:700' if v[3]==0 else 'color:var(--gold);font-weight:700'
                    vdesc = v[4] or ''
                    desc_html = f'<div style="font-size:10px;color:var(--gray);margin-top:2px;">{vdesc}</div>' if vdesc else ''
                    low_stock_html += f'''<tr class="lsgroup-{ls_gid}" style="display:none;background:rgba(255,255,255,0.02);">
        <td style="padding-left:24px;"><span style="color:var(--gray);font-size:11px;">↳</span> {ls_name}{desc_html}</td>
        <td><span class="badge badge-{v[2].lower()}">{v[2]}</span></td>
        <td style="{vsc}">{v[3]} {"(Out)" if v[3]==0 else "left"}</td>
        <td><button class="btn btn-ghost" style="padding:4px 8px;font-size:11px;" onclick="event.stopPropagation();openRestockModal({v[0]},`{v[1].replace('`','&#96;')}`,`XS`,{v[3]})">📦 Restock</button></td>
    </tr>'''
            else:
                v = ls_variants[0]
                vsc = 'color:var(--red);font-weight:700' if v[3]==0 else 'color:var(--gold);font-weight:700'
                vdesc = v[4] or ''
                desc_html = f'<div style="font-size:10px;color:var(--gray);margin-top:2px;">{vdesc}</div>' if vdesc else ''
                low_stock_html += f'''<tr>
        <td><strong>{ls_name}</strong>{desc_html}</td>
        <td><span class="badge badge-{v[2].lower()}">{v[2]}</span></td>
        <td style="{vsc}">{v[3]} {"(Out)" if v[3]==0 else "left"}</td>
        <td><button class="btn btn-ghost" style="padding:4px 8px;font-size:11px;" onclick="openRestockModal({v[0]},`{v[1].replace('`','&#96;')}`,`XS`,{v[3]})">📦 Restock</button></td>
    </tr>'''
    else:
        low_stock_html = '<tr><td colspan="4" style="color:var(--green);text-align:center;padding:20px;">✓ All products well stocked</td></tr>'

    # Build size alerts HTML
    size_alerts_html = ''
    for si in size_oos_items:
        pid2, pname2, cat2, sz2, stk2 = si[0], si[1], si[2], si[3], si[4]
        desc2 = si[5] if len(si) > 5 and si[5] else ''
        clr = 'var(--red)' if stk2 == 0 else 'var(--gold)'
        lbl = 'Out of Stock' if stk2 == 0 else f'Only {stk2} left'
        bbg = 'rgba(255,71,87,0.15)' if stk2 == 0 else 'rgba(232,184,75,0.15)'
        bclr = 'var(--red)' if stk2 == 0 else 'var(--gold)'
        desc_html = f'<div style="font-size:10px;color:var(--gray);margin-top:2px;">{desc2}</div>' if desc2 else ''
        size_alerts_html += f'''<tr>
        <td><strong>{pname2}</strong>{desc_html}</td>
        <td><span class="badge badge-{cat2.lower()}">{cat2}</span></td>
        <td><span style="background:{bbg};color:{bclr};padding:2px 10px;border-radius:20px;font-size:11px;font-weight:700;">{sz2}</span></td>
        <td style="color:{clr};font-weight:700;font-size:12px;">{lbl}</td>
        <td><button class="btn btn-green" style="padding:4px 10px;font-size:11px;" onclick="openRestockDirect({pid2},'{pname2.replace(chr(39),chr(96))}','{sz2}',{stk2})">📦 Restock</button></td>
    </tr>'''
    if not size_alerts_html:
        size_alerts_html = '<tr><td colspan="5" style="color:var(--green);text-align:center;padding:20px;">✓ All sizes well stocked</td></tr>'

    import json as _json
    chart_labels_json = _json.dumps(chart_labels)
    chart_revenue_json = _json.dumps(chart_revenue)
    chart_orders_json = _json.dumps(chart_orders_data)

    content = f'''
<div class="page-header">
  <div class="page-title">Admin <span>Dashboard</span></div>
  <div class="live-badge"><div class="live-dot"></div>LIVE SYNC WITH STORE</div>
</div>
<div class="stats-grid">
  <div class="stat-card gold">
    <div class="stat-label">💰 Total Revenue</div>
    <div class="stat-value">{fmt(total_rev)}</div>
    <div class="stat-sub">All time</div>
  </div>
  <div class="stat-card blue">
    <div class="stat-label">📦 Total Orders</div>
    <div class="stat-value">{total_orders}</div>
    <div class="stat-sub">{pending} pending</div>
  </div>
  <div class="stat-card green">
    <div class="stat-label">👥 Total Users</div>
    <div class="stat-value">{total_users}</div>
  </div>
  <div class="stat-card red">
    <div class="stat-label">🛍️ Products</div>
    <div class="stat-value">{total_products}</div>
    <div class="stat-sub" style="color:{{'var(--red)' if low_stock else 'var(--gray)'}}">{'⚠️ '+str(low_stock)+' not well stocked' if low_stock else 'All good'}</div>
  </div>
</div>

<div style="display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-bottom:20px;">
  <div class="card" style="padding:20px;">
    <div class="card-header" style="padding:0 0 16px 0;border:none;">
      <div class="card-title">📈 Revenue — Last 14 Days</div>
    </div>
    <canvas id="revenueChart" height="160"></canvas>
  </div>
  <div class="card" style="padding:20px;">
    <div class="card-header" style="padding:0 0 16px 0;border:none;">
      <div class="card-title">📦 Orders — Last 14 Days</div>
    </div>
    <canvas id="ordersChart" height="160"></canvas>
  </div>
</div>

<!-- SIZE STOCK ALERTS TABLE -->
<div class="card" style="margin-bottom:20px;">
  <div class="card-header">
    <div class="card-title">📏 Size Stock Alerts <span style="font-size:11px;color:var(--gray);font-weight:400;margin-left:8px;">Sizes with 3 or fewer units</span></div>
  </div>
  <table>
    <thead><tr><th>Product</th><th>Category</th><th>Size</th><th>Status</th><th>Action</th></tr></thead>
    <tbody>{size_alerts_html}</tbody>
  </table>
</div>

<div style="display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-bottom:20px;">
  <div class="card">
    <div class="card-header"><div class="card-title">⚠️ Low Stock Alerts</div><a href="/admin-panel/products" class="btn btn-ghost">View All</a></div>
    <table><thead><tr><th>Product</th><th>Category</th><th>Stock</th><th>Action</th></tr></thead>
    <tbody>{low_stock_html}</tbody></table>
  </div>
  <div class="card">
    <div class="card-header"><div class="card-title">🕐 Recent Orders</div><a href="/admin-panel/orders" class="btn btn-ghost">View All</a></div>
    <table><thead><tr><th>#</th><th>Customer</th><th>Total</th><th>Status</th><th>Action</th></tr></thead>
    <tbody>{"".join(f'''<tr>
        <td><span style="font-family:DM Mono,monospace;color:var(--gold)">#{r[0]}</span></td>
        <td style="color:var(--gray);font-size:12px">{r[1]}</td>
        <td style="font-weight:600">{fmt(r[2])}</td>
        <td><span class="badge badge-{r[3]}">{r[3]}</span></td>
        <td><a href="/admin-panel/orders/{r[0]}" class="btn btn-ghost" style="padding:5px 10px;font-size:11px;">View</a></td>
    </tr>''' for r in recent_orders)}</tbody></table>
  </div>
</div>

<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<script>
(function(){{
  const labels = {chart_labels_json};
  const revenue = {chart_revenue_json};
  const orders = {chart_orders_json};
  const gridColor = 'rgba(255,255,255,0.06)';
  const textColor = '#8888a0';

  new Chart(document.getElementById('revenueChart'), {{
    type: 'line',
    data: {{
      labels,
      datasets: [{{
        label: 'Revenue',
        data: revenue,
        borderColor: '#e8b84b',
        backgroundColor: 'rgba(232,184,75,0.08)',
        borderWidth: 2,
        pointBackgroundColor: '#e8b84b',
        pointRadius: 3,
        fill: true,
        tension: 0.4
      }}]
    }},
    options: {{
      responsive: true,
      plugins: {{ legend: {{ display: false }} }},
      scales: {{
        x: {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }},
        y: {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }}
      }}
    }}
  }});

  new Chart(document.getElementById('ordersChart'), {{
    type: 'bar',
    data: {{
      labels,
      datasets: [{{
        label: 'Orders',
        data: orders,
        backgroundColor: 'rgba(61,142,248,0.7)',
        borderRadius: 4
      }}]
    }},
    options: {{
      responsive: true,
      plugins: {{ legend: {{ display: false }} }},
      scales: {{
        x: {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }},
        y: {{ ticks: {{ color: textColor, font: {{ size: 10 }}, stepSize: 1 }}, grid: {{ color: gridColor }} }}
      }}
    }}
  }});
}})();
</script>
<script>
function toggleLsGroup(gid) {{
  var rows = document.querySelectorAll('.lsgroup-' + gid);
  var arrow = document.getElementById('lsarrow-' + gid);
  var isOpen = rows.length > 0 && rows[0].style.display !== 'none';
  rows.forEach(function(r) {{ r.style.display = isOpen ? 'none' : 'table-row'; }});
  if (arrow) arrow.textContent = isOpen ? '▶ expand' : '▼ collapse';
}}
</script>'''
    return page(content, 'dashboard', 'Dashboard')

@app.route('/admin-panel/login', methods=['GET','POST'])
def admin_login():
    error = ''
    if request.method == 'POST':
        if request.form.get('password') == ADMIN_PASS:
            session['admin_logged_in'] = True
            session['currency'] = 'USD'
            return redirect(url_for('admin_dashboard'))
        error = 'Incorrect password'
    return render_template_string(f'''<!DOCTYPE html><html><head>
<meta charset="UTF-8"><title>Admin Login</title>
<style>{BASE_STYLE}
.login-card form{{text-align:left;}}
</style></head><body>
<div class="login-wrap">
<div class="login-card">
  <div class="login-logo">ELITE CLOTH</div>
  <div class="login-sub">ADMIN PANEL — PORT 5001</div>
  {"<div class='flash error'>"+error+"</div>" if error else ""}
  <form method="POST">
    <div class="form-group">
      <label class="form-label">Admin Password</label>
      <input name="password" type="password" class="form-input" placeholder="Enter admin password" autofocus>
    </div>
    <button type="submit" class="btn btn-gold" style="width:100%;padding:12px;font-size:14px;margin-top:8px;">Login to Admin Panel</button>
  </form>
  <div style="margin-top:20px;text-align:center;font-size:12px;color:var(--gray);">
    <a href="http://localhost:5000/store" style="color:var(--gold);">← Back to Live Store</a>
  </div>
</div></div></body></html>''')

@app.route('/admin-panel/logout', methods=['POST'])
def admin_logout():
    session.clear()
    return redirect(url_for('admin_login'))

@app.route('/admin-panel/currency', methods=['POST'])
def set_currency():
    session['currency'] = request.form.get('currency', 'USD')
    return redirect(request.referrer or url_for('admin_dashboard'))

# ─────────────────────────────────────────
# PRODUCTS
# ─────────────────────────────────────────
@app.route('/admin-panel/products')
@admin_required
def admin_products():
    q = request.args.get('q','').strip()
    cat = request.args.get('cat','')
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    if q:
        c.execute('SELECT * FROM products WHERE name LIKE ? ORDER BY name ASC, id ASC', (f'%{q}%',))
    elif cat:
        c.execute('SELECT * FROM products WHERE category=? ORDER BY name ASC, id ASC', (cat,))
    else:
        c.execute('SELECT * FROM products ORDER BY name ASC, id ASC')
    rows = c.fetchall()

    # Sync each product's stock column to SUM of its size stocks
    for r in rows:
        pid = r[0]
        c.execute('SELECT SUM(stock) FROM product_size_stock WHERE product_id=?', (pid,))
        size_sum = c.fetchone()[0]
        if size_sum is not None:
            c.execute('UPDATE products SET stock=? WHERE id=?', (size_sum, pid))
    conn.commit()

    # Re-fetch after sync so displayed values are accurate
    if q:
        c.execute('SELECT * FROM products WHERE name LIKE ? ORDER BY name ASC, id ASC', (f'%{q}%',))
    elif cat:
        c.execute('SELECT * FROM products WHERE category=? ORDER BY name ASC, id ASC', (cat,))
    else:
        c.execute('SELECT * FROM products ORDER BY name ASC, id ASC')
    rows = c.fetchall()
    conn.close()

    # Group rows by product name for accordion display
    from collections import OrderedDict
    groups = OrderedDict()
    for r in rows:
        name = r[1]
        if name not in groups:
            groups[name] = []
        groups[name].append(r)

    rows_html = ''
    for name, variants in groups.items():
        gid = f'grp-{abs(hash(name)) % 999999}'
        total_stock = sum((v[7] if len(v)>7 else 0) for v in variants)
        stock_color = 'color:var(--red);font-weight:700' if total_stock <= 5 else ''
        multi = len(variants) > 1
        # Folder/group header row
        rows_html += f'''<tr id="hrow-{gid}" style="background:rgba(232,184,75,0.06);cursor:{'pointer' if multi else 'default'};" {'onclick="toggleGroup(\'' + gid + '\')"' if multi else ''}>
        <td style="padding:8px;"><input type="checkbox" class="prod-chk" value="{variants[0][0]}" onchange="updateBulkBar()" style="width:16px;height:16px;accent-color:var(--gold);cursor:pointer;" onclick="event.stopPropagation()"></td>
        <td style="font-family:'DM Mono',monospace;color:var(--gray);font-size:11px">{'📁' if multi else ('#'+str(variants[0][0]))}</td>
        <td><strong>{name}</strong>{f'<span style="font-size:11px;background:rgba(232,184,75,0.15);color:var(--gold);padding:2px 8px;border-radius:20px;margin-left:8px;font-weight:700;">{len(variants)} styles</span>' if multi else f'<div style="font-size:11px;color:#888;margin-top:2px;">{variants[0][2] or ""}</div>'}</td>
        <td><span class="badge badge-{variants[0][4].lower()}">{variants[0][4]}</span></td>
        <td style="color:var(--gray);font-size:12px">{variants[0][5]}</td>
        <td><span style="{stock_color}">{fmt(variants[0][3])}</span></td>
        <td><span style="{stock_color}">{total_stock}{'⚠️' if total_stock<=5 else ''}</span></td>
        <td>{'<span style="font-size:11px;color:var(--gray);">▶ Click to expand</span>' if multi else f'<button class="btn btn-ghost" style="font-size:11px;padding:5px 10px;" onclick="openRestockModal({variants[0][0]},\'{name.replace(chr(39),chr(96))}\',\'XS\',0)">📦 Restock</button>'}</td>
        <td>{'<span style="font-size:11px;color:var(--gray);">'+str(len(variants))+' variants</span>' if multi else f'<button class="btn btn-ghost" style="font-size:11px;padding:5px 10px;" onclick="openEditModal({variants[0][0]},\'{variants[0][1].replace(chr(39), chr(96))}\',{variants[0][3]},{variants[0][7] if len(variants[0])>7 else 0},\'{variants[0][2] or ""}\',\'{variants[0][4]}\',\'{variants[0][5]}\')" >Edit</button><button class="btn btn-danger" style="font-size:11px;padding:5px 10px;margin-left:4px;" onclick="confirmDelete(\'Delete {variants[0][1].replace(chr(39), chr(96))}?\',\'/admin-panel/products/{variants[0][0]}/delete\')">Delete</button>'}</td>
    </tr>'''
        if multi:
            for r in variants:
                stock_val = r[7] if len(r)>7 else 0
                sc = 'color:var(--red);font-weight:700' if stock_val<=5 else ''
                rows_html += f'''<tr id="vrow-{gid}-{r[0]}" class="variant-row-{gid}" style="display:none;background:rgba(255,255,255,0.02);">
        <td style="padding:8px;"><input type="checkbox" class="prod-chk" value="{r[0]}" onchange="updateBulkBar()" style="width:16px;height:16px;accent-color:var(--gold);cursor:pointer;"></td>
        <td style="font-family:'DM Mono',monospace;color:var(--gray);font-size:11px;padding-left:24px;">↳#{r[0]}</td>
        <td><span style="font-size:12px;color:var(--gray);padding-left:16px;">{r[2] or '(no description)'}</span></td>
        <td><span class="badge badge-{r[4].lower()}">{r[4]}</span></td>
        <td style="color:var(--gray);font-size:12px">{r[5]}</td>
        <td>
          <div class="editable">
            <span id="disp-price-{r[0]}">{fmt(r[3])}</span>
            <button class="edit-btn" id="edit-btn-price-{r[0]}" onclick="editInline('price',{r[0]},{r[3]})">✏️</button>
            <input class="edit-input" id="inp-price-{r[0]}" type="number" step="0.01">
            <button class="save-btn" id="save-btn-price-{r[0]}" onclick="saveProd('price',{r[0]})">Save</button>
            <button class="cancel-btn" id="cancel-btn-price-{r[0]}" onclick="cancelInline('price',{r[0]})">✕</button>
          </div>
        </td>
        <td>
          <div class="editable">
            <span id="disp-stock-{r[0]}" style="{sc}">{stock_val}{'⚠️' if stock_val<=5 else ''}</span>
            <button class="edit-btn" id="edit-btn-stock-{r[0]}" onclick="editInline('stock',{r[0]},{stock_val})">✏️</button>
            <input class="edit-input" id="inp-stock-{r[0]}" type="number" min="0">
            <button class="save-btn" id="save-btn-stock-{r[0]}" onclick="saveProd('stock',{r[0]})">Save</button>
            <button class="cancel-btn" id="cancel-btn-stock-{r[0]}" onclick="cancelInline('stock',{r[0]})">✕</button>
          </div>
        </td>
        <td><button class="btn btn-ghost" style="font-size:11px;padding:5px 10px;" onclick="openRestockModal({r[0]},'{r[1].replace(chr(39),chr(96))}','XS',{stock_val})">📦 Restock</button></td>
        <td>
          <button class="btn btn-ghost" style="font-size:11px;padding:5px 10px;" onclick="openEditModal({r[0]},'{r[1].replace(chr(39), chr(96))}',{r[3]},{stock_val},'{r[2] or ''}','{r[4]}','{r[5]}')">Edit</button>
          <button class="btn btn-danger" style="font-size:11px;padding:5px 10px;margin-left:4px;" onclick="confirmDelete('Delete {r[1].replace(chr(39), chr(96))}?','/admin-panel/products/{r[0]}/delete')">Delete</button>
        </td>
    </tr>'''

    content = f'''
<div class="page-header">
  <div class="page-title">Products <span>({len(rows)})</span></div>
  <button class="btn btn-gold" onclick="openModal('addModal')">+ Add Product</button>
</div>

<div class="card" style="padding:16px 20px;margin-bottom:20px;display:flex;gap:12px;align-items:center;">
  <form method="GET" style="display:flex;gap:10px;align-items:center;flex:1;">
    <input name="q" value="{q}" placeholder="🔍 Search products..." class="search-input" style="flex:1;">
    <select name="cat" class="form-input" style="width:140px;">
      <option value="">All Categories</option>
      {''.join(f'<option value="{c}" {"selected" if cat==c else ""}>{c}</option>' for c in ['Men','Women','Kids'])}
    </select>
    <button type="submit" class="btn btn-gold">Search</button>
    <a href="/admin-panel/products" class="btn btn-ghost">Clear</a>
  </form>
</div>

<div class="card">
  <div id="bulkBar" style="display:none;background:rgba(232,184,75,0.1);border:1px solid var(--gold);border-radius:8px;padding:12px 16px;margin-bottom:12px;display:none;align-items:center;justify-content:space-between;">
    <span style="font-size:13px;font-weight:600;color:var(--gold);"><span id="bulkCount">0</span> products selected</span>
    <div style="display:flex;gap:8px;">
      <button class="btn btn-ghost" onclick="selectAllProds()">Select All</button>
      <button class="btn btn-danger" onclick="bulkDelete()">🗑️ Delete Selected</button>
    </div>
  </div>
  <table><thead><tr><th style="width:36px;"><input type="checkbox" id="selectAllChk" onchange="toggleAllProds(this)" style="width:16px;height:16px;accent-color:var(--gold);cursor:pointer;"></th><th>ID</th><th>Name</th><th>Category</th><th>Type</th><th>Price</th><th>Stock</th><th>Size Restock</th><th>Actions</th></tr></thead>
  <tbody>{rows_html}</tbody></table>
</div>

<!-- ADD MODAL -->
<div class="modal-overlay" id="addModal">
<div class="modal" style="max-width:540px;">
  <h3 id="addModalTitle">Add New Product</h3>
  <div id="variantWarning" style="display:none;background:rgba(232,184,75,0.1);border:1px solid rgba(232,184,75,0.3);border-radius:10px;padding:14px 16px;margin-bottom:16px;">
    <div style="font-size:13px;font-weight:700;color:var(--gold);margin-bottom:8px;">⚠️ This product name already exists!</div>
    <div style="font-size:12px;color:var(--gray);margin-bottom:10px;">Adding this will create a new style/variant under the same product card in the store.</div>
    <div id="existingVariantsList" style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px;"></div>
    <div style="display:flex;gap:8px;">
      <button type="button" class="btn btn-gold" style="flex:1;font-size:12px;" onclick="proceedAsVariant()">➕ Add as New Style</button>
      <button type="button" class="btn btn-ghost" style="font-size:12px;" onclick="clearNameAndReset()">✏️ Change Name</button>
    </div>
  </div>
  <form method="POST" action="/admin-panel/products/add-multi" enctype="multipart/form-data" id="addProductForm">
    <div class="form-row">
      <div class="form-group">
        <label class="form-label">Product Name</label>
        <input name="name" id="addNameInput" class="form-input" required placeholder="e.g. Floral Tubes"
               oninput="checkProductName(this.value)">
      </div>
      <div class="form-row" style="flex:1;gap:8px;">
        <div class="form-group">
          <label class="form-label">Category</label>
          <select name="category" class="form-input"><option>Men</option><option>Women</option><option>Kids</option></select>
        </div>
        <div class="form-group">
          <label class="form-label">Type</label>
          <input name="type" class="form-input" placeholder="e.g. T-Shirts">
        </div>
      </div>
    </div>
    <div class="form-group" style="margin-bottom:16px;">
      <label class="form-label">How many styles to add at once?</label>
      <div style="display:flex;gap:8px;margin-top:6px;">
        <button type="button" class="btn btn-ghost" id="varCount1" onclick="setVariantCount(1)" style="flex:1;border:2px solid var(--gold);color:var(--gold);">1 Style</button>
        <button type="button" class="btn btn-ghost" id="varCount2" onclick="setVariantCount(2)" style="flex:1;">2 Styles</button>
        <button type="button" class="btn btn-ghost" id="varCount3" onclick="setVariantCount(3)" style="flex:1;">3 Styles</button>
      </div>
    </div>
    <div id="variantRows">
      <div class="variant-row" id="vrow1" style="background:rgba(232,184,75,0.05);border:1px solid rgba(232,184,75,0.2);border-radius:10px;padding:14px;margin-bottom:12px;">
        <div style="font-size:11px;font-weight:700;color:var(--gold);text-transform:uppercase;letter-spacing:1px;margin-bottom:10px;">Style 1</div>
        <div class="form-row">
          <div class="form-group">
            <label class="form-label" id="priceLbl1">Price</label>
            <input name="price_1" type="number" step="0.01" class="form-input" required placeholder="Enter price">
          </div>
          <div class="form-group">
            <label class="form-label">Stock</label>
            <input name="stock_1" type="number" value="0" class="form-input" style="color:var(--gold);" title="Auto-calculated from sizes above">
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">Description / Style Details</label>
          <input name="desc_1" class="form-input" placeholder="e.g. White with pink print">
        </div>
        <div class="form-group">
          <label class="form-label">Sizes <span style="font-size:10px;color:var(--gray);font-weight:400;text-transform:none;letter-spacing:0;">(tap a size to set its stock quantity)</span></label>
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
            <button type="button" data-variant="1" data-size="XS" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"  style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XS</button>
            <button type="button" data-variant="1" data-size="S" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">S</button>
            <button type="button" data-variant="1" data-size="M" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">M</button>
            <button type="button" data-variant="1" data-size="L" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">L</button>
            <button type="button" data-variant="1" data-size="XL" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"  style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XL</button>
            <button type="button" data-variant="1" data-size="XXL" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)" style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XXL</button>
          </div>
          <div id="sizeInputs_1"></div>
        </div>
        <div class="form-group">
          <label class="form-label">Image</label>
          <label style="display:flex;align-items:center;gap:10px;padding:10px 14px;background:var(--bg);border:1px dashed var(--gold);border-radius:8px;cursor:pointer;font-size:12px;color:var(--gray);">
            <span style="font-size:18px;">📷</span>
            <span id="imgTxt1">Click to upload</span>
            <input name="image_1" type="file" accept="image/*" style="display:none;" onchange="previewVariantImg(this,1)">
          </label>
          <img id="imgPrev1" src="" style="display:none;width:100%;height:80px;object-fit:cover;border-radius:6px;margin-top:6px;">
        </div>
      </div>
      <div class="variant-row" id="vrow2" style="display:none;background:rgba(61,142,248,0.05);border:1px solid rgba(61,142,248,0.2);border-radius:10px;padding:14px;margin-bottom:12px;">
        <div style="font-size:11px;font-weight:700;color:var(--blue);text-transform:uppercase;letter-spacing:1px;margin-bottom:10px;">Style 2</div>
        <div class="form-row">
          <div class="form-group">
            <label class="form-label" id="priceLbl2">Price</label>
            <input name="price_2" type="number" step="0.01" class="form-input" placeholder="Enter price">
          </div>
          <div class="form-group">
            <label class="form-label">Stock</label>
            <input name="stock_2" type="number" value="0" class="form-input" style="color:var(--gold);" title="Auto-calculated from sizes above">
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">Description / Style Details</label>
          <input name="desc_2" class="form-input" placeholder="e.g. Black with gold print">
        </div>
        <div class="form-group">
          <label class="form-label">Sizes <span style="font-size:10px;color:var(--gray);font-weight:400;text-transform:none;letter-spacing:0;">(tap a size to set its stock quantity)</span></label>
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
            <button type="button" data-variant="2" data-size="XS" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"  style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XS</button>
            <button type="button" data-variant="2" data-size="S" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">S</button>
            <button type="button" data-variant="2" data-size="M" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">M</button>
            <button type="button" data-variant="2" data-size="L" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">L</button>
            <button type="button" data-variant="2" data-size="XL" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"  style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XL</button>
            <button type="button" data-variant="2" data-size="XXL" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)" style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XXL</button>
          </div>
          <div id="sizeInputs_2"></div>
        </div>
        <div class="form-group">
          <label class="form-label">Image</label>
          <label style="display:flex;align-items:center;gap:10px;padding:10px 14px;background:var(--bg);border:1px dashed var(--blue);border-radius:8px;cursor:pointer;font-size:12px;color:var(--gray);">
            <span style="font-size:18px;">📷</span>
            <span id="imgTxt2">Click to upload</span>
            <input name="image_2" type="file" accept="image/*" style="display:none;" onchange="previewVariantImg(this,2)">
          </label>
          <img id="imgPrev2" src="" style="display:none;width:100%;height:80px;object-fit:cover;border-radius:6px;margin-top:6px;">
        </div>
      </div>
      <div class="variant-row" id="vrow3" style="display:none;background:rgba(168,85,247,0.05);border:1px solid rgba(168,85,247,0.2);border-radius:10px;padding:14px;margin-bottom:12px;">
        <div style="font-size:11px;font-weight:700;color:var(--purple);text-transform:uppercase;letter-spacing:1px;margin-bottom:10px;">Style 3</div>
        <div class="form-row">
          <div class="form-group">
            <label class="form-label" id="priceLbl3">Price</label>
            <input name="price_3" type="number" step="0.01" class="form-input" placeholder="Enter price">
          </div>
          <div class="form-group">
            <label class="form-label">Stock</label>
            <input name="stock_3" type="number" value="0" class="form-input" style="color:var(--gold);" title="Auto-calculated from sizes above">
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">Description / Style Details</label>
          <input name="desc_3" class="form-input" placeholder="e.g. Red floral pattern">
        </div>
        <div class="form-group">
          <label class="form-label">Sizes <span style="font-size:10px;color:var(--gray);font-weight:400;text-transform:none;letter-spacing:0;">(tap a size to set its stock quantity)</span></label>
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
            <button type="button" data-variant="3" data-size="XS" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"  style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XS</button>
            <button type="button" data-variant="3" data-size="S" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">S</button>
            <button type="button" data-variant="3" data-size="M" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">M</button>
            <button type="button" data-variant="3" data-size="L" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"   style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">L</button>
            <button type="button" data-variant="3" data-size="XL" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)"  style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XL</button>
            <button type="button" data-variant="3" data-size="XXL" onclick="toggleSizeInput(this.dataset.variant,this.dataset.size,this)" style="padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--gray);font-size:12px;font-weight:600;cursor:pointer;transition:all 0.15s;">XXL</button>
          </div>
          <div id="sizeInputs_3"></div>
        </div>
        <div class="form-group">
          <label class="form-label">Image</label>
          <label style="display:flex;align-items:center;gap:10px;padding:10px 14px;background:var(--bg);border:1px dashed var(--purple);border-radius:8px;cursor:pointer;font-size:12px;color:var(--gray);">
            <span style="font-size:18px;">📷</span>
            <span id="imgTxt3">Click to upload</span>
            <input name="image_3" type="file" accept="image/*" style="display:none;" onchange="previewVariantImg(this,3)">
          </label>
          <img id="imgPrev3" src="" style="display:none;width:100%;height:80px;object-fit:cover;border-radius:6px;margin-top:6px;">
        </div>
      </div>
    </div>
    <input type="hidden" name="variant_count" id="variantCountInput" value="1">
    <div id="addFormActions" style="display:flex;gap:10px;margin-top:8px;">
      <button type="submit" id="addSubmitBtn" class="btn btn-gold" style="flex:1;">Add Product</button>
      <button type="button" class="btn btn-ghost" onclick="closeModal('addModal');resetAddModal();">Cancel</button>
    </div>
  </form>
</div></div>

<script>
let _nameCheckTimer = null;
function toggleGroup(gid) {{
    var rows = document.querySelectorAll('.variant-row-' + gid);
    var hrow = document.getElementById('hrow-' + gid);
    var isOpen = rows.length > 0 && rows[0].style.display !== 'none';
    rows.forEach(function(r) {{ r.style.display = isOpen ? 'none' : 'table-row'; }});
    var arrow = hrow ? hrow.querySelector('span[style*="▶"]') : null;
    if (arrow) arrow.textContent = isOpen ? '▶ Click to expand' : '▼ Click to collapse';
}}
function checkProductName(val) {{
    clearTimeout(_nameCheckTimer);
    if (!val.trim()) {{ hideVariantWarning(); return; }}
    _nameCheckTimer = setTimeout(function() {{
        fetch('/admin-panel/products/check-name?name=' + encodeURIComponent(val.trim()))
        .then(function(r) {{ return r.json(); }}).then(function(d) {{
            if (d.exists) {{ showVariantWarning(d.variants); }} else {{ hideVariantWarning(); }}
        }});
    }}, 400);
}}
function showVariantWarning(variants) {{
    document.getElementById('variantWarning').style.display = 'block';
    document.getElementById('addSubmitBtn').style.display = 'none';
    var list = document.getElementById('existingVariantsList');
    var html = '';
    variants.forEach(function(v) {{
        html += '<div style="background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:8px 12px;font-size:12px;">' +
            '<div style="font-weight:700;color:var(--white)">' + v.name + '</div>' +
            '<div style="color:var(--gray)">' + (v.description || 'No description') + '</div>' +
            '<div style="color:var(--gold);font-size:11px;">Stock: ' + v.stock + '</div></div>';
    }});
    list.innerHTML = html;
}}
function hideVariantWarning() {{
    document.getElementById('variantWarning').style.display = 'none';
    document.getElementById('addSubmitBtn').style.display = 'block';
}}
function proceedAsVariant() {{
    document.getElementById('variantWarning').style.display = 'none';
    document.getElementById('addSubmitBtn').style.display = 'block';
    document.getElementById('addSubmitBtn').textContent = '+ Add as New Style';
    document.getElementById('addProductForm').submit();
}}
function clearNameAndReset() {{
    document.getElementById('addNameInput').value = '';
    hideVariantWarning();
    document.getElementById('addNameInput').focus();
}}
function resetAddModal() {{
    document.getElementById('addNameInput').value = '';
    document.getElementById('addSubmitBtn').textContent = 'Add Product';
    hideVariantWarning();
    // Clear size buttons and inputs for all variants
    [1,2,3].forEach(function(v) {{
        var cont = document.getElementById('sizeInputs_' + v);
        if (cont) cont.innerHTML = '';
        // Reset size buttons style
        var parent = cont ? cont.previousElementSibling : null;
        if (parent) parent.querySelectorAll('button').forEach(function(b) {{
            b.style.background = 'var(--bg)'; b.style.borderColor = 'var(--border)'; b.style.color = 'var(--gray)';
        }});
    }});
}}
var _activeSizes = {{}};
function toggleSizeInput(variant, size, btn) {{
    var key = variant + '_' + size;
    var cont = document.getElementById('sizeInputs_' + variant);
    var existing = document.getElementById('sizeRow_' + variant + '_' + size);
    if (existing) {{
        // Already open — close it and deactivate
        existing.remove();
        delete _activeSizes[key];
        btn.style.background = 'var(--bg)'; btn.style.borderColor = 'var(--border)'; btn.style.color = 'var(--gray)';
    }} else {{
        // Open a stock input for this size
        _activeSizes[key] = true;
        btn.style.background = 'rgba(232,184,75,0.18)'; btn.style.borderColor = 'var(--gold)'; btn.style.color = 'var(--gold)';
        var row = document.createElement('div');
        row.id = 'sizeRow_' + variant + '_' + size;
        row.style.cssText = 'display:flex;align-items:center;gap:10px;padding:8px 12px;background:rgba(232,184,75,0.06);border:1px solid rgba(232,184,75,0.2);border-radius:8px;margin-bottom:6px;animation:fadeIn 0.15s ease;';
        var inp = document.createElement('input');
        inp.type = 'number';
        inp.name = 'size_stock_' + variant + '_' + size;
        inp.min = '0';
        inp.value = '0';
        inp.style.cssText = 'padding:6px 10px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--white);font-size:13px;width:90px;outline:none;';
        inp.addEventListener('focus', function() {{ this.style.borderColor = 'var(--gold)'; }});
        inp.addEventListener('blur',  function() {{ this.style.borderColor = 'var(--border)'; }});
        inp.addEventListener('input', function() {{ updateSizeTotal(variant); }});
        var lbl = document.createElement('span');
        lbl.style.cssText = 'font-size:13px;font-weight:700;color:var(--gold);min-width:36px;';
        lbl.textContent = size;
        var units = document.createElement('span');
        units.style.cssText = 'font-size:11px;color:var(--gray);';
        units.textContent = 'units';
        row.appendChild(lbl);
        row.appendChild(inp);
        row.appendChild(units);
        cont.appendChild(row);
        inp.focus();
        updateSizeTotal(variant);
    }}
}}
function updateSizeTotal(variant) {{
    var total = 0;
    var cont = document.getElementById('sizeInputs_' + variant);
    if (cont) {{
        cont.querySelectorAll('input[type=number]').forEach(function(i) {{
            total += parseInt(i.value) || 0;
        }});
    }}
    var stockField = document.querySelector('#vrow' + variant + ' input[name="stock_' + variant + '"]');
    if (stockField) stockField.value = total;
}}
</script>

<!-- EDIT MODAL -->
<div class="modal-overlay" id="editModal">
<div class="modal">
  <h3>Edit Product</h3>
  <form method="POST" id="editForm" action="">
    <div class="form-row">
      <div class="form-group"><label class="form-label">Name</label><input name="name" id="edit-name" class="form-input" required></div>
      <div class="form-group"><label class="form-label" id="editPriceLbl">Price</label><input name="price" id="edit-price" type="number" step="0.01" class="form-input" placeholder="Enter price"></div>
    </div>
    <div class="form-row">
      <div class="form-group"><label class="form-label">Category</label>
        <select name="category" id="edit-cat" class="form-input"><option>Men</option><option>Women</option><option>Kids</option></select></div>
      <div class="form-group"><label class="form-label">Type</label><input name="type" id="edit-type" class="form-input"></div>
    </div>
    <div class="form-row">
      <div class="form-group"><label class="form-label">Stock</label><input name="stock" id="edit-stock" type="number" class="form-input"></div>
    </div>
    <div class="form-group"><label class="form-label">Description</label><textarea name="description" id="edit-desc" class="form-input" rows="2"></textarea></div>
    <div style="display:flex;gap:10px;margin-top:8px;">
      <button type="submit" class="btn btn-gold" style="flex:1;">Save Changes</button>
      <button type="button" class="btn btn-ghost" onclick="closeModal('editModal')">Cancel</button>
    </div>
  </form>
</div></div>

<script>
function saveProd(field, id) {{
    const val = document.getElementById('inp-'+field+'-'+id).value;
    const body = field==='price' ? {{price:parseFloat(val)}} : {{stock:parseInt(val)}};
    fetch('/admin-panel/products/'+id+'/edit',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}})
    .then(r=>r.json()).then(d=>{{
        if(d.success){{
            const disp = document.getElementById('disp-'+field+'-'+id);
            disp.textContent = d.display || val;
            cancelInline(field,id);
            showToast('✅ Updated!');
        }}
    }});
}}
function openEditModal(id, name, price, stock, desc, cat, type) {{
    document.getElementById('editForm').action = '/admin-panel/products/'+id+'/update';
    document.getElementById('edit-name').value = name;
    document.getElementById('edit-price').value = price;
    document.getElementById('edit-stock').value = stock;
    document.getElementById('edit-desc').value = desc;
    document.getElementById('edit-cat').value = cat;
    document.getElementById('edit-type').value = type;
    openModal('editModal');
}}
</script>'''
    return page(content, 'products', 'Products')

@app.route('/admin-panel/products/check-name')
@admin_required
def admin_check_product_name():
    name = request.args.get('name','').strip()
    if not name:
        return jsonify({'exists': False, 'variants': []})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT id, name, description, price, category, type, stock FROM products WHERE LOWER(name)=LOWER(?)', (name,))
    rows = c.fetchall()
    conn.close()
    variants = [{'id':r[0],'name':r[1],'description':r[2],'price':r[3],'category':r[4],'type':r[5],'stock':r[6]} for r in rows]
    return jsonify({'exists': len(rows) > 0, 'count': len(rows), 'variants': variants})

@app.route('/admin-panel/products/add', methods=['POST'])
@admin_required
def admin_add_product():
    return redirect(url_for('admin_products'))

@app.route('/admin-panel/products/add-multi', methods=['POST'])
@admin_required
def admin_add_product_multi():
    import base64
    RATES_MAP = {'USD':1,'NGN':1600,'GBP':0.79,'EUR':0.92,'GHS':15.5}
    cur = session.get('currency', 'USD')
    rate = RATES_MAP.get(cur, 1)
    name     = request.form.get('name','').strip()
    category = request.form.get('category','Men')
    ptype    = request.form.get('type','General')
    count    = int(request.form.get('variant_count', 1))
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    now = datetime.now().strftime('%Y-%m-%d')
    for i in range(1, count + 1):
        price_in = float(request.form.get(f'price_{i}', 0) or 0)
        usd_price = price_in / rate
        stock = int(request.form.get(f'stock_{i}', 10) or 10)
        desc  = request.form.get(f'desc_{i}', '')
        img_file = request.files.get(f'image_{i}')
        image_data = ''
        if img_file and img_file.filename:
            image_data = base64.b64encode(img_file.read()).decode('utf-8')
        if usd_price > 0:
            c.execute('INSERT INTO products (name,description,price,category,type,image,stock,created_at) VALUES (?,?,?,?,?,?,?,?)',
                (name, desc, usd_price, category, ptype, image_data, stock, now))
            # Save per-size stock entries
            new_id = c.lastrowid if hasattr(c, 'lastrowid') else None
            if new_id is None:
                try:
                    c.execute('SELECT id FROM products WHERE name=? AND description=? AND created_at=? ORDER BY id DESC LIMIT 1', (name, desc, now))
                    row_id = c.fetchone()
                    new_id = row_id[0] if row_id else None
                except: pass
            if new_id:
                ALL_SIZES_ORDER = ['XS','S','M','L','XL','XXL']
                total_size_stock = 0
                for sz in ALL_SIZES_ORDER:
                    field_name = f'size_stock_{i}_{sz}'
                    sz_val = request.form.get(field_name)
                    if sz_val is not None:
                        sz_qty = int(sz_val or 0)
                        if sz_qty > 0:
                            try:
                                c.execute('INSERT INTO product_size_stock (product_id, size, stock) VALUES (?,?,?) ON CONFLICT(product_id,size) DO UPDATE SET stock=excluded.stock',
                                    (new_id, sz, sz_qty))
                            except:
                                try:
                                    c.execute('INSERT OR REPLACE INTO product_size_stock (product_id, size, stock) VALUES (?,?,?)', (new_id, sz, sz_qty))
                                except: pass
                            total_size_stock += sz_qty
                # If sizes were set, update the product's total stock to the sum of sizes
                if total_size_stock > 0:
                    c.execute('UPDATE products SET stock=? WHERE id=?', (total_size_stock, new_id))
    conn.commit(); conn.close()
    return redirect(url_for('admin_products'))

@app.route('/admin-panel/products/<int:pid>/edit', methods=['POST'])
@admin_required
def admin_edit_product_api(pid):
    data = request.get_json()
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    if 'price' in data:
        c.execute('UPDATE products SET price=? WHERE id=?', (float(data['price']), pid))
        conn.commit(); conn.close()
        return jsonify({'success':True, 'display': fmt(float(data['price']))})
    if 'stock' in data:
        val = int(data['stock'])
        c.execute('UPDATE products SET stock=? WHERE id=?', (val, pid))
        conn.commit(); conn.close()
        return jsonify({'success':True, 'display': str(val)+(' ⚠️' if val<=5 else '')})
    conn.close()
    return jsonify({'success':False})

@app.route('/admin-panel/products/<int:pid>/update', methods=['POST'])
@admin_required
def admin_update_product(pid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    RATES_MAP2 = {'USD':1,'NGN':1600,'GBP':0.79,'EUR':0.92,'GHS':15.5}
    cur2 = session.get('currency', 'USD')
    rate2 = RATES_MAP2.get(cur2, 1)
    entered2 = float(request.form.get('price', 0))
    usd_price2 = entered2 / rate2
    c.execute('UPDATE products SET name=?,description=?,price=?,category=?,type=?,stock=? WHERE id=?',
        (request.form['name'], request.form.get('description',''), usd_price2,
         request.form.get('category','Men'), request.form.get('type','General'),
         int(request.form.get('stock',0)), pid))
    conn.commit(); conn.close()
    return redirect(url_for('admin_products'))


@app.route('/admin-panel/products/bulk-delete', methods=['POST'])
@admin_required
def admin_bulk_delete_products():
    data = request.get_json()
    ids = data.get('ids', [])
    if not ids:
        return jsonify({'success': False, 'message': 'No IDs provided'})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    placeholders = ','.join('?' * len(ids))
    c.execute(f'DELETE FROM products WHERE id IN ({placeholders})', ids)
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'deleted': len(ids)})

@app.route('/admin-panel/products/<int:pid>/delete')
@admin_required
def admin_delete_product(pid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT name FROM products WHERE id=?', (pid,))
    row = c.fetchone()
    pname = row[0] if row else f'#{pid}'
    c.execute('DELETE FROM products WHERE id=?', (pid,))
    try:
        c.execute('INSERT INTO admin_records (action, target, detail) VALUES (?,?,?)',
                  ('delete', f'Product #{pid}', f'Deleted product: {pname}'))
    except: pass
    conn.commit(); conn.close()
    return redirect(url_for('admin_products'))

# ─────────────────────────────────────────
# ORDERS
# ─────────────────────────────────────────
@app.route('/admin-panel/orders')
@admin_required
def admin_orders():
    status_filter = request.args.get('status','')
    q = request.args.get('q','')
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Ensure cancelled_by column exists
    try:
        c.execute('ALTER TABLE orders ADD COLUMN cancelled_by TEXT DEFAULT ""')
        conn.commit()
    except: pass
    try:
        if status_filter:
            c.execute('SELECT id,user_email,items,total,status,created_at,payment_method,cancelled_by FROM orders WHERE status=? ORDER BY id DESC', (status_filter,))
        elif q:
            c.execute('SELECT id,user_email,items,total,status,created_at,payment_method,cancelled_by FROM orders WHERE user_email LIKE ? ORDER BY id DESC', (f'%{q}%',))
        else:
            c.execute('SELECT id,user_email,items,total,status,created_at,payment_method,cancelled_by FROM orders ORDER BY id DESC')
    except:
        if status_filter:
            c.execute('SELECT id,user_email,items,total,status,created_at FROM orders WHERE status=? ORDER BY id DESC', (status_filter,))
        elif q:
            c.execute('SELECT id,user_email,items,total,status,created_at FROM orders WHERE user_email LIKE ? ORDER BY id DESC', (f'%{q}%',))
        else:
            c.execute('SELECT id,user_email,items,total,status,created_at FROM orders ORDER BY id DESC')
    rows = c.fetchall()
    conn.close()

    STATUS_OPTIONS = ['confirmed','processing','shipped','delivered','cancelled']

    def parse_items(items_json):
        try:
            items = json.loads(items_json)
            if isinstance(items, str): items = json.loads(items)
            parts = []
            for i in items:
                label = i.get('name','?')
                if i.get('size'): label += f" [{i['size']}]"
                if i.get('desc'): label += f" ({i['desc']})"
                label += f" x{i.get('qty',1)}"
                parts.append(label)
            return ', '.join(parts)
        except: return items_json[:60]

    # Build per-user order number (order #1, #2, #3 for each user)
    user_order_counts = {}
    user_order_nums = {}
    for r in sorted(rows, key=lambda x: x[0]):
        email = r[1]
        user_order_counts[email] = user_order_counts.get(email, 0) + 1
        user_order_nums[r[0]] = user_order_counts[email]

    rows_html = ''.join(f'''<tr>
        <td><a href="/admin-panel/orders/{r[0]}" style="color:var(--gold);font-family:'DM Mono',monospace;font-size:12px">#{r[0]}</a></td>
        <td style="font-size:12px;color:var(--gray)">{r[1]}<div style="font-size:10px;color:var(--gold);margin-top:2px;">Order #{user_order_nums[r[0]]} for this customer</div></td>
        <td style="font-size:11px;color:var(--gray);max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{parse_items(r[2])}</td>
        <td style="font-weight:700;color:var(--gold)">{fmt(r[3])}</td>
        <td>
          {"" if (r[7] if len(r)>7 else '') == 'customer' else f"""<form method="POST" action="/admin-panel/orders/{r[0]}/status" style="display:flex;gap:6px;align-items:center;">
            <select name="status" class="form-input" style="width:130px;padding:5px 8px;font-size:12px;">
              {''.join(f'<option value="{s}" {"selected" if r[4]==s else ""}>{s}</option>' for s in STATUS_OPTIONS)}
            </select>
            <button type="submit" class="btn btn-green" style="padding:5px 10px;font-size:11px;">Update</button>
          </form>"""}
          {f'<div style="display:inline-flex;align-items:center;gap:6px;background:rgba(255,71,87,0.1);border:1px solid rgba(255,71,87,0.25);border-radius:8px;padding:6px 12px;"><span style="font-size:14px;">👤</span><div><div style="font-size:11px;font-weight:700;color:var(--red);">Cancelled by user</div><div style="font-size:10px;color:var(--gray);">Status locked</div></div></div>' if (r[7] if len(r)>7 else '') == "customer" else ""}
        </td>
        <td style="font-size:11px;color:var(--gray)">{r[5] if len(r)>5 else ''}</td>
        <td style="font-size:11px;color:var(--gray)">{(lambda p: 
    '🏦 Bank Transfer'    if p in ('Bank Transfer','bank','bank transfer') else
    '🅿️ PayPal'           if p in ('PayPal','paypal') else
    '📱 USSD'             if p in ('USSD','ussd') else
    '₿ Crypto'            if p in ('Crypto','crypto') else
    '💵 Cash on Delivery' if p in ('Cash on Delivery','cash','cash on delivery') else
    '💳 ' + (p or 'Card')
)((r[6] if len(r)>6 else '') or 'Card')}</td>
    </tr>''' for r in rows)

    stat_counts = {}
    for s in STATUS_OPTIONS:
        conn2 = sqlite3.connect(STORE_DB)
        c2 = conn2.cursor()
        c2.execute('SELECT COUNT(*) FROM orders WHERE status=?', (s,))
        stat_counts[s] = c2.fetchone()[0]
        conn2.close()

    filter_tabs = ''

    content = f'''
<div class="page-header">
  <div class="page-title">Orders <span>({len(rows)})</span></div>
  <a href="/admin-panel/orders/export" class="btn btn-gold" style="display:flex;align-items:center;gap:6px;">📥 Export to CSV</a>
</div>
<div class="tabs">
  <a href="/admin-panel/orders" class="tab {"active" if not status_filter else ""}">All ({sum(stat_counts.values())})</a>
  {filter_tabs}
</div>
<div class="card" style="padding:16px 20px;margin-bottom:20px;">
  <form method="GET" style="display:flex;gap:10px;">
    <input name="q" value="{q}" placeholder="🔍 Search by email..." class="search-input">
    <button type="submit" class="btn btn-gold">Search</button>
    <a href="/admin-panel/orders" class="btn btn-ghost">Clear</a>
  </form>
</div>
<div class="card">
  <table><thead><tr><th>#</th><th>Customer</th><th>Items</th><th>Total</th><th>Status</th><th>Date</th><th>Payment</th></tr></thead>
  <tbody>{rows_html}</tbody></table>
</div>'''
    return page(content, 'orders', 'Orders')


# ─────────────────────────────────────────
# EXPORT ORDERS TO EXCEL
# ─────────────────────────────────────────
@app.route('/admin-panel/orders/export')
@admin_required
def export_orders_excel():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT id,user_email,items,total,status,created_at,payment_method FROM orders ORDER BY id DESC')
    except:
        c.execute('SELECT id,user_email,items,total,status,created_at FROM orders ORDER BY id DESC')
    rows = c.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Order #', 'Customer Email', 'Items', 'Total (USD)', 'Status', 'Date', 'Payment'])
    for r in rows:
        try:
            items_list = json.loads(r[2])
            if isinstance(items_list, str): items_list = json.loads(items_list)
            items_str = ', '.join(
                i.get('name','?') +
                (f" [Size:{i['size']}]" if i.get('size') else '') +
                (f" ({i['desc']})" if i.get('desc') else '') +
                f" x{i.get('qty',1)}"
                for i in items_list
            )
        except:
            items_str = str(r[2])[:100]
        pm = (r[6] if len(r) > 6 else '') or 'Card'
        writer.writerow([r[0], r[1], items_str, round(r[3], 2), r[4], r[5], pm])

    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = f'attachment; filename=elite_orders_{datetime.now().strftime("%Y%m%d")}.csv'
    return response


@app.route('/admin-panel/orders/<int:oid>')
@admin_required
def admin_order_detail(oid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Ensure cancelled_by column exists
    try:
        c.execute('ALTER TABLE orders ADD COLUMN cancelled_by TEXT DEFAULT ""')
        conn.commit()
    except: pass
    try:
        c.execute('ALTER TABLE orders ADD COLUMN payment_detail TEXT DEFAULT ""')
        conn.commit()
    except: pass
    try:
        c.execute('SELECT id,user_email,items,total,status,created_at,payment_method,cancelled_by,payment_detail FROM orders WHERE id=?', (oid,))
    except:
        try:
            c.execute('SELECT id,user_email,items,total,status,created_at,payment_method,cancelled_by FROM orders WHERE id=?', (oid,))
        except:
            c.execute('SELECT id,user_email,items,total,status,created_at FROM orders WHERE id=?', (oid,))
    r = c.fetchone()
    conn.close()
    if not r: return redirect(url_for('admin_orders'))
    cancelled_by = r[7] if len(r) > 7 else ''
    payment_detail = r[8] if len(r) > 8 else ''
    try:
        items = json.loads(r[2])
        if isinstance(items, str): items = json.loads(items)
    except: items = []
    # Calculate which order number this is for this customer
    conn2 = sqlite3.connect(STORE_DB)
    c2 = conn2.cursor()
    c2.execute('SELECT COUNT(*) FROM orders WHERE user_email=? AND id<=?', (r[1], r[0]))
    user_order_num = c2.fetchone()[0]
    conn2.close()
    def item_row(i):
        size = i.get('size','')
        desc = i.get('desc','')
        meta = ' · '.join(filter(None, [f'Size: {size}' if size else '', desc]))
        meta_html = f'<div style="font-size:11px;color:var(--gray);margin-top:3px;">{meta}</div>' if meta else ''
        return f'<tr><td><strong>{i.get("name","?")}</strong>{meta_html}</td><td>{i.get("qty",1)}</td><td>{fmt(i.get("price",0))}</td><td>{fmt(i.get("price",0)*i.get("qty",1))}</td></tr>'
    items_html = ''.join(item_row(i) for i in items)
    STATUS_OPTIONS = ['confirmed','processing','shipped','delivered','cancelled']

    # Status panel: locked if cancelled by user — with delete button
    if cancelled_by == 'customer':
        status_panel = f'''
<div class="card" style="padding:24px;">
  <div class="card-title" style="margin-bottom:16px;">Update Status</div>
  <div style="display:flex;flex-direction:column;align-items:center;gap:10px;padding:20px;background:rgba(255,71,87,0.06);border:1.5px solid rgba(255,71,87,0.2);border-radius:10px;margin-bottom:16px;">
    <span style="font-size:32px;">🔒</span>
    <div style="font-weight:700;color:var(--red);font-size:14px;">Cancelled by User</div>
    <div style="font-size:12px;color:var(--gray);text-align:center;line-height:1.6;">This order was cancelled by the customer.<br>Status cannot be changed.</div>
  </div>
  <form method="POST" action="/admin-panel/orders/{r[0]}/delete"
        onsubmit="return confirm('Delete Order #{r[0]}? The customer will be notified. This cannot be undone.')">
    <button type="submit" style="width:100%;padding:12px;background:rgba(255,71,87,0.12);color:var(--red);border:1.5px solid rgba(255,71,87,0.35);border-radius:8px;font-family:inherit;font-size:13px;font-weight:700;cursor:pointer;letter-spacing:0.3px;"
      onmouseover="this.style.background='rgba(255,71,87,0.25)'" onmouseout="this.style.background='rgba(255,71,87,0.12)'">
      🗑 Delete This Order
    </button>
  </form>
</div>'''
    else:
        status_panel = f'''
<div class="card" style="padding:24px;">
  <div class="card-title" style="margin-bottom:16px;">Update Status</div>
  <form method="POST" action="/admin-panel/orders/{r[0]}/status">
    <select name="status" class="form-input" style="margin-bottom:12px;">
      {''.join(f'<option value="{s}" {"selected" if r[4]==s else ""}>{s}</option>' for s in STATUS_OPTIONS)}
    </select>
    <button type="submit" class="btn btn-gold" style="width:100%;">Update Status</button>
  </form>
</div>'''

    content = f'''
<div class="page-header">
  <div class="page-title">Order <span>#{r[0]}</span></div>
  <a href="/admin-panel/orders" class="btn btn-ghost">← Back to Orders</a>
</div>
<div style="display:grid;grid-template-columns:1fr 1fr;gap:20px;">
<div class="card" style="padding:24px;">
  <div class="card-title" style="margin-bottom:16px;">Order Info</div>
  <table>
    <tr><td style="color:var(--gray);font-size:12px;padding:8px 0">Customer</td><td style="font-size:13px">{r[1]}<br><span style="font-size:11px;color:var(--gold);">Their Order #{user_order_num}</span></td></tr>
    <tr><td style="color:var(--gray);font-size:12px;padding:8px 0">Total</td><td style="font-weight:700;color:var(--gold)">{fmt(r[3])}</td></tr>
    <tr><td style="color:var(--gray);font-size:12px;padding:8px 0">Status</td><td><span class="badge badge-{r[4]}">{r[4]}</span>{f'<span style="font-size:11px;color:var(--red);font-weight:600;margin-left:8px;">👤 by user</span>' if cancelled_by == "customer" else ""}</td></tr>
    <tr><td style="color:var(--gray);font-size:12px;padding:8px 0">Date</td><td style="font-size:12px">{r[5] if len(r)>5 else 'N/A'}</td></tr>
    <tr><td style="color:var(--gray);font-size:12px;padding:8px 0">Payment</td><td style="font-size:12px;font-weight:600">{(lambda p: 
    '🏦 Bank Transfer'    if p in ('Bank Transfer','bank','bank transfer') else
    '🅿️ PayPal'           if p in ('PayPal','paypal') else
    '📱 USSD'             if p in ('USSD','ussd') else
    '₿ Crypto'            if p in ('Crypto','crypto') else
    '💵 Cash on Delivery' if p in ('Cash on Delivery','cash','cash on delivery') else
    '💳 ' + (p or 'Card')
)((r[6] if len(r)>6 else '') or 'Card')}{f'<br><span style="font-size:11px;color:var(--gray);font-weight:400;margin-top:3px;display:block;">{payment_detail}</span>' if payment_detail else ''}</td></tr>
  </table>
</div>
{status_panel}
</div>
<div class="card" style="margin-top:0;">
  <div class="card-header"><div class="card-title">Items Ordered</div></div>
  <table><thead><tr><th>Product</th><th>Qty</th><th>Unit Price</th><th>Subtotal</th></tr></thead>
  <tbody>{items_html}</tbody></table>
</div>'''
    return page(content, 'orders', f'Order #{oid}')

@app.route('/admin-panel/orders/<int:oid>/status', methods=['POST'])
@admin_required
def admin_update_order_status(oid):
    status = request.form.get('status')
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    # Block if cancelled by user
    try:
        c.execute('SELECT cancelled_by FROM orders WHERE id=?', (oid,))
        row = c.fetchone()
        if row and row[0] == 'customer':
            conn.close()
            return redirect(request.referrer or url_for('admin_orders'))
    except: pass
    c.execute('UPDATE orders SET status=? WHERE id=?', (status, oid))
    conn.commit(); conn.close()
    return redirect(request.referrer or url_for('admin_orders'))


@app.route('/admin-panel/orders/<int:oid>/delete', methods=['POST'])
@admin_required
def admin_delete_order(oid):
    """Delete a cancelled-by-user order and notify the customer."""
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT user_email, total, cancelled_by FROM orders WHERE id=?', (oid,))
        row = c.fetchone()
    except:
        row = None
    if not row:
        conn.close()
        flash('Order not found.', 'error')
        return redirect(url_for('admin_orders'))
    user_email = row[0]
    total = row[1]
    cancelled_by = row[2] if len(row) > 2 else ''
    if cancelled_by != 'customer':
        conn.close()
        flash('Only orders cancelled by the customer can be deleted.', 'error')
        return redirect(url_for('admin_order_detail', oid=oid))
    # Push in-app notification to the customer
    try:
        c.execute(
            'INSERT INTO notifications (user_email, type, title, message, is_read, created_at) VALUES (?,?,?,?,0,?)',
            (user_email, 'order',
             f'Order #{oid} has been deleted',
             f'Your cancelled Order #{oid} has been removed from our system by the store admin. '
             f'We\'re sorry for any inconvenience. Feel free to shop again anytime!',
             datetime.now().strftime('%Y-%m-%d %H:%M'))
        )
        conn.commit()
    except Exception as e:
        print(f'Notification error: {e}')
    # Delete the order
    c.execute('DELETE FROM orders WHERE id=?', (oid,))
    conn.commit()
    # Log to records
    try:
        c.execute('INSERT INTO admin_records (action, target, detail) VALUES (?,?,?)',
                  ('delete', f'Order #{oid}', f'Deleted cancelled order #{oid} (cancelled by customer)'))
        conn.commit()
    except: pass
    conn.close()
    flash(f'Order #{oid} deleted. Customer has been notified.', 'success')
    return redirect(url_for('admin_orders'))
# ─────────────────────────────────────────
@app.route('/admin-panel/users')
@admin_required
def admin_users():
    q = request.args.get('q','')
    conn_u = sqlite3.connect(USERS_DB)
    cu = conn_u.cursor()
    if q:
        cu.execute('SELECT id,name,email,verified,registered_at FROM users WHERE name LIKE ? OR email LIKE ? ORDER BY id DESC', (f'%{q}%',f'%{q}%'))
    else:
        cu.execute('SELECT id,name,email,verified,registered_at FROM users ORDER BY id DESC')
    users = cu.fetchall()
    conn_u.close()

    def user_stats(email):
        conn_s = sqlite3.connect(STORE_DB)
        cs = conn_s.cursor()
        cs.execute('SELECT COUNT(*),COALESCE(SUM(total),0) FROM orders WHERE user_email=?', (email,))
        r = cs.fetchone(); conn_s.close()
        return r[0], r[1]

    rows_html = ''.join(f'''<tr>
        <td style="font-family:'DM Mono',monospace;color:var(--gray);font-size:11px">#{u[0]}</td>
        <td><strong>{u[1]}</strong></td>
        <td style="color:var(--gray);font-size:12px">{u[2]}</td>
        <td><span class="badge badge-{'verified' if u[3] else 'unverified'}">{'✓ Verified' if u[3] else '✗ Unverified'}</span></td>
        <td style="font-size:12px">{user_stats(u[2])[0]} orders</td>
        <td style="font-weight:600;color:var(--gold)">{fmt(user_stats(u[2])[1])}</td>
        <td style="font-size:11px;color:var(--gray)">{u[4] or 'N/A'}</td>
        <td>
          {'<button class="btn btn-green" style="font-size:11px;padding:5px 10px;margin-right:4px;" onclick="verifyUser(\''+u[2]+'\')">Verify</button>' if not u[3] else ''}
          <button class="btn btn-danger" style="font-size:11px;padding:5px 10px;" onclick="confirmDelete('Delete user {u[1]}? This cannot be undone.','/admin-panel/users/{u[2]}/delete')">Delete</button>
        </td>
    </tr>''' for u in users)

    content = f'''
<div class="page-header">
  <div class="page-title">Users <span>({len(users)})</span></div>
</div>
<div class="card" style="padding:16px 20px;margin-bottom:20px;">
  <form method="GET" style="display:flex;gap:10px;">
    <input name="q" value="{q}" placeholder="🔍 Search by name or email..." class="search-input" style="flex:1;">
    <button type="submit" class="btn btn-gold">Search</button>
    <a href="/admin-panel/users" class="btn btn-ghost">Clear</a>
  </form>
</div>
<div class="card">
  <table><thead><tr><th>ID</th><th>Name</th><th>Email</th><th>Status</th><th>Orders</th><th>Spent</th><th>Registered</th><th>Actions</th></tr></thead>
  <tbody>{rows_html}</tbody></table>
</div>
<script>
function verifyUser(email) {{
    if(!confirm('Manually verify this user?')) return;
    fetch('/admin-panel/users/verify', {{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{email:email}})}})
    .then(r=>r.json()).then(d=>{{ if(d.success) {{ showToast('✅ User verified!'); setTimeout(()=>location.reload(),1000); }} }});
}}
</script>'''
    return page(content, 'users', 'Users')

@app.route('/admin-panel/users/<email>/delete')
@admin_required
def admin_delete_user(email):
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
    return redirect(url_for('admin_users'))

@app.route('/admin-panel/users/verify', methods=['POST'])
@admin_required
def admin_verify_user():
    email = request.get_json().get('email')
    conn = sqlite3.connect(USERS_DB)
    c = conn.cursor()
    c.execute('UPDATE users SET verified=1,verification_code=NULL WHERE email=?', (email,))
    conn.commit(); conn.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────
# REVIEWS
# ─────────────────────────────────────────
@app.route('/admin-panel/reviews')
@admin_required
def admin_reviews():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('''SELECT r.id, p.name, r.user_email, r.rating, r.comment, r.created_at
                 FROM reviews r LEFT JOIN products p ON r.product_id=p.id
                 ORDER BY r.id DESC''')
    reviews = c.fetchall()
    conn.close()

    stars = lambda n: '★'*n + '☆'*(5-n)
    rows_html = ''.join(f'''<tr id="prow-{r[0]}">
        <td style="padding:8px;"><input type="checkbox" class="prod-chk" value="{r[0]}" onchange="updateBulkBar()" style="width:16px;height:16px;accent-color:var(--gold);cursor:pointer;"></td>
        <td style="font-family:'DM Mono',monospace;color:var(--gray);font-size:11px">#{r[0]}</td>
        <td style="font-size:13px;font-weight:500">{r[1] or 'Unknown'}</td>
        <td style="font-size:12px;color:var(--gray)">{r[2]}</td>
        <td style="color:#f59e0b;letter-spacing:1px">{stars(r[3])}</td>
        <td style="font-size:12px;max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{r[4] or '—'}</td>
        <td style="font-size:11px;color:var(--gray)">{r[5]}</td>
        <td><button class="btn btn-danger" style="font-size:11px;padding:5px 10px;" onclick="confirmDelete('Delete this review?','/admin-panel/reviews/{r[0]}/delete')">Delete</button></td>
    </tr>''' for r in reviews)

    content = f'''
<div class="page-header">
  <div class="page-title">Reviews <span>({len(reviews)})</span></div>
</div>
<div class="card">
  <table><thead><tr><th>ID</th><th>Product</th><th>User</th><th>Rating</th><th>Comment</th><th>Date</th><th>Action</th></tr></thead>
  <tbody>{rows_html if rows_html else '<tr><td colspan="7" style="text-align:center;color:var(--gray);padding:40px">No reviews yet</td></tr>'}</tbody></table>
</div>'''
    return page(content, 'reviews', 'Reviews')

@app.route('/admin-panel/reviews/<int:rid>/delete')
@admin_required
def admin_delete_review(rid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('DELETE FROM reviews WHERE id=?', (rid,))
    conn.commit(); conn.close()
    return redirect(url_for('admin_reviews'))

# ─────────────────────────────────────────
# SIZE STOCKS FETCH API (for restock modal dropdown)
# ─────────────────────────────────────────
@app.route('/admin-panel/products/<int:pid>/size-stocks', methods=['GET'])
@admin_required
def admin_get_size_stocks(pid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('SELECT size, stock FROM product_size_stock WHERE product_id=?', (pid,))
    rows = c.fetchall()
    # Also get the product's total stock from products table
    c.execute('SELECT stock FROM products WHERE id=?', (pid,))
    prod_row = c.fetchone()
    product_stock = prod_row[0] if prod_row else 0
    conn.close()
    sizes = {r[0]: r[1] for r in rows}
    # If no size rows exist OR all sizes are 0, but product has stock,
    # distribute that stock evenly across all sizes so the modal shows real numbers
    ALL_SIZES = ['XS', 'S', 'M', 'L', 'XL', 'XXL']
    total_in_sizes = sum(sizes.values()) if sizes else 0
    if total_in_sizes == 0 and product_stock > 0:
        per_size = product_stock // len(ALL_SIZES)
        remainder = product_stock % len(ALL_SIZES)
        # Seed the DB so restock adds on top of real values, not 0
        conn2 = sqlite3.connect(STORE_DB)
        c2 = conn2.cursor()
        for i, sz in enumerate(ALL_SIZES):
            sz_stock = per_size + (1 if i < remainder else 0)
            sizes[sz] = sz_stock
            try:
                c2.execute('INSERT INTO product_size_stock (product_id, size, stock) VALUES (?,?,?)',
                           (pid, sz, sz_stock))
            except:
                c2.execute('UPDATE product_size_stock SET stock=? WHERE product_id=? AND size=?',
                           (sz_stock, pid, sz))
        conn2.commit()
        conn2.close()
    return jsonify({'success': True, 'sizes': sizes})

# SIZE RESTOCK API
# ─────────────────────────────────────────
@app.route('/admin-panel/products/<int:pid>/restock-size', methods=['POST'])
@admin_required
def admin_restock_size(pid):
    data = request.get_json()
    size = data.get('size')
    stock = int(data.get('stock', 0))
    if not size:
        return jsonify({'success': False, 'error': 'No size provided'})
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        # Get current stock for this size and ADD to it
        c.execute('SELECT stock FROM product_size_stock WHERE product_id=? AND size=?', (pid, size))
        row = c.fetchone()
        current = row[0] if row else 0
        new_stock = current + stock
        if row:
            # Row exists — just update it (works on both SQLite and PostgreSQL)
            c.execute('UPDATE product_size_stock SET stock=? WHERE product_id=? AND size=?',
                      (new_stock, pid, size))
        else:
            # Row doesn't exist — insert fresh
            c.execute('INSERT INTO product_size_stock (product_id, size, stock) VALUES (?,?,?)',
                      (pid, size, new_stock))
    except Exception as e:
        conn.close()
        return jsonify({'success': False, 'error': str(e)})
    # Recalculate total product stock as sum of all sizes
    c.execute('SELECT SUM(stock) FROM product_size_stock WHERE product_id=?', (pid,))
    total = c.fetchone()[0] or 0
    c.execute('UPDATE products SET stock=? WHERE id=?', (total, pid))
    # Log to records
    c.execute('SELECT name, description FROM products WHERE id=?', (pid,))
    prow = c.fetchone() or ['Unknown', '']
    pname = prow[0]
    pdesc = prow[1] or ''
    try:
        c.execute('INSERT INTO admin_records (action, target, detail) VALUES (?,?,?)',
                  ('restock', f'Product #{pid}', f'Restocked {pname}{(" — " + pdesc) if pdesc else ""} — Size {size}: added {stock} units (now {new_stock})'))
    except: pass
    conn.commit()
    conn.close()
    # Push "Back in Stock" notification to all users
    try:
        uconn = sqlite3.connect(USERS_DB)
        uc = uconn.cursor()
        uc.execute('SELECT email FROM users')
        emails = [r[0] for r in uc.fetchall()]
        uconn.close()
        nconn = sqlite3.connect(STORE_DB)
        nc = nconn.cursor()
        from datetime import datetime as _dt
        now = _dt.now().strftime('%Y-%m-%d %H:%M')
        for email in emails:
            nc.execute("INSERT INTO notifications (user_email, type, title, message, created_at) VALUES (?,?,?,?,?)",
                       (email, 'stock', f'📦 Back in Stock — {pname}',
                        f'{pname}{(" — " + pdesc) if pdesc else ""} (Size {size}) has been restocked with {stock} units. Grab yours before it sells out!', now))
        nconn.commit()
        nconn.close()
    except Exception as e:
        print(f'Restock notification error: {e}')
    return jsonify({'success': True, 'stock': new_stock, 'total': total, 'new_stock': new_stock})

# ─────────────────────────────────────────
# ADMIN NOTIFICATIONS
# ─────────────────────────────────────────
@app.route('/admin-panel/notifications')
@admin_required
def admin_get_notifications():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT id, type, title, message, is_read, created_at FROM admin_notifications ORDER BY id DESC LIMIT 50')
        rows = c.fetchall()
    except:
        rows = []
    conn.close()
    notifs = [{'id': r[0], 'type': r[1], 'title': r[2], 'message': r[3], 'is_read': r[4], 'created_at': r[5]} for r in rows]
    return jsonify({'notifications': notifs})

@app.route('/admin-panel/notifications/count')
@admin_required
def admin_notif_count():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT COUNT(*) FROM admin_notifications WHERE is_read=0')
        count = c.fetchone()[0]
    except:
        count = 0
    conn.close()
    return jsonify({'count': count})

@app.route('/admin-panel/notifications/mark-read', methods=['POST'])
@admin_required
def admin_notif_mark_read():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('UPDATE admin_notifications SET is_read=1')
        conn.commit()
    except: pass
    conn.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────
# RECORDS (Deletion + Action Log)
# ─────────────────────────────────────────
@app.route('/admin-panel/records')
@admin_required
def admin_records():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    try:
        c.execute('SELECT id, action, target, detail, admin_user, created_at FROM admin_records ORDER BY id DESC LIMIT 200')
        records = c.fetchall()
    except:
        records = []
    conn.close()

    ACTION_ICONS = {'delete': '🗑️', 'restock': '📦', 'update': '✏️', 'add': '➕', 'cancel': '❌'}
    rows_html = ''.join(f'''<tr>
        <td style="font-family:'DM Mono',monospace;color:var(--gray);font-size:11px">#{r[0]}</td>
        <td><span style="font-size:16px;">{ACTION_ICONS.get(r[1],'📝')}</span> <span style="font-weight:600;text-transform:capitalize;">{r[1]}</span></td>
        <td style="color:var(--gold);font-size:12px;font-weight:600;">{r[2]}</td>
        <td style="color:var(--gray);font-size:12px;">{r[3] or '—'}</td>
        <td style="font-size:11px;color:var(--gray);">{r[5]}</td>
        <td>
          <form method="POST" action="/admin-panel/records/{r[0]}/delete" style="display:inline;">
            <button type="submit" class="btn btn-danger" style="padding:3px 8px;font-size:10px;"
              onclick="return confirm('Delete this record?')">Delete</button>
          </form>
        </td>
    </tr>''' for r in records) if records else '<tr><td colspan="6" style="text-align:center;padding:40px;color:var(--gray);">📭 No records yet</td></tr>'

    content = f'''
<div class="page-header">
  <div class="page-title">🗂️ <span>Records</span></div>
  <form method="POST" action="/admin-panel/records/clear" onsubmit="return confirm('Clear all records? This cannot be undone.')">
    <button type="submit" class="btn btn-danger">🗑️ Clear All</button>
  </form>
</div>
<div class="card">
  <div class="card-header">
    <div class="card-title">Action Log</div>
    <span style="font-size:12px;color:var(--gray);">{len(records)} entries</span>
  </div>
  <table>
    <thead><tr><th>#</th><th>Action</th><th>Target</th><th>Detail</th><th>Date</th><th>Remove</th></tr></thead>
    <tbody>{rows_html}</tbody>
  </table>
</div>'''
    return page(content, 'records', 'Records')

@app.route('/admin-panel/records/<int:rid>/delete', methods=['POST'])
@admin_required
def admin_delete_record(rid):
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('DELETE FROM admin_records WHERE id=?', (rid,))
    conn.commit(); conn.close()
    return redirect(url_for('admin_records'))

@app.route('/admin-panel/records/clear', methods=['POST'])
@admin_required
def admin_clear_records():
    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()
    c.execute('DELETE FROM admin_records')
    conn.commit(); conn.close()
    return redirect(url_for('admin_records'))

# ─────────────────────────────────────────
# ANALYTICS
# ─────────────────────────────────────────
@app.route('/admin-panel/analytics')
@admin_required
def admin_analytics():
    import json as _json
    from datetime import timedelta

    conn = sqlite3.connect(STORE_DB)
    c = conn.cursor()

    # ── Monthly revenue — last 12 months ──
    monthly_labels = []
    monthly_revenue = []
    monthly_orders_data = []
    for i in range(11, -1, -1):
        # First day of each month going back
        today = datetime.now()
        month_dt = (today.replace(day=1) - timedelta(days=1) * (i * 28))
        month_str = month_dt.strftime('%Y-%m')
        label = month_dt.strftime('%b %Y')
        c.execute("SELECT COALESCE(SUM(total),0), COUNT(*) FROM orders WHERE created_at LIKE ?", (month_str + '%',))
        row = c.fetchone()
        monthly_labels.append(label)
        cur_rate = RATES.get(get_currency(), 1)
        monthly_revenue.append(round((row[0] or 0) * cur_rate, 2))
        monthly_orders_data.append(row[1] or 0)

    # ── Top 5 products by units sold ──
    # Orders store items as JSON — parse and count
    c.execute("SELECT items FROM orders WHERE status != 'cancelled'")
    all_orders = c.fetchall()
    from collections import defaultdict
    product_units = defaultdict(int)
    product_revenue = defaultdict(float)
    for (items_str,) in all_orders:
        try:
            items = _json.loads(items_str)
            if isinstance(items, list):
                for item in items:
                    name = item.get('name') or item.get('product_name') or 'Unknown'
                    qty = int(item.get('qty') or item.get('quantity') or 1)
                    price = float(item.get('price') or item.get('unit_price') or 0)
                    product_units[name] += qty
                    product_revenue[name] += price * qty
        except Exception:
            pass

    top5_sorted = sorted(product_units.items(), key=lambda x: x[1], reverse=True)[:5]
    top5_names = [x[0] for x in top5_sorted]
    top5_units = [x[1] for x in top5_sorted]
    top5_revenue = [round(product_revenue[n] * RATES.get(get_currency(), 1), 2) for n in top5_names]

    # ── Customer Lifetime Value — top 10 ──
    c.execute("""
        SELECT user_email,
               COUNT(*) as order_count,
               COALESCE(SUM(total), 0) as lifetime_value,
               MAX(created_at) as last_order
        FROM orders
        WHERE status != 'cancelled'
        GROUP BY user_email
        ORDER BY lifetime_value DESC
        LIMIT 10
    """)
    clv_rows = c.fetchall()
    cur_rate = RATES.get(get_currency(), 1)
    sym = SYMBOLS.get(get_currency(), '$')

    # ── Revenue by category (parse order items) ──
    cat_revenue = defaultdict(float)
    c.execute("SELECT id FROM products")
    all_pids = {r[0] for r in c.fetchall()}

    # Build product→category lookup
    c.execute("SELECT name, category FROM products")
    prod_cat = {}
    for r in c.fetchall():
        prod_cat[r[0].strip().lower()] = r[1]

    for (items_str,) in all_orders:
        try:
            items = _json.loads(items_str)
            if isinstance(items, list):
                for item in items:
                    name = (item.get('name') or item.get('product_name') or '').strip().lower()
                    cat = prod_cat.get(name, 'Other')
                    qty = int(item.get('qty') or item.get('quantity') or 1)
                    price = float(item.get('price') or item.get('unit_price') or 0)
                    cat_revenue[cat] += price * qty
        except Exception:
            pass

    cat_labels = list(cat_revenue.keys())
    cat_values = [round(v * cur_rate, 2) for v in cat_revenue.values()]

    # Sort by value desc
    cat_sorted = sorted(zip(cat_labels, cat_values), key=lambda x: x[1], reverse=True)[:8]
    cat_labels = [x[0] for x in cat_sorted]
    cat_values = [x[1] for x in cat_sorted]

    # ── Avg order value trend — last 12 months ──
    aov_data = []
    for rev, orders_count in zip(monthly_revenue, monthly_orders_data):
        aov_data.append(round(rev / orders_count, 2) if orders_count > 0 else 0)

    conn.close()

    # Serialize for JS
    j = lambda x: _json.dumps(x)

    # Build CLV table rows
    clv_html = ''
    for i, r in enumerate(clv_rows):
        email, order_count, ltv, last_order = r
        ltv_fmt = fmt(ltv)
        avg_order = fmt(ltv / order_count) if order_count > 0 else fmt(0)
        rank_color = ['var(--gold)', 'var(--gray)', '#cd7f32'][i] if i < 3 else 'var(--gray)'
        clv_html += f'''<tr>
            <td style="font-family:'DM Mono',monospace;color:{rank_color};font-weight:700;">#{i+1}</td>
            <td style="font-size:13px;">{email}</td>
            <td style="font-weight:700;color:var(--gold);">{ltv_fmt}</td>
            <td style="color:var(--gray);">{order_count}</td>
            <td style="color:var(--gray);">{avg_order}</td>
            <td style="font-size:11px;color:var(--gray);">{last_order or '—'}</td>
        </tr>'''
    if not clv_html:
        clv_html = '<tr><td colspan="6" style="text-align:center;padding:40px;color:var(--gray);">📭 No order data yet</td></tr>'

    content = f'''
<div class="page-header">
  <div class="page-title">📉 <span>Analytics</span></div>
  <div class="live-badge"><div class="live-dot"></div>LIVE DATA</div>
</div>

<!-- Monthly Revenue + AOV -->
<div style="display:grid;grid-template-columns:2fr 1fr;gap:20px;margin-bottom:24px;">
  <div class="card" style="padding:22px;">
    <div class="card-header" style="padding:0 0 16px;border:none;">
      <div class="card-title">📅 Monthly Revenue — Last 12 Months</div>
    </div>
    <canvas id="monthlyRevenueChart" height="140"></canvas>
  </div>
  <div class="card" style="padding:22px;">
    <div class="card-header" style="padding:0 0 16px;border:none;">
      <div class="card-title">💳 Avg Order Value</div>
    </div>
    <canvas id="aovChart" height="140"></canvas>
  </div>
</div>

<!-- Top 5 Products + Revenue by Category -->
<div style="display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-bottom:24px;">
  <div class="card" style="padding:22px;">
    <div class="card-header" style="padding:0 0 16px;border:none;">
      <div class="card-title">🏆 Top 5 Products by Units Sold</div>
    </div>
    <canvas id="top5Chart" height="220"></canvas>
  </div>
  <div class="card" style="padding:22px;">
    <div class="card-header" style="padding:0 0 16px;border:none;">
      <div class="card-title">🗂️ Revenue by Category</div>
    </div>
    <canvas id="catChart" height="220"></canvas>
  </div>
</div>

<!-- Monthly Orders Volume -->
<div class="card" style="padding:22px;margin-bottom:24px;">
  <div class="card-header" style="padding:0 0 16px;border:none;">
    <div class="card-title">📦 Monthly Orders Volume — Last 12 Months</div>
  </div>
  <canvas id="monthlyOrdersChart" height="100"></canvas>
</div>

<!-- Customer Lifetime Value Table -->
<div class="card" style="margin-bottom:24px;">
  <div class="card-header">
    <div class="card-title">👑 Customer Lifetime Value — Top 10</div>
    <span style="font-size:12px;color:var(--gray);">Non-cancelled orders only</span>
  </div>
  <table>
    <thead><tr><th>Rank</th><th>Customer</th><th>Lifetime Value</th><th>Orders</th><th>Avg Order</th><th>Last Order</th></tr></thead>
    <tbody>{clv_html}</tbody>
  </table>
</div>

<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<script>
(function(){{
  const gridColor  = 'rgba(255,255,255,0.06)';
  const textColor  = '#8888a0';
  const gold       = '#e8b84b';
  const blue       = '#3d8ef8';
  const green      = '#2ed573';
  const purple     = '#a855f7';
  const red        = '#ff4757';
  const sym        = '{sym}';

  const mLabels  = {j(monthly_labels)};
  const mRev     = {j(monthly_revenue)};
  const mOrders  = {j(monthly_orders_data)};
  const aov      = {j(aov_data)};
  const t5Names  = {j(top5_names)};
  const t5Units  = {j(top5_units)};
  const t5Rev    = {j(top5_revenue)};
  const catL     = {j(cat_labels)};
  const catV     = {j(cat_values)};

  const baseOpts = (yLabel) => ({{
    responsive: true,
    plugins: {{
      legend: {{ display: false }},
      tooltip: {{
        callbacks: {{
          label: ctx => yLabel === 'currency'
            ? ' ' + sym + ctx.parsed.y.toLocaleString(undefined, {{minimumFractionDigits:2,maximumFractionDigits:2}})
            : ' ' + ctx.parsed.y
        }}
      }}
    }},
    scales: {{
      x: {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }},
      y: {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }}
    }}
  }});

  // Monthly Revenue line chart
  new Chart(document.getElementById('monthlyRevenueChart'), {{
    type: 'bar',
    data: {{
      labels: mLabels,
      datasets: [
        {{
          type: 'line',
          label: 'Revenue',
          data: mRev,
          borderColor: gold,
          backgroundColor: 'rgba(232,184,75,0.12)',
          borderWidth: 2,
          pointBackgroundColor: gold,
          pointRadius: 4,
          fill: true,
          tension: 0.4,
          yAxisID: 'y'
        }},
        {{
          type: 'bar',
          label: 'Orders',
          data: mOrders,
          backgroundColor: 'rgba(61,142,248,0.25)',
          borderRadius: 4,
          yAxisID: 'y1'
        }}
      ]
    }},
    options: {{
      responsive: true,
      plugins: {{
        legend: {{ display: true, labels: {{ color: textColor, font: {{ size: 11 }} }} }},
        tooltip: {{ mode: 'index', intersect: false }}
      }},
      scales: {{
        x: {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }},
        y: {{ position: 'left', ticks: {{ color: textColor, font: {{ size: 10 }}, callback: v => sym + v.toLocaleString() }}, grid: {{ color: gridColor }} }},
        y1: {{ position: 'right', ticks: {{ color: textColor, font: {{ size: 10 }}, stepSize: 1 }}, grid: {{ display: false }} }}
      }}
    }}
  }});

  // AOV line chart
  new Chart(document.getElementById('aovChart'), {{
    type: 'line',
    data: {{
      labels: mLabels,
      datasets: [{{
        label: 'AOV',
        data: aov,
        borderColor: green,
        backgroundColor: 'rgba(46,213,115,0.08)',
        borderWidth: 2,
        pointBackgroundColor: green,
        pointRadius: 3,
        fill: true,
        tension: 0.4
      }}]
    }},
    options: baseOpts('currency')
  }});

  // Top 5 horizontal bar
  new Chart(document.getElementById('top5Chart'), {{
    type: 'bar',
    data: {{
      labels: t5Names,
      datasets: [
        {{
          label: 'Units Sold',
          data: t5Units,
          backgroundColor: [gold,'rgba(232,184,75,0.75)','rgba(232,184,75,0.55)','rgba(232,184,75,0.4)','rgba(232,184,75,0.25)'],
          borderRadius: 4,
          yAxisID: 'y'
        }},
        {{
          label: 'Revenue',
          data: t5Rev,
          backgroundColor: 'rgba(61,142,248,0.35)',
          borderRadius: 4,
          yAxisID: 'y1'
        }}
      ]
    }},
    options: {{
      indexAxis: 'y',
      responsive: true,
      plugins: {{
        legend: {{ display: true, labels: {{ color: textColor, font: {{ size: 11 }} }} }},
        tooltip: {{ mode: 'index', intersect: false }}
      }},
      scales: {{
        x:  {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }},
        y:  {{ ticks: {{ color: textColor, font: {{ size: 10 }} }}, grid: {{ color: gridColor }} }},
        y1: {{ position: 'right', ticks: {{ color: textColor, font: {{ size: 10 }}, callback: v => sym + v.toLocaleString() }}, grid: {{ display: false }} }}
      }}
    }}
  }});

  // Category doughnut
  const catColors = [gold, blue, green, purple, red, '#f97316','#06b6d4','#84cc16'];
  new Chart(document.getElementById('catChart'), {{
    type: 'doughnut',
    data: {{
      labels: catL,
      datasets: [{{
        data: catV,
        backgroundColor: catColors.slice(0, catL.length),
        borderColor: 'var(--bg)',
        borderWidth: 3
      }}]
    }},
    options: {{
      responsive: true,
      cutout: '62%',
      plugins: {{
        legend: {{ position: 'right', labels: {{ color: textColor, font: {{ size: 11 }}, padding: 14, boxWidth: 12 }} }},
        tooltip: {{
          callbacks: {{
            label: ctx => ' ' + sym + ctx.parsed.toLocaleString(undefined, {{minimumFractionDigits:2,maximumFractionDigits:2}})
          }}
        }}
      }}
    }}
  }});

  // Monthly orders bar
  new Chart(document.getElementById('monthlyOrdersChart'), {{
    type: 'bar',
    data: {{
      labels: mLabels,
      datasets: [{{
        label: 'Orders',
        data: mOrders,
        backgroundColor: 'rgba(61,142,248,0.6)',
        borderRadius: 5
      }}]
    }},
    options: baseOpts('count')
  }});
}})();
</script>'''
    return page(content, 'analytics', 'Analytics')


# ─────────────────────────────────────────
# RUN
# ─────────────────────────────────────────
if __name__ == '__main__':
    print("\n" + "="*55)
    print("  🛡️  Elite Cloth Store — Admin Panel")
    print("="*55)
    print(f"\n  🔗 Admin Panel:  http://localhost:5001/admin-panel")
    print(f"  🔗 Live Store:   http://localhost:5000/store")
    print(f"\n  Password: Admin@1234")
    print("\n  Press CTRL+C to stop")
    print("="*55 + "\n")
    app.run(debug=True, host='0.0.0.0', port=5001)
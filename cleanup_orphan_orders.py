"""
Run this ONCE in your project folder to delete all orders
from users that no longer exist in the database.

Usage:
    python cleanup_orphan_orders.py
"""
import sqlite3
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
USERS_DB = os.path.join(BASE_DIR, 'users.db')
STORE_DB = os.path.join(BASE_DIR, 'store.db')

# 1. Get all existing user emails
conn_u = sqlite3.connect(USERS_DB)
cu = conn_u.cursor()
cu.execute('SELECT email FROM users')
existing_emails = set(row[0] for row in cu.fetchall())
conn_u.close()
print(f"✅ Found {len(existing_emails)} active users")

# 2. Get all order emails
conn_s = sqlite3.connect(STORE_DB)
cs = conn_s.cursor()
cs.execute('SELECT DISTINCT user_email FROM orders')
order_emails = set(row[0] for row in cs.fetchall())
print(f"📦 Found orders from {len(order_emails)} unique emails")

# 3. Find orphaned emails (in orders but not in users)
orphaned = order_emails - existing_emails
if not orphaned:
    print("✅ No orphaned orders found — everything is clean!")
    conn_s.close()
    exit()

print(f"\n⚠️  Found {len(orphaned)} deleted user(s) with leftover orders:")
for email in orphaned:
    cs.execute('SELECT COUNT(*) FROM orders WHERE user_email=?', (email,))
    count = cs.fetchone()[0]
    print(f"   - {email}: {count} order(s)")

# 4. Delete orphaned orders
confirm = input(f"\nDelete all orders from these {len(orphaned)} deleted users? (yes/no): ")
if confirm.strip().lower() == 'yes':
    for email in orphaned:
        cs.execute('DELETE FROM orders WHERE user_email=?', (email,))
        try: cs.execute('DELETE FROM wishlist WHERE user_email=?', (email,))
        except: pass
        try: cs.execute('DELETE FROM reviews WHERE user_email=?', (email,))
        except: pass
    conn_s.commit()
    print(f"\n✅ Done! All orphaned orders deleted.")
else:
    print("❌ Cancelled — nothing deleted.")

conn_s.close()
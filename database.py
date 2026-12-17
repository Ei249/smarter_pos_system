import sqlite3
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from werkzeug.security import generate_password_hash
from config import DB_PATH

TIER_ORDER = ['Silver', 'Gold', 'Platinum', 'Black Gold']

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def today_str():
    return datetime.now().strftime("%Y-%m-%d")

def ensure_column(cursor, table, col_name, col_type):
    cursor.execute(f"PRAGMA table_info({table})")
    cols = [c[1] for c in cursor.fetchall()]
    if col_name not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")

def get_tier_info(total_spent):
    spent = float(total_spent or 0.0)
    if spent >= 2500:
        return {"tier": "Black Gold", "tier_cn": "黑金 VIP", "rank": 3, "discount_pct": 12, "next_tier": None, "next_threshold": 2500, "progress": 1.0}
    elif spent >= 1000:
        return {"tier": "Platinum", "tier_cn": "白金会员", "rank": 2, "discount_pct": 8, "next_tier": "Black Gold", "next_threshold": 2500, "progress": min(round((spent - 1000) / 1500, 3), 1.0)}
    elif spent >= 300:
        return {"tier": "Gold", "tier_cn": "黄金会员", "rank": 1, "discount_pct": 5, "next_tier": "Platinum", "next_threshold": 1000, "progress": min(round((spent - 300) / 700, 3), 1.0)}
    else:
        return {"tier": "Silver", "tier_cn": "银卡会员", "rank": 0, "discount_pct": 0, "next_tier": "Gold", "next_threshold": 300, "progress": min(round(spent / 300, 3), 1.0)}

def enrich_customer(row):
    d = dict(row)
    d.pop('password', None)
    d.update(get_tier_info(d.get('total_spent', 0.0)))
    return d

def get_user_dict(row):
    return {
        "staff_id": row[0], "username": row[1], "full_name": row[2], "role_level": row[3], "role_title": row[4],
        "branch": row[5], "basic_salary": row[6], "custom_bonus": row[7], "bank_info": row[8], "epf_no": row[9],
        "ic_no": row[10], "socso_no": row[11], "eis_no": row[12], "tax_no": row[13], "phone": row[14],
        "join_date": row[15], "department": row[16], "emergency_contact": row[17], "assigned_manager": row[18]
    }

def get_table_staff_ids(cursor, table_no):
    row = cursor.execute("SELECT staff_ids FROM table_assignments WHERE table_no = ?", (table_no,)).fetchone()
    ids = [int(x.strip()) for x in (row[0] if row else '1').split(',') if x.strip().isdigit()]
    return ids if ids else [1]

def compute_and_insert_piecework(cursor, order_id, table_no, subtotal_dec, created_at):
    staff_id_list = get_table_staff_ids(cursor, table_no)
    split_count = len(staff_id_list)
    w_date = created_at[:10]
    for sid in staff_id_list:
        u = cursor.execute("SELECT role_title FROM users WHERE staff_id = ?", (sid,)).fetchone()
        role_title = u[0] if u else 'Service Crew (L1)'
        r = cursor.execute("SELECT rate_value FROM commission_rates WHERE role_title = ?", (role_title,)).fetchone()
        rate = Decimal(str(r[0])) if r else Decimal('0.05')
        share = ((subtotal_dec * rate) / Decimal(split_count)).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
        remark = f"Split 1/{split_count} (Shift Handover)" if split_count > 1 else "Solo Table Service"
        cursor.execute('''
            INSERT INTO piecework_ledger (order_id, table_no, staff_id, work_date, order_subtotal, split_count, base_amount, final_amount, manager_remark, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (order_id, table_no, sid, w_date, float(subtotal_dec), split_count, float(share), float(share), remark, created_at))

def process_table_checkout(table_no, cashier, pm, c_contact, disc_raw, v_code, tendered_raw):
    """统一的结账事务逻辑（供收银台和手机自助买单共同调用）"""
    disc = Decimal(str(disc_raw)).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
    tendered = Decimal(str(tendered_raw)).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
    v_code = v_code.strip().upper()
    c_contact = c_contact.strip().lower()

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        orders = cursor.execute("SELECT * FROM orders WHERE table_no = ? AND payment_status = 'Unpaid'", (table_no,)).fetchall()
        if not orders:
            return None, "该桌无待结账订单", 400

        sub = sum((Decimal(str(o['subtotal'])) for o in orders), Decimal('0.00'))
        svc = sum((Decimal(str(o['service_charge'])) for o in orders), Decimal('0.00'))
        sst = sum((Decimal(str(o['sst_tax'])) for o in orders), Decimal('0.00'))
        grand = sum((Decimal(str(o['grand_total'])) for o in orders), Decimal('0.00'))
        net = max(Decimal('0.00'), grand - disc).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
        change_due = max(Decimal('0.00'), tendered - net).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP) if pm == 'Cash' else Decimal('0.00')
        receipt_no, paid_at = f"RCP-{datetime.now().strftime('%Y%m%d-%H%M%S')}", datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        all_items = []
        for o in orders:
            for it in cursor.execute("SELECT item_name, qty, line_total FROM order_items WHERE order_id = ?", (o['order_id'],)).fetchall():
                all_items.append(dict(it))
            cursor.execute("UPDATE orders SET payment_status = 'Paid', payment_method = ?, receipt_no = ?, paid_at = ? WHERE order_id = ?", (pm, receipt_no, paid_at, o['order_id']))

        if v_code:
            cursor.execute("UPDATE customer_redemptions SET is_used = 1 WHERE voucher_code = ?", (v_code,))

        pts_earned = 0
        updated_customer = None
        if c_contact and c_contact not in ('guest', 'counter order'):
            c_row = cursor.execute("SELECT * FROM customers WHERE contact = ?", (c_contact,)).fetchone()
            if c_row:
                pts_earned = int(net)
                cursor.execute("UPDATE customers SET points = points + ?, total_spent = total_spent + ? WHERE contact = ?",
                               (pts_earned, float(net), c_contact))
                if pts_earned > 0:
                    cursor.execute('INSERT INTO points_history (customer_contact, change_pts, reason, created_at) VALUES (?, ?, ?, ?)',
                                   (c_contact, pts_earned, f"消费结账 RM {float(net):.2f} ({receipt_no})", paid_at[:16]))
                updated_customer = enrich_customer(cursor.execute("SELECT * FROM customers WHERE contact = ?", (c_contact,)).fetchone())

        cursor.execute("UPDATE table_assignments SET service_alert = '' WHERE table_no = ?", (table_no,))
        cursor.execute('''
            INSERT INTO receipts (receipt_no, table_no, cashier_name, customer_contact, subtotal, service_charge, sst_tax, discount_amount, voucher_code, net_payable, payment_method, amount_tendered, change_due, points_earned, paid_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (receipt_no, table_no, cashier, c_contact, float(sub), float(svc), float(sst), float(disc), v_code, float(net), pm, float(tendered), float(change_due), pts_earned, paid_at))
        conn.commit()

        receipt_obj = {
            "receipt_no": receipt_no, "table_no": table_no, "cashier_name": cashier, "customer_contact": c_contact,
            "subtotal": float(sub), "service_charge": float(svc), "sst_tax": float(sst), "discount_amount": float(disc),
            "net_payable": float(net), "payment_method": pm, "amount_tendered": float(tendered),
            "change_due": float(change_due), "points_earned": pts_earned, "paid_at": paid_at
        }
        return {"status": "success", "receipt": receipt_obj, "items": all_items, "customer": updated_customer}, None, 200

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                staff_id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, password TEXT, full_name TEXT,
                role_level INTEGER, role_title TEXT, branch TEXT, basic_salary REAL, custom_bonus REAL DEFAULT 150.0,
                bank_info TEXT, epf_no TEXT, ic_no TEXT DEFAULT '030618-01-8821', socso_no TEXT DEFAULT 'PERKESO-030618018821',
                eis_no TEXT DEFAULT 'SIP-882103', tax_no TEXT DEFAULT 'SG-29481029-00', phone TEXT DEFAULT '+60 12-789 4512',
                join_date TEXT DEFAULT '2025-06-15', department TEXT DEFAULT 'Frontline Service & Operations',
                emergency_contact TEXT DEFAULT 'Mdm Lim (+60 16-712 9901)', assigned_manager TEXT DEFAULT 'Eugene Tang (Sutera Manager)'
            )
        ''')
        default_users = [
            ('staff', '1234', 'Ng Zhe Wei', 1, 'Service Crew (L1)', 'Sutera Utama Outlet', 2800.00, 150.00,
             'Public Bank Berhad (4829108821)', 'KWSP-99482104', '030618-01-8821', 'PERKESO-03061801', 'SIP-994821', 'SG-10293847-01',
             '+60 12-789 4512', '2025-06-01', 'Table Service & Customer Care', 'Mr. Ng (+60 19-778 2210)', 'Eugene Tang (Sutera Outlet Manager)'),
            ('manager', '1234', 'Eugene Tang', 2, 'Branch Manager (L2)', 'Sutera Utama Outlet', 4800.00, 500.00,
             'Maybank Berhad (5123443319)', 'KWSP-88120391', '950412-01-3319', 'PERKESO-95041201', 'SIP-881203', 'SG-55482910-02',
             '+60 17-721 9088', '2022-03-10', 'Outlet Management', 'Mrs. Tang (+60 12-334 1190)', 'See Lin (HR Director)'),
            ('admin', '1234', 'See Lin', 3, 'HR Director (L3)', 'Johor Bahru HQ', 7500.00, 1000.00,
             'CIMB Bank Berhad (7099881029)', 'KWSP-77219002', '900921-01-1029', 'PERKESO-90092101', 'SIP-772190', 'SG-99812034-09',
             '+60 11-2890 3312', '2020-01-15', 'Human Resources & Payroll HQ', 'Mr. See (+60 12-701 8899)', 'Board of Directors'),
            ('austin', '1234', 'Tan Mei Ling', 1, 'Senior Server (L1)', 'Mount Austin Outlet', 3000.00, 200.00,
             'Hong Leong Bank (2910384412)', 'KWSP-66512098', '021104-01-5512', 'PERKESO-02110401', 'SIP-665120', 'SG-33910284-05',
             '+60 16-745 9921', '2025-02-10', 'VIP Room Service', 'Mdm Tan (+60 14-990 1123)', 'Kelvin Lim (Mount Austin Manager)'),
            ('cashier', '1234', 'Chloe Yap', 1, 'Front Desk Cashier (L1)', 'Sutera Utama Outlet', 2900.00, 150.00,
             'RHB Bank Berhad (1120394812)', 'KWSP-55192038', '010815-01-4420', 'PERKESO-01081501', 'SIP-551920', 'SG-22019384-03',
             '+60 18-776 3210', '2025-08-01', 'Cashier & Reception', 'Mr. Yap (+60 12-665 1029)', 'Eugene Tang (Sutera Outlet Manager)')
        ]
        for u in default_users:
            if not cursor.execute("SELECT 1 FROM users WHERE username = ?", (u[0],)).fetchone():
                u_hashed = (u[0], generate_password_hash(u[1])) + u[2:]
                cursor.execute('''
                    INSERT INTO users (username, password, full_name, role_level, role_title, branch, basic_salary, custom_bonus,
                    bank_info, epf_no, ic_no, socso_no, eis_no, tax_no, phone, join_date, department, emergency_contact, assigned_manager)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', u_hashed)

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS attendance_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT, staff_id INTEGER, event_type TEXT, event_time TEXT, shift_hours REAL DEFAULT 0.0,
                location TEXT DEFAULT 'Sutera Outlet Gate A', branch TEXT DEFAULT 'Sutera Utama Outlet',
                gps_coords TEXT DEFAULT '1.5152° N, 103.6660° E', distance_m INTEGER DEFAULT 14,
                selfie_tag TEXT DEFAULT 'SELFIE-CAM-VERIFIED', verify_status TEXT DEFAULT 'GPS & Face Verified'
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM attendance_events').fetchone()[0] == 0:
            cursor.executemany('''
                INSERT INTO attendance_events (staff_id, event_type, event_time, shift_hours, location, branch, gps_coords, distance_m, selfie_tag, verify_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', [
                (1, 'IN', '2026-11-28 09:56:12', 0.0, 'Sutera Mall Outlet (Main Entrance)', 'Sutera Utama Outlet', '1.5152° N, 103.6660° E', 12, 'IMG_ZW_IN.jpg', 'On-Time • GPS & Face OK'),
                (1, 'OUT', '2026-11-28 19:03:45', 9.12, 'Sutera Mall Outlet (Main Entrance)', 'Sutera Utama Outlet', '1.5152° N, 103.6661° E', 15, 'IMG_ZW_OUT.jpg', 'Shift Completed • Verified'),
                (4, 'IN', '2026-11-29 10:02:18', 0.0, 'Mount Austin Outlet (VIP Lobby)', 'Mount Austin Outlet', '1.5641° N, 103.7782° E', 22, 'IMG_ML_IN.jpg', 'On-Time • GPS & Face OK'),
                (4, 'OUT', '2026-11-29 19:15:09', 9.21, 'Mount Austin Outlet (VIP Lobby)', 'Mount Austin Outlet', '1.5641° N, 103.7780° E', 19, 'IMG_ML_OUT.jpg', 'Shift Completed • Verified')
            ])

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS leave_request (
                leave_id INTEGER PRIMARY KEY AUTOINCREMENT, staff_id INTEGER, branch TEXT DEFAULT 'Sutera Utama Outlet',
                assigned_manager TEXT DEFAULT 'Eugene Tang (Sutera Manager)', leave_type TEXT, start_date TEXT, end_date TEXT,
                reason TEXT, status TEXT DEFAULT 'Pending', reviewer_name TEXT DEFAULT '', review_remark TEXT DEFAULT '', reviewed_at TEXT DEFAULT ''
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM leave_request').fetchone()[0] == 0:
            cursor.execute('''
                INSERT INTO leave_request (staff_id, branch, assigned_manager, leave_type, start_date, end_date, reason, status, reviewer_name, review_remark, reviewed_at)
                VALUES (1, 'Sutera Utama Outlet', 'Eugene Tang (Sutera Outlet Manager)', 'AL (Annual Leave)', '2026-12-12', '2026-12-13',
                'Family wedding dinner in Johor Bahru', 'Approved', 'Eugene Tang (Branch Manager (L2))', 'Approved. Roster covered.', '2026-11-25 14:20')
            ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS expense_claims (
                claim_id INTEGER PRIMARY KEY AUTOINCREMENT, staff_id INTEGER, category TEXT, amount REAL,
                description TEXT, claim_date TEXT, status TEXT DEFAULT 'Pending', reviewer_name TEXT DEFAULT '', review_remark TEXT DEFAULT ''
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, content TEXT, author TEXT, created_at TEXT
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM announcements').fetchone()[0] == 0:
            cursor.execute('INSERT INTO announcements (title, content, author, created_at) VALUES (?, ?, ?, ?)',
                           ('Outlet Notice', 'Members earn RM 1 = 1 Point upon checkout. Table piecework auto-splits during shift handovers.', 'See Lin (HR Director)', '2026-12-15'))

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS commission_rates (
                id INTEGER PRIMARY KEY AUTOINCREMENT, role_title TEXT NOT NULL UNIQUE, rate_type TEXT NOT NULL, rate_value REAL NOT NULL
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM commission_rates').fetchone()[0] == 0:
            cursor.executemany('INSERT INTO commission_rates (role_title, rate_type, rate_value) VALUES (?, ?, ?)', [
                ('Service Crew (L1)', 'percentage', 0.05), ('Senior Server (L1)', 'percentage', 0.06),
                ('Front Desk Cashier (L1)', 'percentage', 0.03), ('Branch Manager (L2)', 'percentage', 0.05), ('HR Director (L3)', 'fixed', 0.00)
            ])

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS table_assignments (
                table_no TEXT PRIMARY KEY, staff_ids TEXT NOT NULL, service_alert TEXT DEFAULT '', updated_at TEXT NOT NULL
            )
        ''')
        ensure_column(cursor, 'table_assignments', 'service_alert', "TEXT DEFAULT ''")
        if cursor.execute('SELECT COUNT(*) FROM table_assignments').fetchone()[0] == 0:
            now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.executemany('INSERT INTO table_assignments (table_no, staff_ids, service_alert, updated_at) VALUES (?, ?, ?, ?)', [
                ('Table A01', '1', '', now_s), ('Table A02', '1', '', now_s), ('Table A03', '1', '', now_s),
                ('Table B01', '4', '', now_s), ('Table B02', '4', '', now_s), ('VIP Room 1', '1,4', '', now_s), ('VIP Room 2', '2', '', now_s)
            ])

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS piecework_ledger (
                ledger_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, table_no TEXT NOT NULL,
                staff_id INTEGER NOT NULL, work_date TEXT NOT NULL, order_subtotal REAL NOT NULL,
                split_count INTEGER DEFAULT 1, base_amount REAL NOT NULL, final_amount REAL NOT NULL,
                manager_remark TEXT DEFAULT '', created_at TEXT NOT NULL
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS customers (
                customer_id INTEGER PRIMARY KEY AUTOINCREMENT, contact TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
                display_name TEXT NOT NULL, points INTEGER DEFAULT 0, total_spent REAL DEFAULT 0.0, created_at TEXT NOT NULL
            )
        ''')
        ensure_column(cursor, 'customers', 'password', "TEXT DEFAULT ''")
        ensure_column(cursor, 'customers', 'total_spent', "REAL DEFAULT 0.0")

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS points_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, customer_contact TEXT NOT NULL, change_pts INTEGER NOT NULL,
                reason TEXT NOT NULL, created_at TEXT NOT NULL
            )
        ''')
        for oc in [
            ('012-7018801', '123456', 'Jason Lim', 120, 120.00, '2026-11-05 18:20:00'),
            ('012-7028802', '123456', 'Rachel Tan', 260, 480.00, '2026-09-12 19:40:00'),
            ('012-7038803', '123456', 'Kelvin Ng', 970, 1350.00, '2026-06-18 20:15:00'),
            ('012-7088808', '123456', 'Alex Wong', 2380, 2880.00, '2026-02-10 19:00:00')
        ]:
            if not cursor.execute("SELECT 1 FROM customers WHERE contact = ?", (oc[0],)).fetchone():
                cursor.execute('INSERT INTO customers (contact, password, display_name, points, total_spent, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                               (oc[0], generate_password_hash(oc[1])) + oc[2:])

        if cursor.execute("SELECT COUNT(*) FROM points_history").fetchone()[0] == 0:
            cursor.executemany('INSERT INTO points_history (customer_contact, change_pts, reason, created_at) VALUES (?, ?, ?, ?)', [
                ('012-7018801', 120, '门店消费结账 RM 120.00 (1:1 返分)', '2026-11-20 20:10'),
                ('012-7028802', 480, '历史累计消费 RM 480.00 (1:1 返分)', '2026-11-10 19:30'),
                ('012-7028802', -220, '兑换 RM 20 黄金现金券 (SP-GOLD88)', '2026-11-18 19:00'),
                ('012-7038803', 1350, '历史累计消费 RM 1,350.00 (1:1 返分)', '2026-11-12 21:00'),
                ('012-7038803', -380, '兑换 顶级雪花肥牛 1盘 (SP-PLAT88)', '2026-11-22 18:45'),
                ('012-7088808', 2880, '历史累计消费 RM 2,880.00 (1:1 返分)', '2026-11-15 20:00'),
                ('012-7088808', -500, '兑换 RM 60 黑金尊享免单券 (SP-VIP999)', '2026-11-24 20:10')
            ])

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS rewards_catalog (
                reward_id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, points_cost INTEGER NOT NULL,
                discount_value REAL DEFAULT 10.0, min_tier TEXT DEFAULT 'Silver', description TEXT NOT NULL, image_url TEXT NOT NULL
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM rewards_catalog').fetchone()[0] == 0:
            cursor.executemany('INSERT INTO rewards_catalog (title, points_cost, discount_value, min_tier, description, image_url) VALUES (?, ?, ?, ?, ?, ?)', [
                ('冰镇酸梅汤 1杯 (Free Plum Juice)', 60, 9.50, 'Silver', '银卡及以上可换，结账抵扣 RM 9.50', 'https://images.unsplash.com/photo-1513558161293-cdaf765ed2fd?auto=format&fit=crop&w=500&q=80'),
                ('手工拉面 1份 (Free Pulled Noodles)', 100, 12.00, 'Silver', '银卡及以上可换，结账抵扣 RM 12.00', 'https://images.unsplash.com/photo-1569718212165-3a8278d5f624?auto=format&fit=crop&w=500&q=80'),
                ('RM 20 黄金现金券 (Gold Voucher)', 220, 20.00, 'Gold', '黄金会员及以上专享，买单直接抵扣 RM 20', 'https://images.unsplash.com/photo-1555126634-323283e090fa?auto=format&fit=crop&w=500&q=80'),
                ('顶级雪花肥牛 1盘 (Platinum Beef)', 380, 42.00, 'Platinum', '白金会员及以上专享，买单抵扣 RM 42', 'https://images.unsplash.com/photo-1607623814075-e51df1bdc82f?auto=format&fit=crop&w=500&q=80'),
                ('RM 60 黑金尊享免单券 (Black Gold)', 500, 60.00, 'Black Gold', '黑金 VIP 专属特权，无门槛立减 RM 60', 'https://images.unsplash.com/photo-1544025162-d76694265947?auto=format&fit=crop&w=500&q=80')
            ])

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS customer_redemptions (
                redemption_id INTEGER PRIMARY KEY AUTOINCREMENT, customer_contact TEXT NOT NULL, reward_title TEXT NOT NULL,
                discount_value REAL DEFAULT 10.0, points_spent INTEGER NOT NULL, voucher_code TEXT NOT NULL,
                is_used INTEGER DEFAULT 0, redeemed_at TEXT NOT NULL
            )
        ''')
        for dv in [
            ('012-7028802', 'RM 20 黄金现金券 (Gold Voucher)', 20.00, 220, 'SP-GOLD88', 0, '2026-11-18 19:00'),
            ('012-7038803', '顶级雪花肥牛 1盘 (Platinum Beef)', 42.00, 380, 'SP-PLAT88', 0, '2026-11-22 18:45'),
            ('012-7088808', 'RM 60 黑金尊享免单券 (Black Gold)', 60.00, 500, 'SP-VIP999', 0, '2026-11-24 20:10')
        ]:
            if not cursor.execute("SELECT 1 FROM customer_redemptions WHERE voucher_code = ?", (dv[4],)).fetchone():
                cursor.execute('INSERT INTO customer_redemptions (customer_contact, reward_title, discount_value, points_spent, voucher_code, is_used, redeemed_at) VALUES (?, ?, ?, ?, ?, ?, ?)', dv)

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS menu_items (
                item_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, category TEXT NOT NULL,
                price REAL NOT NULL, description TEXT DEFAULT '', image_url TEXT DEFAULT '', is_available INTEGER DEFAULT 1
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM menu_items').fetchone()[0] == 0:
            cursor.executemany('INSERT INTO menu_items (name, category, price, description, image_url, is_available) VALUES (?, ?, ?, ?, ?, ?)', [
                ('招牌牛油麻辣锅 (Signature Mala)', 'Soup Base', 38.00, '正宗川味牛油花椒香辣锅底', 'https://images.unsplash.com/photo-1555126634-323283e090fa?auto=format&fit=crop&w=500&q=80', 1),
                ('浓香阳光番茄锅 (Classic Tomato)', 'Soup Base', 34.00, '新鲜番茄慢火熬制酸甜开胃', 'https://images.unsplash.com/photo-1547592166-23ac45744acd?auto=format&fit=crop&w=500&q=80', 1),
                ('云南养生菌汤锅 (Wild Mushroom)', 'Soup Base', 32.00, '精选野生菌菇文火慢炖鲜美', 'https://images.unsplash.com/photo-1603105037880-880cd4edfb0d?auto=format&fit=crop&w=500&q=80', 1),
                ('胶原猪肚鸡锅 (Collagen Pork)', 'Soup Base', 42.00, '白胡椒猪肚老鸡浓汤滋补暖胃', 'https://images.unsplash.com/photo-1582878826629-29b7ad1cdc43?auto=format&fit=crop&w=500&q=80', 1),
                ('顶级雪花肥牛 (US Fatty Beef)', 'Premium Meat', 42.00, '精选谷饲大理石纹肥牛 200g', 'https://images.unsplash.com/photo-1607623814075-e51df1bdc82f?auto=format&fit=crop&w=500&q=80', 1),
                ('澳洲精品羊肉卷 (AU Lamb Roll)', 'Premium Meat', 39.00, '嫩滑无膻味草原羔羊肉片', 'https://images.unsplash.com/photo-1544025162-d76694265947?auto=format&fit=crop&w=500&q=80', 1),
                ('西班牙黑猪肉片 (Iberico Pork)', 'Premium Meat', 45.00, '鲜嫩多汁伊比利亚黑猪梅肉', 'https://images.unsplash.com/photo-1602470520998-f4a52199a3d6?auto=format&fit=crop&w=500&q=80', 1),
                ('秘制麻辣嫩牛肉 (Spicy Tender Beef)', 'Premium Meat', 38.00, '手工腌制久煮不老鲜辣嫩滑', 'https://images.unsplash.com/photo-1558030006-450675393462?auto=format&fit=crop&w=500&q=80', 1),
                ('鲜活大虎虾 (Fresh Tiger Prawn)', 'Fresh Seafood', 44.00, '每日现捕肉质紧实清甜 Q 弹', 'https://images.unsplash.com/photo-1565680018434-b513d5e5fd47?auto=format&fit=crop&w=500&q=80', 1),
                ('深海脆嫩巴沙鱼片 (Dory Fillet)', 'Fresh Seafood', 28.00, '无刺爽滑适合番茄与菌汤锅', 'https://images.unsplash.com/photo-1519708227418-c8fd9a32b7a2?auto=format&fit=crop&w=500&q=80', 1),
                ('鲜美带子皇 (Jumbo Scallops)', 'Fresh Seafood', 46.00, '饱满大颗带子涮煮 2 分钟即食', 'https://images.unsplash.com/photo-1626645738196-c2a7c87a8f58?auto=format&fit=crop&w=500&q=80', 1),
                ('招牌手打鲜虾滑 (Prawn Paste)', 'Paste & Balls', 36.00, '95% 鲜虎虾手工摔打颗粒感足', 'https://images.unsplash.com/photo-1551248429-40975aa4de74?auto=format&fit=crop&w=500&q=80', 1),
                ('爆汁芝士牛肉丸 (Cheese Beef Ball)', 'Paste & Balls', 24.00, '咬开拉丝爆浆芝士浓香弹牙', 'https://images.unsplash.com/photo-1529042410759-befb1204b468?auto=format&fit=crop&w=500&q=80', 1),
                ('黄金响铃卷 (Fried Beancurd Roll)', 'Paste & Balls', 16.00, '涮锅 3 秒吸满汤汁酥软喷香', 'https://images.unsplash.com/photo-1541696432-82c6da8ce7bf?auto=format&fit=crop&w=500&q=80', 1),
                ('田园蔬菜大拼盘 (Veggie Platter)', 'Veggies & Tofu', 20.00, '油麦菜、娃娃菜、莲藕、甜玉米', 'https://images.unsplash.com/photo-1540420773420-3366772f4999?auto=format&fit=crop&w=500&q=80', 1),
                ('高山菌菇拼盘 (Mushroom Platter)', 'Veggies & Tofu', 18.00, '金针菇、杏鲍菇、鲜香菇三拼', 'https://images.unsplash.com/photo-1504674900247-0877df9cc836?auto=format&fit=crop&w=500&q=80', 1),
                ('手工扯面 (Handmade Noodles)', 'Noodles & Sauce', 12.00, '现点现拉劲道爽滑入味', 'https://images.unsplash.com/photo-1569718212165-3a8278d5f624?auto=format&fit=crop&w=500&q=80', 1),
                ('自助小料水果台 (Sauce Bar / Pax)', 'Noodles & Sauce', 6.00, '30+ 种秘制蘸料、水果与甜品任吃', 'https://images.unsplash.com/photo-1546069901-ba9599a7e63c?auto=format&fit=crop&w=500&q=80', 1),
                ('古法冰镇酸梅汤 (Sour Plum Juice)', 'Drinks', 9.50, '古法熬制解辣解腻火锅绝配', 'https://images.unsplash.com/photo-1513558161293-cdaf765ed2fd?auto=format&fit=crop&w=500&q=80', 1),
                ('手打暴打柠檬茶 (Iced Lemon Tea)', 'Drinks', 11.50, '香水柠檬现锤清香冰爽', 'https://images.unsplash.com/photo-1556679343-c7306c1976bc?auto=format&fit=crop&w=500&q=80', 1)
            ])

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS orders (
                order_id INTEGER PRIMARY KEY AUTOINCREMENT, table_no TEXT NOT NULL, served_by_staff_id INTEGER DEFAULT 1,
                customer_contact TEXT DEFAULT 'guest', subtotal REAL NOT NULL, service_charge REAL NOT NULL,
                sst_tax REAL NOT NULL, grand_total REAL NOT NULL, remarks TEXT DEFAULT '',
                payment_status TEXT DEFAULT 'Unpaid', payment_method TEXT DEFAULT '', discount_amount REAL DEFAULT 0.0,
                receipt_no TEXT DEFAULT '', paid_at TEXT DEFAULT '', created_at TEXT NOT NULL
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, item_id INTEGER NOT NULL,
                item_name TEXT NOT NULL, qty INTEGER NOT NULL, unit_price REAL NOT NULL, line_total REAL NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(order_id)
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS receipts (
                receipt_no TEXT PRIMARY KEY, table_no TEXT NOT NULL, cashier_name TEXT NOT NULL,
                customer_contact TEXT DEFAULT 'guest', subtotal REAL NOT NULL, service_charge REAL NOT NULL,
                sst_tax REAL NOT NULL, discount_amount REAL DEFAULT 0.0, voucher_code TEXT DEFAULT '',
                net_payable REAL NOT NULL, payment_method TEXT NOT NULL, amount_tendered REAL DEFAULT 0.0,
                change_due REAL DEFAULT 0.0, points_earned INTEGER DEFAULT 0, paid_at TEXT NOT NULL
            )
        ''')
        conn.commit()
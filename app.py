# cSpell:disable
from flask import Flask, request, jsonify, render_template_string, Response  # type: ignore
import sqlite3
import random
import string
import io
import csv
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

app = Flask(__name__)

@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

def ensure_column(cursor, table, col_name, col_type):
    cursor.execute(f"PRAGMA table_info({table})")
    cols = [c[1] for c in cursor.fetchall()]
    if col_name not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")

def today_str():
    return datetime.now().strftime("%Y-%m-%d")

# ==========================================================
# 商业会员等级引擎 (严格 RM 1 = 1 积分，一块一分)
# ==========================================================
TIER_ORDER = ['Silver', 'Gold', 'Platinum', 'Black Gold']

def get_tier_info(total_spent):
    spent = float(total_spent or 0.0)
    if spent >= 2500:
        return {
            "tier": "Black Gold", "tier_cn": "黑金 VIP", "rank": 3,
            "discount_pct": 12, "next_tier": None, "next_threshold": 2500, "progress": 1.0
        }
    elif spent >= 1000:
        return {
            "tier": "Platinum", "tier_cn": "白金会员", "rank": 2,
            "discount_pct": 8, "next_tier": "Black Gold", "next_threshold": 2500,
            "progress": min(round((spent - 1000) / 1500, 3), 1.0)
        }
    elif spent >= 300:
        return {
            "tier": "Gold", "tier_cn": "黄金会员", "rank": 1,
            "discount_pct": 5, "next_tier": "Platinum", "next_threshold": 1000,
            "progress": min(round((spent - 300) / 700, 3), 1.0)
        }
    else:
        return {
            "tier": "Silver", "tier_cn": "银卡会员", "rank": 0,
            "discount_pct": 0, "next_tier": "Gold", "next_threshold": 300,
            "progress": min(round(spent / 300, 3), 1.0)
        }

def enrich_customer(row):
    d = dict(row)
    d.pop('password', None)
    d.update(get_tier_info(d.get('total_spent', 0.0)))
    return d

def init_db():
    with sqlite3.connect('hr_system.db') as conn:
        cursor = conn.cursor()

        # 1. 员工档案表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                staff_id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE,
                password TEXT,
                full_name TEXT,
                role_level INTEGER,
                role_title TEXT,
                branch TEXT,
                basic_salary REAL,
                custom_bonus REAL DEFAULT 150.0,
                bank_info TEXT,
                epf_no TEXT,
                ic_no TEXT DEFAULT '030618-01-8821',
                socso_no TEXT DEFAULT 'PERKESO-030618018821',
                eis_no TEXT DEFAULT 'SIP-882103',
                tax_no TEXT DEFAULT 'SG-29481029-00',
                phone TEXT DEFAULT '+60 12-789 4512',
                join_date TEXT DEFAULT '2025-06-15',
                department TEXT DEFAULT 'Frontline Service & Operations',
                emergency_contact TEXT DEFAULT 'Mdm Lim (+60 16-712 9901)',
                assigned_manager TEXT DEFAULT 'Eugene Tang (Sutera Manager)'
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
                cursor.execute('''
                    INSERT INTO users (username, password, full_name, role_level, role_title, branch, basic_salary, custom_bonus,
                    bank_info, epf_no, ic_no, socso_no, eis_no, tax_no, phone, join_date, department, emergency_contact, assigned_manager)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', u)

        # 2. 考勤流水表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS attendance_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER, event_type TEXT, event_time TEXT, shift_hours REAL DEFAULT 0.0,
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

        # 3. 请假审批表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS leave_request (
                leave_id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER, branch TEXT DEFAULT 'Sutera Utama Outlet',
                assigned_manager TEXT DEFAULT 'Eugene Tang (Sutera Manager)',
                leave_type TEXT, start_date TEXT, end_date TEXT, reason TEXT,
                status TEXT DEFAULT 'Pending', reviewer_name TEXT DEFAULT '',
                review_remark TEXT DEFAULT '', reviewed_at TEXT DEFAULT ''
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM leave_request').fetchone()[0] == 0:
            cursor.executemany('''
                INSERT INTO leave_request (staff_id, branch, assigned_manager, leave_type, start_date, end_date, reason, status, reviewer_name, review_remark, reviewed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', [
                (1, 'Sutera Utama Outlet', 'Eugene Tang (Sutera Outlet Manager)', 'AL (Annual Leave)', '2026-12-12', '2026-12-13',
                 'Family wedding dinner in Johor Bahru', 'Approved', 'Eugene Tang (Branch Manager (L2))', 'Approved. Roster covered.', '2026-11-25 14:20')
            ])

        # 4. 费用报销表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS expense_claims (
                claim_id INTEGER PRIMARY KEY AUTOINCREMENT, staff_id INTEGER, category TEXT, amount REAL,
                description TEXT, claim_date TEXT, status TEXT DEFAULT 'Pending', reviewer_name TEXT DEFAULT '', review_remark TEXT DEFAULT ''
            )
        ''')

        # 5. 门店公告表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, content TEXT, author TEXT, created_at TEXT
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM announcements').fetchone()[0] == 0:
            cursor.execute('INSERT INTO announcements (title, content, author, created_at) VALUES (?, ?, ?, ?)',
                           ('Member Points & Piecework Policy', 'Members earn RM 1 = 1 Point upon checkout. Table piecework auto-splits during shift handovers.', 'See Lin (HR Director)', '2026-12-01'))

        # 6. 岗位计件费率表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS commission_rates (
                id INTEGER PRIMARY KEY AUTOINCREMENT, role_title TEXT NOT NULL UNIQUE, rate_type TEXT NOT NULL, rate_value REAL NOT NULL
            )
        ''')
        if cursor.execute('SELECT COUNT(*) FROM commission_rates').fetchone()[0] == 0:
            cursor.executemany('INSERT INTO commission_rates (role_title, rate_type, rate_value) VALUES (?, ?, ?)', [
                ('Service Crew (L1)', 'percentage', 0.05),
                ('Senior Server (L1)', 'percentage', 0.06),
                ('Front Desk Cashier (L1)', 'percentage', 0.03),
                ('Branch Manager (L2)', 'percentage', 0.05),
                ('HR Director (L3)', 'fixed', 0.00)
            ])

        # 7. 桌台归属与呼叫提醒表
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
                ('Table B01', '4', '', now_s), ('Table B02', '4', '', now_s),
                ('VIP Room 1', '1,4', '', now_s), ('VIP Room 2', '2', '', now_s)
            ])

        # 8. 员工每日计件流水账本
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS piecework_ledger (
                ledger_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, table_no TEXT NOT NULL,
                staff_id INTEGER NOT NULL, work_date TEXT NOT NULL, order_subtotal REAL NOT NULL,
                split_count INTEGER DEFAULT 1, base_amount REAL NOT NULL, final_amount REAL NOT NULL,
                manager_remark TEXT DEFAULT '', created_at TEXT NOT NULL
            )
        ''')

        # 9. 正式会员账号表 & 积分收支明细表 (RM 1 = 1 积分)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS customers (
                customer_id INTEGER PRIMARY KEY AUTOINCREMENT,
                contact TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                display_name TEXT NOT NULL,
                points INTEGER DEFAULT 0,
                total_spent REAL DEFAULT 0.0,
                created_at TEXT NOT NULL
            )
        ''')
        ensure_column(cursor, 'customers', 'password', "TEXT DEFAULT '123456'")
        ensure_column(cursor, 'customers', 'total_spent', "REAL DEFAULT 0.0")

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS points_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_contact TEXT NOT NULL,
                change_pts INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        ''')

        # 预置 4 个正式会员账号（严格遵循 RM 1 = 1 积分）
        official_customers = [
            ('012-7018801', '123456', 'Jason Lim', 120, 120.00, '2026-11-05 18:20:00'),
            ('012-7028802', '123456', 'Rachel Tan', 260, 480.00, '2026-09-12 19:40:00'),
            ('012-7038803', '123456', 'Kelvin Ng', 970, 1350.00, '2026-06-18 20:15:00'),
            ('012-7088808', '123456', 'Alex Wong', 2380, 2880.00, '2026-02-10 19:00:00')
        ]
        for oc in official_customers:
            if not cursor.execute("SELECT 1 FROM customers WHERE contact = ?", (oc[0],)).fetchone():
                cursor.execute('INSERT INTO customers (contact, password, display_name, points, total_spent, created_at) VALUES (?, ?, ?, ?, ?, ?)', oc)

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

        # 10. 积分兑换商城表 & 礼券记录表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS rewards_catalog (
                reward_id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, points_cost INTEGER NOT NULL,
                discount_value REAL DEFAULT 10.0, min_tier TEXT DEFAULT 'Silver', description TEXT NOT NULL, image_url TEXT NOT NULL
            )
        ''')
        ensure_column(cursor, 'rewards_catalog', 'min_tier', "TEXT DEFAULT 'Silver'")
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

        # 11. 完整 7 大分类 20 道商业火锅菜单
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS menu_items (
                item_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, category TEXT NOT NULL,
                price REAL NOT NULL, description TEXT DEFAULT '', image_url TEXT DEFAULT '', is_available INTEGER DEFAULT 1
            )
        ''')
        ensure_column(cursor, 'menu_items', 'image_url', "TEXT DEFAULT ''")
        if cursor.execute('SELECT COUNT(*) FROM menu_items').fetchone()[0] == 0:
            cursor.executemany('INSERT INTO menu_items (name, category, price, description, image_url, is_available) VALUES (?, ?, ?, ?, ?, ?)', [
                # 1. 锅底
                ('招牌牛油麻辣锅 (Signature Mala)', 'Soup Base', 38.00, '正宗川味牛油花椒香辣锅底', 'https://images.unsplash.com/photo-1555126634-323283e090fa?auto=format&fit=crop&w=500&q=80', 1),
                ('浓香阳光番茄锅 (Classic Tomato)', 'Soup Base', 34.00, '新鲜番茄慢火熬制酸甜开胃', 'https://images.unsplash.com/photo-1547592166-23ac45744acd?auto=format&fit=crop&w=500&q=80', 1),
                ('云南养生菌汤锅 (Wild Mushroom)', 'Soup Base', 32.00, '精选野生菌菇文火慢炖鲜美', 'https://images.unsplash.com/photo-1603105037880-880cd4edfb0d?auto=format&fit=crop&w=500&q=80', 1),
                ('胶原猪肚鸡锅 (Collagen Pork)', 'Soup Base', 42.00, '白胡椒猪肚老鸡浓汤滋补暖胃', 'https://images.unsplash.com/photo-1582878826629-29b7ad1cdc43?auto=format&fit=crop&w=500&q=80', 1),
                # 2. 招牌肉类
                ('顶级雪花肥牛 (US Fatty Beef)', 'Premium Meat', 42.00, '精选谷饲大理石纹肥牛 200g', 'https://images.unsplash.com/photo-1607623814075-e51df1bdc82f?auto=format&fit=crop&w=500&q=80', 1),
                ('澳洲精品羊肉卷 (AU Lamb Roll)', 'Premium Meat', 39.00, '嫩滑无膻味草原羔羊肉片', 'https://images.unsplash.com/photo-1544025162-d76694265947?auto=format&fit=crop&w=500&q=80', 1),
                ('西班牙黑猪肉片 (Iberico Pork)', 'Premium Meat', 45.00, '鲜嫩多汁伊比利亚黑猪梅肉', 'https://images.unsplash.com/photo-1602470520998-f4a52199a3d6?auto=format&fit=crop&w=500&q=80', 1),
                ('秘制麻辣嫩牛肉 (Spicy Tender Beef)', 'Premium Meat', 38.00, '手工腌制久煮不老鲜辣嫩滑', 'https://images.unsplash.com/photo-1558030006-450675393462?auto=format&fit=crop&w=500&q=80', 1),
                # 3. 鲜活海鲜
                ('鲜活大虎虾 (Fresh Tiger Prawn)', 'Fresh Seafood', 44.00, '每日现捕肉质紧实清甜 Q 弹', 'https://images.unsplash.com/photo-1565680018434-b513d5e5fd47?auto=format&fit=crop&w=500&q=80', 1),
                ('深海脆嫩巴沙鱼片 (Dory Fillet)', 'Fresh Seafood', 28.00, '无刺爽滑适合番茄与菌汤锅', 'https://images.unsplash.com/photo-1519708227418-c8fd9a32b7a2?auto=format&fit=crop&w=500&q=80', 1),
                ('鲜美带子皇 (Jumbo Scallops)', 'Fresh Seafood', 46.00, '饱满大颗带子涮煮 2 分钟即食', 'https://images.unsplash.com/photo-1626645738196-c2a7c87a8f58?auto=format&fit=crop&w=500&q=80', 1),
                # 4. 滑类丸子
                ('招牌手打鲜虾滑 (Prawn Paste)', 'Paste & Balls', 36.00, '95% 鲜虎虾手工摔打颗粒感足', 'https://images.unsplash.com/photo-1551248429-40975aa4de74?auto=format&fit=crop&w=500&q=80', 1),
                ('爆汁芝士牛肉丸 (Cheese Beef Ball)', 'Paste & Balls', 24.00, '咬开拉丝爆浆芝士浓香弹牙', 'https://images.unsplash.com/photo-1529042410759-befb1204b468?auto=format&fit=crop&w=500&q=80', 1),
                ('黄金响铃卷 (Fried Beancurd Roll)', 'Paste & Balls', 16.00, '涮锅 3 秒吸满汤汁酥软喷香', 'https://images.unsplash.com/photo-1541696432-82c6da8ce7bf?auto=format&fit=crop&w=500&q=80', 1),
                # 5. 鲜蔬豆品
                ('田园蔬菜大拼盘 (Veggie Platter)', 'Veggies & Tofu', 20.00, '油麦菜、娃娃菜、莲藕、甜玉米', 'https://images.unsplash.com/photo-1540420773420-3366772f4999?auto=format&fit=crop&w=500&q=80', 1),
                ('高山菌菇拼盘 (Mushroom Platter)', 'Veggies & Tofu', 18.00, '金针菇、杏鲍菇、鲜香菇三拼', 'https://images.unsplash.com/photo-1504674900247-0877df9cc836?auto=format&fit=crop&w=500&q=80', 1),
                # 6. 主食小料
                ('手工扯面 (Handmade Noodles)', 'Noodles & Sauce', 12.00, '现点现拉劲道爽滑入味', 'https://images.unsplash.com/photo-1569718212165-3a8278d5f624?auto=format&fit=crop&w=500&q=80', 1),
                ('自助小料水果台 (Sauce Bar / Pax)', 'Noodles & Sauce', 6.00, '30+ 种秘制蘸料、水果与甜品任吃', 'https://images.unsplash.com/photo-1546069901-ba9599a7e63c?auto=format&fit=crop&w=500&q=80', 1),
                # 7. 冰爽饮品
                ('古法冰镇酸梅汤 (Sour Plum Juice)', 'Drinks', 9.50, '古法熬制解辣解腻火锅绝配', 'https://images.unsplash.com/photo-1513558161293-cdaf765ed2fd?auto=format&fit=crop&w=500&q=80', 1),
                ('手打暴打柠檬茶 (Iced Lemon Tea)', 'Drinks', 11.50, '香水柠檬现锤清香冰爽', 'https://images.unsplash.com/photo-1556679343-c7306c1976bc?auto=format&fit=crop&w=500&q=80', 1)
            ])

        # 12. 订单主表与明细表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS orders (
                order_id INTEGER PRIMARY KEY AUTOINCREMENT, table_no TEXT NOT NULL, served_by_staff_id INTEGER DEFAULT 1,
                customer_contact TEXT DEFAULT 'guest', subtotal REAL NOT NULL, service_charge REAL NOT NULL,
                sst_tax REAL NOT NULL, grand_total REAL NOT NULL, remarks TEXT DEFAULT '',
                payment_status TEXT DEFAULT 'Unpaid', payment_method TEXT DEFAULT '', discount_amount REAL DEFAULT 0.0,
                receipt_no TEXT DEFAULT '', paid_at TEXT DEFAULT '', created_at TEXT NOT NULL
            )
        ''')
        ensure_column(cursor, 'orders', 'served_by_staff_id', "INTEGER DEFAULT 1")
        ensure_column(cursor, 'orders', 'customer_contact', "TEXT DEFAULT 'guest'")
        ensure_column(cursor, 'orders', 'payment_status', "TEXT DEFAULT 'Unpaid'")
        ensure_column(cursor, 'orders', 'payment_method', "TEXT DEFAULT ''")
        ensure_column(cursor, 'orders', 'discount_amount', "REAL DEFAULT 0.0")
        ensure_column(cursor, 'orders', 'receipt_no', "TEXT DEFAULT ''")
        ensure_column(cursor, 'orders', 'paid_at', "TEXT DEFAULT ''")

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, item_id INTEGER NOT NULL,
                item_name TEXT NOT NULL, qty INTEGER NOT NULL, unit_price REAL NOT NULL, line_total REAL NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(order_id)
            )
        ''')

        # 13. 已结账收据归档表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS receipts (
                receipt_no TEXT PRIMARY KEY, table_no TEXT NOT NULL, cashier_name TEXT NOT NULL,
                customer_contact TEXT DEFAULT 'guest', subtotal REAL NOT NULL, service_charge REAL NOT NULL,
                sst_tax REAL NOT NULL, discount_amount REAL DEFAULT 0.0, voucher_code TEXT DEFAULT '',
                net_payable REAL NOT NULL, payment_method TEXT NOT NULL, amount_tendered REAL DEFAULT 0.0,
                change_due REAL DEFAULT 0.0, points_earned INTEGER DEFAULT 0, paid_at TEXT NOT NULL
            )
        ''')
        ensure_column(cursor, 'receipts', 'customer_contact', "TEXT DEFAULT 'guest'")
        ensure_column(cursor, 'receipts', 'points_earned', "INTEGER DEFAULT 0")

        conn.commit()

init_db()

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


# ==========================================================
# 前端 1：顾客商业级正式扫码点餐端 (/order)
# 无任何假测试按钮，支持正式登录/注册/退出、RM 1 = 1 积分明细、7 大分类图文菜单
# ==========================================================
CUSTOMER_MOBILE_HTML = r'''
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover" />
  <title>SmarterPot • 臻享火锅扫码点餐</title>
  <style>
    :root { --brand: #C81E1E; --ink: #111827; --muted: #6B7280; --bg: #F3F4F6; --line: #E5E7EB; --green: #15803D; }
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", Roboto, "PingFang SC", sans-serif; -webkit-tap-highlight-color: transparent; }
    html, body { margin: 0; padding: 0; height: 100%; background: #E5E7EB; color: var(--ink); overflow: hidden; }

    .app { display: flex; flex-direction: column; height: 100dvh; max-width: 520px; margin: 0 auto; background: #fff; box-shadow: 0 0 36px rgba(0,0,0,0.12); position: relative; }

    .topbar { background: linear-gradient(135deg, #111827 0%, #7F1D1D 62%, #C81E1E 100%); color: #fff; padding: 10px 14px; flex-shrink: 0; }
    .top-row { display: flex; justify-content: space-between; align-items: center; gap: 6px; }
    .brand-wrap { display: flex; align-items: center; gap: 8px; }
    .brand-logo { width: 32px; height: 32px; border-radius: 10px; background: rgba(255,255,255,0.16); display: flex; align-items: center; justify-content: center; font-size: 18px; }
    .brand-title { font-size: 15.5px; font-weight: 900; }
    .table-select { background: rgba(255,255,255,0.18); color: #fff; border: 1px solid rgba(255,255,255,0.32); border-radius: 8px; padding: 4px 7px; font-size: 11px; font-weight: 800; outline: none; }
    .table-select option { color: #111; }
    .member-btn { background: rgba(254, 240, 138, 0.18); border: 1px solid #FDE047; color: #FEF08A; padding: 4px 10px; border-radius: 16px; font-size: 11px; font-weight: 800; cursor: pointer; white-space: nowrap; }

    .search-bar { display: flex; gap: 6px; margin-top: 8px; }
    .search-input { flex: 1; background: rgba(255,255,255,0.95); border: none; border-radius: 10px; padding: 7px 11px; font-size: 12.5px; outline: none; color: #111; }
    .svc-strip { display: flex; gap: 6px; padding: 6px 12px; background: #fff; border-bottom: 1px solid var(--line); overflow-x: auto; flex-shrink: 0; }
    .svc-strip::-webkit-scrollbar { display: none; }
    .svc-chip { border: 1px solid #E5E7EB; background: #F9FAFB; color: #374151; border-radius: 14px; padding: 4px 10px; font-size: 11px; font-weight: 700; white-space: nowrap; cursor: pointer; }

    .soup-strip { background: #FEF2F2; border-bottom: 1px solid #FECACA; color: var(--brand); padding: 6px 14px; font-size: 11.5px; font-weight: 700; display: flex; justify-content: space-between; align-items: center; flex-shrink: 0; }
    .soup-strip.ok { background: #ECFDF5; border-color: #A7F3D0; color: #065F46; }
    .soup-strip.skip { background: #F1F5F9; border-color: #CBD5E1; color: #475569; }
    .soup-pill { background: currentColor; padding: 2px 8px; border-radius: 10px; font-size: 10px; }
    .soup-pill span { color: #fff; }

    .main-area { flex: 1; overflow: hidden; position: relative; background: var(--bg); }
    .tab-page { display: none; height: 100%; }
    .tab-page.active { display: flex; flex-direction: column; }

    .menu-split { display: flex; height: 100%; overflow: hidden; }
    .cat-rail { width: 84px; background: #F3F4F6; overflow-y: auto; flex-shrink: 0; border-right: 1px solid var(--line); padding-bottom: 90px; }
    .cat-rail::-webkit-scrollbar { display: none; }
    .cat-item { width: 100%; border: none; background: transparent; padding: 12px 5px; text-align: center; font-size: 11px; font-weight: 700; color: #4B5563; cursor: pointer; position: relative; display: flex; flex-direction: column; align-items: center; gap: 3px; }
    .cat-item.active { background: #fff; color: var(--brand); font-weight: 900; }
    .cat-item.active::before { content: ""; position: absolute; left: 0; top: 10px; bottom: 10px; width: 4px; background: var(--brand); border-radius: 0 4px 4px 0; }
    .cat-ico { font-size: 17px; }

    .dish-scroll { flex: 1; overflow-y: auto; background: #fff; padding: 10px 12px 100px; }
    .promo-banner {
      background: linear-gradient(90deg, #18181B, #7F1D1D); color: #fff; border-radius: 12px;
      padding: 10px 12px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center;
    }
    .promo-banner b { font-size: 12px; color: #FDE047; display: block; }
    .promo-banner small { font-size: 10.5px; opacity: 0.9; }
    .cat-heading { font-size: 13px; font-weight: 900; color: var(--ink); margin: 4px 0 6px; display: flex; justify-content: space-between; align-items: center; }

    .dish-card { display: flex; gap: 10px; padding: 10px 0; border-bottom: 1px solid #F3F4F6; }
    .dish-thumb { width: 86px; height: 86px; border-radius: 12px; overflow: hidden; background: linear-gradient(135deg, #FEE2E2, #FEF3C7); flex-shrink: 0; position: relative; display: flex; align-items: center; justify-content: center; font-size: 28px; }
    .dish-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; position: absolute; inset: 0; }
    .dish-tag { position: absolute; top: 5px; left: 5px; background: rgba(200,30,30,0.92); color: #fff; font-size: 9px; font-weight: 800; padding: 2px 5px; border-radius: 5px; z-index: 2; }
    .dish-body { flex: 1; display: flex; flex-direction: column; justify-content: space-between; min-width: 0; }
    .dish-name { font-size: 13.5px; font-weight: 800; color: var(--ink); line-height: 1.25; margin: 0 0 3px; }
    .dish-desc { font-size: 11px; color: var(--muted); margin: 0; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
    .dish-foot { display: flex; justify-content: space-between; align-items: center; margin-top: 6px; }
    .dish-price { font-size: 15px; font-weight: 900; color: var(--brand); }
    .dish-price small { font-size: 10px; font-weight: 700; margin-right: 1px; }
    .spec-btn { background: var(--brand); color: #fff; border: none; border-radius: 16px; padding: 5px 11px; font-size: 11.5px; font-weight: 800; cursor: pointer; position: relative; }
    .spec-badge { position: absolute; top: -6px; right: -5px; background: #111827; color: #FDE047; font-size: 10px; font-weight: 900; min-width: 17px; height: 17px; border-radius: 9px; display: inline-flex; align-items: center; justify-content: center; padding: 0 4px; border: 1.5px solid #fff; }

    .stepper { display: flex; align-items: center; gap: 7px; }
    .step-btn { width: 25px; height: 25px; border-radius: 50%; border: none; font-size: 15px; font-weight: 900; display: flex; align-items: center; justify-content: center; cursor: pointer; }
    .step-add { background: var(--brand); color: #fff; }
    .step-sub { background: #fff; color: var(--brand); border: 1.5px solid var(--brand); }
    .step-num { font-size: 13px; font-weight: 900; min-width: 16px; text-align: center; }

    .fab-cart { position: absolute; right: 14px; bottom: 70px; z-index: 35; background: #111827; color: #fff; border: 2px solid var(--brand); border-radius: 30px; padding: 9px 14px; display: flex; align-items: center; gap: 7px; box-shadow: 0 8px 22px rgba(17,24,39,0.32); cursor: pointer; font-weight: 800; font-size: 12.5px; }
    .fab-badge { background: var(--brand); color: #fff; font-size: 11px; font-weight: 900; min-width: 20px; height: 20px; border-radius: 10px; display: inline-flex; align-items: center; justify-content: center; padding: 0 5px; }

    .scroll-pad { flex: 1; overflow-y: auto; padding: 14px 14px 86px; }

    .vip-card { border-radius: 18px; padding: 18px; color: #fff; margin-bottom: 14px; box-shadow: 0 8px 24px rgba(0,0,0,0.16); }
    .tier-Silver { background: linear-gradient(135deg, #475569 0%, #94A3B8 100%); }
    .tier-Gold { background: linear-gradient(135deg, #92400E 0%, #D97706 55%, #F59E0B 100%); }
    .tier-Platinum { background: linear-gradient(135deg, #1E3A8A 0%, #3B82F6 60%, #60A5FA 100%); }
    .tier-BlackGold { background: linear-gradient(135deg, #09090B 0%, #27272A 60%, #713F12 100%); border: 1.5px solid #FACC15; }
    .tier-Guest { background: linear-gradient(135deg, #1F2937 0%, #374151 100%); }
    .vip-badge { display: inline-block; background: rgba(255,255,255,0.2); padding: 3px 10px; border-radius: 12px; font-size: 11px; font-weight: 900; }
    .tier-BlackGold .vip-badge { background: #FACC15; color: #111; }
    .prog-track { height: 7px; background: rgba(255,255,255,0.22); border-radius: 6px; overflow: hidden; margin: 8px 0 4px; }
    .prog-fill { height: 100%; background: #FDE047; border-radius: 6px; }

    .mem-subtabs { display: flex; gap: 6px; margin-bottom: 12px; }
    .mem-subtab { flex: 1; padding: 8px; border-radius: 10px; border: 1px solid #E5E7EB; background: #fff; font-size: 12px; font-weight: 800; color: #4B5563; cursor: pointer; }
    .mem-subtab.active { background: #111827; color: #fff; border-color: #111827; }

    .reward-card { background: #fff; border-radius: 14px; padding: 11px; margin-bottom: 10px; display: flex; gap: 11px; align-items: center; box-shadow: 0 2px 8px rgba(0,0,0,0.04); }
    .reward-card img { width: 68px; height: 68px; border-radius: 10px; object-fit: cover; flex-shrink: 0; background: #FEE2E2; }
    .tier-req { display: inline-block; font-size: 9.5px; font-weight: 800; padding: 2px 6px; border-radius: 6px; background: #FEF3C7; color: #92400E; margin-left: 4px; }
    .voucher-pill { background: #ECFDF5; border: 1px dashed #10B981; color: #065F46; padding: 9px 12px; border-radius: 10px; margin-bottom: 8px; font-size: 12px; font-weight: 700; display: flex; justify-content: space-between; align-items: center; }
    .pts-log-row { background: #fff; border-radius: 10px; padding: 10px 12px; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; box-shadow: 0 1px 4px rgba(0,0,0,0.04); }

    .bottom-nav { height: 58px; background: #fff; border-top: 1px solid var(--line); display: flex; flex-shrink: 0; }
    .nav-btn { flex: 1; border: none; background: transparent; display: flex; flex-direction: column; align-items: center; justify-content: center; font-size: 10.5px; font-weight: 700; color: var(--muted); cursor: pointer; }
    .nav-btn.active { color: var(--brand); }
    .nav-btn .ico { font-size: 19px; margin-bottom: 2px; }

    .backdrop { position: fixed; inset: 0; background: rgba(17,24,39,0.62); backdrop-filter: blur(3px); display: none; align-items: center; justify-content: center; z-index: 100; padding: 16px; }
    .backdrop.show { display: flex; }
    .backdrop.sheet { align-items: flex-end; padding: 0; }
    .modal-card { background: #fff; width: 100%; max-width: 380px; border-radius: 20px; padding: 22px; text-align: center; }
    .sheet-card { background: #fff; width: 100%; max-width: 520px; border-radius: 22px 22px 0 0; padding: 16px 16px 24px; max-height: 85dvh; display: flex; flex-direction: column; }
    .sheet-handle { width: 38px; height: 4px; background: #D1D5DB; border-radius: 4px; margin: 0 auto 12px; }
    .modal-card h2 { margin: 0 0 8px; font-size: 17px; font-weight: 900; }
    .modal-card p { margin: 0 0 14px; font-size: 12.5px; color: #4B5563; line-height: 1.45; }
    .btn-row { display: flex; gap: 10px; margin-top: 12px; }
    .btn-red { flex: 1; padding: 11px; border: none; border-radius: 12px; background: var(--brand); color: #fff; font-weight: 800; font-size: 13px; cursor: pointer; }
    .btn-red:disabled { background: #CBD5E1; cursor: not-allowed; }
    .btn-green { flex: 1; padding: 11px; border: none; border-radius: 12px; background: var(--green); color: #fff; font-weight: 800; font-size: 13px; cursor: pointer; }
    .btn-gray { flex: 1; padding: 11px; border: 1px solid #D1D5DB; border-radius: 12px; background: #F8FAFC; color: #334155; font-weight: 800; font-size: 13px; cursor: pointer; }
    .input-box { width: 100%; padding: 10px 12px; border: 1px solid #D1D5DB; border-radius: 10px; font-size: 13px; margin-bottom: 9px; outline: none; }

    .auth-tabs { display: flex; background: #F3F4F6; border-radius: 10px; padding: 3px; margin-bottom: 14px; }
    .auth-tab { flex: 1; border: none; background: transparent; padding: 7px; border-radius: 8px; font-weight: 800; font-size: 12.5px; cursor: pointer; color: #6B7280; }
    .auth-tab.active { background: #fff; color: var(--brand); box-shadow: 0 1px 4px rgba(0,0,0,0.08); }

    .opt-group { text-align: left; margin-bottom: 12px; }
    .opt-label { font-size: 12px; font-weight: 800; color: #374151; margin-bottom: 6px; }
    .opt-pills { display: flex; flex-wrap: wrap; gap: 8px; }
    .opt-pill { padding: 7px 12px; border: 1.5px solid #E5E7EB; border-radius: 10px; background: #fff; font-size: 12px; font-weight: 700; cursor: pointer; color: #374151; }
    .opt-pill.active { border-color: var(--brand); background: #FEF2F2; color: var(--brand); }

    .cart-scroll { overflow-y: auto; flex: 1; margin: 8px 0; border-top: 1px solid #F3F4F6; border-bottom: 1px solid #F3F4F6; padding: 6px 0; }
    .cart-line { display: flex; justify-content: space-between; align-items: center; padding: 8px 0; border-bottom: 1px dashed #F3F4F6; font-size: 13px; }
    .bill-line { display: flex; justify-content: space-between; font-size: 12.5px; color: #4B5563; margin: 3px 0; }
    .bill-grand { display: flex; justify-content: space-between; font-size: 17px; font-weight: 900; color: var(--brand); margin: 8px 0 12px; }
    .pm-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 10px 0; }
    .pm-opt { padding: 10px 4px; border: 2px solid #E5E7EB; border-radius: 10px; background: #fff; font-weight: 800; font-size: 11.5px; cursor: pointer; }
    .pm-opt.active { border-color: var(--green); background: #F0FDF4; color: var(--green); }
    .toast { position: fixed; top: 64px; left: 50%; transform: translateX(-50%); background: rgba(17,24,39,0.94); color: #fff; padding: 9px 16px; border-radius: 20px; font-size: 12px; font-weight: 700; z-index: 250; display: none; max-width: 88vw; text-align: center; }
  </style>
</head>
<body>
  <div class="toast" id="toast"></div>

  <div class="app">
    <div class="topbar">
      <div class="top-row">
        <div class="brand-wrap">
          <div class="brand-logo">🍲</div>
          <div class="brand-title">SmarterPot</div>
        </div>
        <div style="display:flex; align-items:center; gap:6px;">
          <select class="table-select" id="tableSelect" onchange="loadOrders()">
            <option>Table A01</option><option>Table A02</option><option>Table A03</option>
            <option>Table B01</option><option>Table B02</option><option>VIP Room 1</option><option>VIP Room 2</option>
          </select>
          <button class="member-btn" id="memberBtn" onclick="openModal('loginModal')">会员登录</button>
        </div>
      </div>
      <div class="search-bar" id="searchBarWrap">
        <input class="search-input" id="searchInput" placeholder="🔍 搜索菜品（如：肥牛、虎虾、虾滑、酸梅汤）..." oninput="renderMenu()" />
      </div>
    </div>

    <div class="svc-strip" id="svcStrip">
      <button class="svc-chip" onclick="sendAlert('Refill Soup')">🍲 呼叫加汤</button>
      <button class="svc-chip" onclick="sendAlert('Tissue / Apron')">🧻 纸巾/围裙</button>
      <button class="svc-chip" onclick="sendAlert('Call Waiter')">🔔 呼叫服务员</button>
      <button class="svc-chip" onclick="sendAlert('Request Bill')">💳 呼叫买单</button>
    </div>

    <div class="soup-strip" id="soupStrip">
      <span id="soupStripText">🔥 第一步：请先挑选火锅锅底</span>
      <span class="soup-pill"><span id="soupBadge">未选锅底</span></span>
    </div>

    <div class="main-area">
      <!-- 页面 1：商业点菜页 -->
      <div class="tab-page active" id="secMenu">
        <div class="menu-split">
          <div class="cat-rail" id="catRail"></div>
          <div class="dish-scroll">
            <div class="promo-banner">
              <div>
                <b>👑 正式会员礼遇 • 消费 RM 1 = 1 积分</b>
                <small>实付结账自动返分 • 黑金 VIP 最高享 12% 折扣</small>
              </div>
              <span style="font-size:20px;">🔥</span>
            </div>
            <div class="cat-heading"><span id="activeCatTitle">🍲 精选锅底</span><span style="font-size:11px; color:#9CA3AF; font-weight:600;" id="catCount"></span></div>
            <div id="menuList">加载中...</div>
          </div>
        </div>
      </div>

      <!-- 页面 2：正式会员中心 (电子卡 + 积分商城 + 我的礼券 + 积分明细) -->
      <div class="tab-page" id="secRewards">
        <div class="scroll-pad">
          <div id="memberCardBox"></div>
          <div class="mem-subtabs">
            <button class="mem-subtab active" id="msShop" onclick="switchMemTab('Shop')">🎁 积分商城</button>
            <button class="mem-subtab" id="msVouchers" onclick="switchMemTab('Vouchers')">🎟️ 我的礼券</button>
            <button class="mem-subtab" id="msPoints" onclick="switchMemTab('Points')">📜 积分明细</button>
          </div>
          <div id="memTabShop"><div id="rewardsList"></div></div>
          <div id="memTabVouchers" style="display:none;"><div id="myVouchersList"></div></div>
          <div id="memTabPoints" style="display:none;"><div id="myPointsHistory"></div></div>
        </div>
      </div>

      <!-- 页面 3：本桌账单与自助买单 -->
      <div class="tab-page" id="secOrders">
        <div class="scroll-pad">
          <div id="unpaidSummaryBox" style="display:none; background:#fff; border-radius:16px; padding:14px; margin-bottom:14px; box-shadow:0 3px 12px rgba(0,0,0,0.06); border:1.5px solid #FECACA;">
            <div style="display:flex; justify-content:space-between; align-items:center;">
              <span style="font-size:13px; font-weight:800; color:#475569;">本桌待结账总额</span>
              <span style="font-size:22px; font-weight:900; color:#C81E1E;" id="unpaidTotalDisplay">RM 0.00</span>
            </div>
            <div id="tierPerkNote" style="font-size:11.5px; color:#15803D; font-weight:700; margin-top:4px;"></div>
            <div class="btn-row" style="margin-top:10px;">
              <button class="btn-gray" style="padding:10px; font-size:12px;" onclick="sendAlert('Request Bill')">🔔 呼叫柜台买单</button>
              <button class="btn-green" style="padding:10px; font-size:12px;" onclick="openSelfPay()">⚡ 手机自助买单</button>
            </div>
          </div>
          <h4 style="margin:0 0 10px; font-size:14.5px;" id="ordersHeading">🧾 本桌下单记录</h4>
          <div id="ordersList" style="color:#6B7280; font-size:13px;">暂无订单记录</div>
        </div>
      </div>
    </div>

    <button class="fab-cart" id="fabCart" onclick="openModal('cartModal')">
      <span>🛒</span>
      <span class="fab-badge" id="fabCount">0</span>
      <span id="fabTotal">RM 0.00</span>
    </button>

    <div class="bottom-nav">
      <button class="nav-btn active" id="navMenu" onclick="switchTab('Menu')"><span class="ico">🍲</span>点菜</button>
      <button class="nav-btn" id="navRewards" onclick="switchTab('Rewards')"><span class="ico">👑</span>会员中心</button>
      <button class="nav-btn" id="navOrders" onclick="switchTab('Orders')"><span class="ico">🧾</span>账单/买单</button>
    </div>
  </div>

  <!-- 规格选择抽屉 (含数量选择) -->
  <div class="backdrop sheet" id="specModal" onclick="if(event.target===this) closeModal('specModal')">
    <div class="sheet-card">
      <div class="sheet-handle"></div>
      <div style="display:flex; gap:12px; align-items:center; margin-bottom:14px;">
        <img id="specImg" src="" style="width:66px; height:66px; border-radius:12px; object-fit:cover; background:#FEE2E2;" />
        <div style="text-align:left; flex:1;">
          <div id="specName" style="font-size:15px; font-weight:900;"></div>
          <div id="specPrice" style="font-size:17px; font-weight:900; color:#C81E1E; margin-top:4px;"></div>
        </div>
        <div class="stepper">
          <button class="step-btn step-sub" onclick="changeSpecQty(-1)">−</button>
          <span class="step-num" id="specQtyVal">1</span>
          <button class="step-btn step-add" onclick="changeSpecQty(1)">+</button>
        </div>
      </div>
      <div id="specOptionsArea"></div>
      <div class="btn-row">
        <button class="btn-gray" onclick="closeModal('specModal')">取消</button>
        <button class="btn-red" onclick="confirmAddSpec()">加入购物车</button>
      </div>
    </div>
  </div>

  <!-- 正式会员登录/注册弹窗 (纯净商业版，无假测试按钮) -->
  <div class="backdrop" id="loginModal">
    <div class="modal-card">
      <div class="auth-tabs">
        <button class="auth-tab active" id="tabLoginBtn" onclick="setAuthMode('login')">会员登录</button>
        <button class="auth-tab" id="tabRegBtn" onclick="setAuthMode('register')">注册新会员</button>
      </div>
      <p id="authSubtitle">正式会员消费 RM 1 = 1 积分，升级享专属折扣；不登录也可直接游客点餐。</p>
      <input class="input-box" id="authContact" placeholder="手机号或电子邮箱" />
      <input class="input-box" id="authName" placeholder="您的称呼 (如 Alex / 陈小姐)" style="display:none;" />
      <input class="input-box" id="authPass" type="password" placeholder="请输入密码 (至少 6 位)" />
      <div id="authErr" style="color:#C81E1E; font-size:12px; font-weight:700; margin-bottom:6px; display:none;"></div>
      <div class="btn-row">
        <button class="btn-gray" onclick="closeModal('loginModal')">游客继续</button>
        <button class="btn-red" id="authSubmitBtn" onclick="submitAuth()">立即登录</button>
      </div>
    </div>
  </div>

  <!-- 未选锅底提醒 -->
  <div class="backdrop" id="soupSkipModal">
    <div class="modal-card">
      <div style="font-size:34px; margin-bottom:6px;">🔥</div>
      <h2>还没选锅底哦！</h2>
      <p>火锅通常先上锅底开煮，确定要跳过锅底直接看配菜吗？</p>
      <div class="btn-row">
        <button class="btn-red" onclick="closeModal('soupSkipModal')">回去选锅底</button>
        <button class="btn-gray" onclick="confirmSkipSoup()">执意跳过</button>
      </div>
    </div>
  </div>

  <!-- 点完一轮锅底询问 -->
  <div class="backdrop" id="soupAgainModal">
    <div class="modal-card">
      <div style="font-size:34px; margin-bottom:6px;">🥘</div>
      <h2>已加入锅底！</h2>
      <p id="soupAgainMsg">是否还需要再点一个锅底，还是直接去点配菜？</p>
      <div class="btn-row">
        <button class="btn-gray" onclick="closeModal('soupAgainModal')">再点一个锅底</button>
        <button class="btn-red" onclick="goMeatTab()">去点配菜</button>
      </div>
    </div>
  </div>

  <!-- 购物车抽屉 -->
  <div class="backdrop sheet" id="cartModal" onclick="if(event.target===this) closeModal('cartModal')">
    <div class="sheet-card">
      <div class="sheet-handle"></div>
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <h3 style="margin:0; font-size:15.5px; font-weight:900;">🛒 已选菜品 (<span id="sheetTable">Table A01</span>)</h3>
        <button style="border:none; background:none; color:#6B7280; font-size:12.5px; font-weight:700; cursor:pointer;" onclick="clearCart()">清空</button>
      </div>
      <div class="cart-scroll" id="cartScroll"><div style="text-align:center; color:#9CA3AF; padding:24px;">购物车还是空的</div></div>
      <input class="input-box" id="remarksInput" placeholder="整单备注（如：先上锅底、不要香菜）" style="margin-bottom:8px;" />
      <div class="bill-line"><span>小计 (Subtotal)</span><span id="cSub">RM 0.00</span></div>
      <div class="bill-line"><span>服务费 (10%) + SST (6%)</span><span id="cTax">RM 0.00</span></div>
      <div class="bill-grand"><span>本轮预计金额</span><span id="cGrand">RM 0.00</span></div>
      <div class="btn-row" style="margin-top:0;">
        <button class="btn-gray" onclick="closeModal('cartModal')">继续加菜</button>
        <button class="btn-red" id="checkoutBtn" disabled onclick="submitOrder()">确认下单</button>
      </div>
    </div>
  </div>

  <!-- 手机自助买单抽屉 -->
  <div class="backdrop sheet" id="selfPayModal" onclick="if(event.target===this) closeModal('selfPayModal')">
    <div class="sheet-card">
      <div class="sheet-handle"></div>
      <h3 style="margin:0 0 10px; font-size:16.5px; font-weight:900;">⚡ 手机自助结账 (<span id="spTable">Table A01</span>)</h3>
      <div style="display:flex; gap:8px; margin-bottom:6px;">
        <input class="input-box" id="spVoucher" placeholder="输入礼券核销码 (可选)" style="margin:0; flex:1;" />
        <button class="btn-gray" style="flex:none; padding:0 14px;" onclick="applySelfVoucher()">抵扣</button>
      </div>
      <div id="spVoucherMsg" style="font-size:12px; font-weight:700; margin-bottom:8px;"></div>
      <div style="font-size:12px; font-weight:800; color:#4B5563;">选择在线支付方式：</div>
      <div class="pm-grid">
        <button class="pm-opt active" onclick="pickSelfPM(this, 'DuitNow QR')">📱 DuitNow QR</button>
        <button class="pm-opt" onclick="pickSelfPM(this, 'TnG eWallet')">🔵 TnG eWallet</button>
        <button class="pm-opt" onclick="pickSelfPM(this, 'Credit Card')">💳 Credit Card</button>
      </div>
      <div class="bill-line"><span>待结账原价</span><span id="spOrig">RM 0.00</span></div>
      <div class="bill-line" style="color:#B45309; font-weight:700;"><span id="spTierLabel">会员等级折扣 (0%)</span><span id="spTierDisc">-RM 0.00</span></div>
      <div class="bill-line" style="color:#15803D;"><span>礼券核销抵扣</span><span id="spDisc">-RM 0.00</span></div>
      <div class="bill-grand"><span>实付金额</span><span id="spNet">RM 0.00</span></div>
      <div style="font-size:11px; color:#6B7280; margin-bottom:10px;" id="spPtsPreview"></div>
      <div class="btn-row" style="margin-top:0;">
        <button class="btn-gray" onclick="closeModal('selfPayModal')">取消</button>
        <button class="btn-green" id="spPayBtn" onclick="confirmSelfPay()">立即确认付款</button>
      </div>
    </div>
  </div>

  <!-- 电子收据 -->
  <div class="backdrop" id="digitalReceiptModal">
    <div class="modal-card" style="text-align:left;">
      <div style="text-align:center; font-size:36px;">✅</div>
      <h2 style="text-align:center; color:#15803D;">付款成功！感谢光临</h2>
      <div id="digitalReceiptBody" style="background:#F8FAFC; border:1px dashed #94A3B8; border-radius:12px; padding:12px; font-size:12.5px; line-height:1.6;"></div>
      <div class="btn-row"><button class="btn-red" onclick="closeModal('digitalReceiptModal')">完成</button></div>
    </div>
  </div>

  <script>
    let menuItems = [];
    const catMeta = [
      { key: 'Soup Base', label: '精选锅底', ico: '🍲' },
      { key: 'Premium Meat', label: '招牌肉类', ico: '🥩' },
      { key: 'Fresh Seafood', label: '鲜活海鲜', ico: '🦐' },
      { key: 'Paste & Balls', label: '滑类丸子', ico: '🍡' },
      { key: 'Veggies & Tofu', label: '鲜蔬豆品', ico: '🥬' },
      { key: 'Noodles & Sauce', label: '主食小料', ico: '🍜' },
      { key: 'Drinks', label: '冰爽饮品', ico: '🧋' }
    ];
    let selectedCat = 'Soup Base', pendingCat = null, skippedSoup = false, orderedSoupOnce = false;
    let authMode = 'login', currentCustomer = null, currentUnpaidTotal = 0;
    let selfPayPM = 'DuitNow QR', selfVoucherCode = '', selfVoucherDisc = 0;
    const cart = {};
    let specItem = null, specSelections = {}, specQty = 1;

    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('table')) {
      const sel = document.getElementById('tableSelect');
      for (const opt of sel.options) {
        if (opt.value.toLowerCase() === urlParams.get('table').toLowerCase()) sel.value = opt.value;
      }
    }

    function showToast(msg) { const t = document.getElementById('toast'); t.innerText = msg; t.style.display = 'block'; setTimeout(() => { t.style.display = 'none'; }, 3500); }
    function openModal(id) {
      if (id === 'cartModal') { document.getElementById('sheetTable').innerText = document.getElementById('tableSelect').value; renderCartSheet(); }
      if (id === 'loginModal') { document.getElementById('authErr').style.display = 'none'; }
      document.getElementById(id).classList.add('show');
    }
    function closeModal(id) { document.getElementById(id).classList.remove('show'); }

    function switchTab(tab) {
      ['Menu', 'Rewards', 'Orders'].forEach(t => {
        document.getElementById('sec' + t).classList.toggle('active', t === tab);
        document.getElementById('nav' + t).classList.toggle('active', t === tab);
      });
      ['soupStrip', 'fabCart', 'searchBarWrap', 'svcStrip'].forEach(id => {
        document.getElementById(id).style.display = tab === 'Menu' ? 'flex' : 'none';
      });
      if (tab === 'Rewards') loadRewards();
      if (tab === 'Orders') loadOrders();
    }

    function switchMemTab(sub) {
      ['Shop', 'Vouchers', 'Points'].forEach(s => {
        document.getElementById('memTab' + s).style.display = s === sub ? 'block' : 'none';
        document.getElementById('ms' + s).classList.toggle('active', s === sub);
      });
    }

    function setAuthMode(mode) {
      authMode = mode;
      document.getElementById('tabLoginBtn').classList.toggle('active', mode === 'login');
      document.getElementById('tabRegBtn').classList.toggle('active', mode === 'register');
      document.getElementById('authName').style.display = mode === 'register' ? 'block' : 'none';
      document.getElementById('authSubmitBtn').innerText = mode === 'register' ? '注册并登录' : '立即登录';
      document.getElementById('authSubtitle').innerText = mode === 'register'
        ? '注册成为正式会员，结账实付 RM 1 = 1 积分，累计满 RM300 自动升级黄金会员。'
        : '正式会员消费 RM 1 = 1 积分，升级享专属折扣；不登录也可直接游客点餐。';
      document.getElementById('authErr').style.display = 'none';
    }

    async function submitAuth() {
      const contact = document.getElementById('authContact').value.trim();
      const password = document.getElementById('authPass').value.trim();
      const name = document.getElementById('authName').value.trim();
      const errEl = document.getElementById('authErr');

      if (contact.length < 5 || password.length < 6) {
        errEl.innerText = '请输入有效手机号/邮箱及至少 6 位密码';
        errEl.style.display = 'block';
        return;
      }

      const res = await fetch('/api/customer/auth', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: authMode, contact, password, name })
      });
      const d = await res.json();
      if (res.ok) {
        currentCustomer = d.customer;
        localStorage.setItem('sp_member_contact', currentCustomer.contact);
        document.getElementById('authPass').value = '';
        updateMemberUI();
        closeModal('loginModal');
        showToast(`✅ 欢迎回来，${currentCustomer.display_name} (${currentCustomer.tier_cn})`);
        loadRewards();
        loadOrders();
      } else {
        errEl.innerText = d.message || '账号或密码错误';
        errEl.style.display = 'block';
      }
    }

    function logoutCustomer() {
      currentCustomer = null;
      localStorage.removeItem('sp_member_contact');
      updateMemberUI();
      loadRewards();
      loadOrders();
      showToast('已安全退出会员账号');
    }

    function updateMemberUI() {
      document.getElementById('memberBtn').innerText = currentCustomer ? `${currentCustomer.tier} • ${currentCustomer.points}分` : '会员登录';
      renderMemberCard();
    }

    function renderMemberCard() {
      const box = document.getElementById('memberCardBox');
      if (!currentCustomer) {
        box.innerHTML = `<div class="vip-card tier-Guest"><div style="display:flex; justify-content:space-between; align-items:center;"><div><div style="font-size:16px; font-weight:900;">您当前为游客模式</div><div style="font-size:11.5px; opacity:0.85; margin-top:4px;">登录正式会员享 RM 1 = 1 积分 • 最高 12% 折扣</div></div><button class="member-btn" onclick="openModal('loginModal')">登录 / 注册</button></div></div>`;
        return;
      }
      const c = currentCustomer, tierClass = 'tier-' + c.tier.replace(/\s+/g, ''), pct = Math.round((c.progress || 0) * 100);
      const nextText = c.next_tier
        ? `累计消费 RM ${Number(c.total_spent).toFixed(0)} / RM ${c.next_threshold}（再消费 RM ${Math.max(0, c.next_threshold - c.total_spent).toFixed(0)} 升 ${c.next_tier}）`
        : `累计消费 RM ${Number(c.total_spent).toFixed(0)} • 已达最高黑金 VIP 等级`;

      box.innerHTML = `
        <div class="vip-card ${tierClass}">
          <div style="display:flex; justify-content:space-between; align-items:flex-start;">
            <div>
              <span class="vip-badge">👑 ${c.tier.toUpperCase()} • ${c.tier_cn}</span>
              <div style="font-size:18px; font-weight:900; margin-top:8px;">${c.display_name}</div>
              <div style="font-size:11px; opacity:0.85;">正式账号: ${c.contact}</div>
            </div>
            <div style="text-align:right;">
              <div style="font-size:11px; opacity:0.85;">可用积分</div>
              <div style="font-size:28px; font-weight:900; color:#FDE047; line-height:1.1;">${c.points}</div>
            </div>
          </div>
          <div style="display:flex; gap:8px; margin-top:12px; font-size:11px; font-weight:800;">
            <span style="background:rgba(0,0,0,0.22); padding:4px 8px; border-radius:8px;">💎 买单享 ${c.discount_pct}% 折扣</span>
            <span style="background:rgba(0,0,0,0.22); padding:4px 8px; border-radius:8px;">🪙 实付 RM 1 = 1 积分</span>
          </div>
          <div class="prog-track"><div class="prog-fill" style="width:${pct}%;"></div></div>
          <div style="display:flex; justify-content:space-between; align-items:center; font-size:10.5px; opacity:0.9;">
            <span>${nextText}</span>
            <button onclick="logoutCustomer()" style="background:rgba(255,255,255,0.2); border:none; color:#fff; padding:4px 9px; border-radius:8px; font-size:10.5px; font-weight:800; cursor:pointer;">退出登录</button>
          </div>
        </div>`;
    }

    async function sendAlert(type) {
      const table = document.getElementById('tableSelect').value;
      await fetch('/api/pos/table-alert', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ table_no: table, alert_type: type }) });
      const labels = { 'Refill Soup': '🍲 已通知加汤！', 'Tissue / Apron': '🧻 已通知送纸巾/围裙！', 'Request Bill': '💳 已通知收银台！', 'Call Waiter': '🔔 已呼叫服务员！' };
      showToast(labels[type] || '已发送呼叫');
    }

    async function loadMenu() {
      const res = await fetch('/api/pos/menu'); const d = await res.json();
      menuItems = d.items || []; renderCats(); renderMenu();
    }

    function getSoupCount() { return Object.values(cart).filter(x => x.category === 'Soup Base').reduce((s, x) => s + x.qty, 0); }
    function getItemTotalQty(itemId) { return Object.values(cart).filter(x => x.item_id == itemId).reduce((s, x) => s + x.qty, 0); }

    function updateSoupStrip() {
      const cnt = getSoupCount(), strip = document.getElementById('soupStrip'), text = document.getElementById('soupStripText'), badge = document.getElementById('soupBadge');
      strip.classList.remove('ok', 'skip');
      if (cnt > 0 || orderedSoupOnce) { strip.classList.add('ok'); text.innerText = '✅ 锅底已就绪，请尽情挑选配菜'; badge.innerText = `已选 ${cnt} 份锅底`; }
      else if (skippedSoup) { strip.classList.add('skip'); text.innerText = '已跳过锅底（可随时切回补点）'; badge.innerText = '已跳过'; }
      else { text.innerText = '🔥 第一步：请先挑选火锅锅底'; badge.innerText = '未选锅底'; }
    }

    function clickCategory(cat) {
      document.getElementById('searchInput').value = '';
      if (cat !== 'Soup Base' && getSoupCount() === 0 && !orderedSoupOnce && !skippedSoup) { pendingCat = cat; openModal('soupSkipModal'); return; }
      selectedCat = cat; renderCats(); renderMenu();
    }
    function confirmSkipSoup() { skippedSoup = true; closeModal('soupSkipModal'); if (pendingCat) { selectedCat = pendingCat; pendingCat = null; } updateSoupStrip(); renderCats(); renderMenu(); }
    function goMeatTab() { closeModal('soupAgainModal'); selectedCat = 'Premium Meat'; renderCats(); renderMenu(); }

    function renderCats() {
      document.getElementById('catRail').innerHTML = catMeta.map(c =>
        `<button class="cat-item ${c.key === selectedCat ? 'active' : ''}" onclick="clickCategory('${c.key}')"><span class="cat-ico">${c.ico}</span><span>${c.label}</span></button>`
      ).join('');
    }

    function renderMenu() {
      const kw = document.getElementById('searchInput').value.trim().toLowerCase();
      let list = kw ? menuItems.filter(m => m.name.toLowerCase().includes(kw) || m.description.toLowerCase().includes(kw)) : menuItems.filter(m => m.category === selectedCat);
      const meta = catMeta.find(c => c.key === selectedCat) || catMeta[0];
      document.getElementById('activeCatTitle').innerText = kw ? `🔍 搜索：“${kw}”` : `${meta.ico} ${meta.label}`;
      document.getElementById('catCount').innerText = `共 ${list.length} 款`;
      if (list.length === 0) { document.getElementById('menuList').innerHTML = '<div style="text-align:center; color:#9CA3AF; padding:32px; font-size:13px;">没有找到相关菜品</div>'; return; }

      document.getElementById('menuList').innerHTML = list.map((i, idx) => {
        const q = getItemTotalQty(i.item_id);
        return `
          <div class="dish-card">
            <div class="dish-thumb">🍲<img src="${i.image_url}" alt="${i.name}" onerror="this.style.display='none'" />${idx === 0 && !kw ? '<span class="dish-tag">招牌</span>' : ''}</div>
            <div class="dish-body">
              <div><h3 class="dish-name">${i.name}</h3><p class="dish-desc">${i.description}</p></div>
              <div class="dish-foot">
                <div class="dish-price"><small>RM</small>${Number(i.price).toFixed(2)}</div>
                <button class="spec-btn" onclick="openSpecModal(${i.item_id})">选规格 +${q > 0 ? `<span class="spec-badge">${q}</span>` : ''}</button>
              </div>
            </div>
          </div>`;
      }).join('');
    }

    function openSpecModal(itemId) {
      specItem = menuItems.find(m => m.item_id == itemId);
      if (!specItem) return;
      specQty = 1;
      document.getElementById('specQtyVal').innerText = '1';
      document.getElementById('specImg').src = specItem.image_url;
      document.getElementById('specName').innerText = specItem.name;

      let groups = [];
      if (specItem.category === 'Soup Base') {
        groups = [{ key: 'pot', label: '选择锅型', opts: ['鸳鸯双拼锅', '四宫格锅', '单味大锅'] }, { key: 'spice', label: '辣度/口味', opts: ['标准原味', '微辣', '中辣', '特辣', '免辣'] }];
      } else if (specItem.category === 'Drinks') {
        groups = [{ key: 'ice', label: '冰度', opts: ['正常冰', '少冰', '去冰'] }, { key: 'sugar', label: '甜度', opts: ['正常糖', '少糖'] }];
      } else if (specItem.category === 'Noodles & Sauce') {
        groups = [{ key: 'note', label: '出品要求', opts: ['标准出品', '现拉宽面', '现拉细面'] }];
      } else {
        groups = [{ key: 'portion', label: '选择份量 (半份享55折)', opts: ['整份 (Full)', '半份 (Half -55%)'] }, { key: 'note', label: '特别要求', opts: ['标准出品', '切薄一点', '分开放'] }];
      }
      specSelections = {};
      groups.forEach(g => { specSelections[g.key] = g.opts[0]; });
      document.getElementById('specOptionsArea').innerHTML = groups.map(g => `
        <div class="opt-group"><div class="opt-label">${g.label}</div><div class="opt-pills">
          ${g.opts.map((o, idx) => `<button class="opt-pill ${idx === 0 ? 'active' : ''}" onclick="pickSpec(this, '${g.key}', '${o}')">${o}</button>`).join('')}
        </div></div>`).join('');
      updateSpecPrice();
      openModal('specModal');
    }

    function changeSpecQty(d) { specQty = Math.max(1, specQty + d); document.getElementById('specQtyVal').innerText = specQty; updateSpecPrice(); }
    function pickSpec(btn, key, val) { specSelections[key] = val; btn.parentElement.querySelectorAll('.opt-pill').forEach(b => b.classList.remove('active')); btn.classList.add('active'); updateSpecPrice(); }
    function updateSpecPrice() {
      if (!specItem) return;
      const isHalf = (specSelections.portion || '').includes('半份');
      const unit = isHalf ? +(specItem.price * 0.55).toFixed(2) : Number(specItem.price);
      document.getElementById('specPrice').innerText = `RM ${(unit * specQty).toFixed(2)}` + (isHalf ? ' (半份价)' : '');
    }

    function confirmAddSpec() {
      if (!specItem) return;
      const isHalf = (specSelections.portion || '').includes('半份');
      const unitPrice = isHalf ? +(specItem.price * 0.55).toFixed(2) : Number(specItem.price);
      const variantStr = Object.values(specSelections).join(' / ');
      const cartKey = `${specItem.item_id}__${variantStr}`;
      if (!cart[cartKey]) cart[cartKey] = { item_id: specItem.item_id, name: specItem.name, category: specItem.category, variant: variantStr, is_half: isHalf, unit_price: unitPrice, qty: 0 };
      cart[cartKey].qty += specQty;

      const addedCat = specItem.category, addedName = specItem.name;
      closeModal('specModal'); updateSoupStrip(); renderMenu(); updateFab(); renderCartSheet();
      if (addedCat === 'Soup Base') {
        document.getElementById('soupAgainMsg').innerText = `已选 ${getSoupCount()} 份锅底（刚加：${addedName}）。是否再点一个锅底，还是直接去点配菜？`;
        openModal('soupAgainModal');
      } else { showToast(`已加入 ${specQty} 份：${addedName}`); }
    }

    function changeCartQty(key, delta) { if (!cart[key]) return; cart[key].qty += delta; if (cart[key].qty <= 0) delete cart[key]; updateSoupStrip(); renderMenu(); updateFab(); renderCartSheet(); }
    function clearCart() { Object.keys(cart).forEach(k => delete cart[k]); updateSoupStrip(); renderMenu(); updateFab(); renderCartSheet(); }

    function updateFab() {
      let count = 0, sub = 0;
      for (const item of Object.values(cart)) { count += item.qty; sub += item.unit_price * item.qty; }
      document.getElementById('fabCount').innerText = count;
      document.getElementById('fabTotal').innerText = 'RM ' + (sub * 1.16).toFixed(2);
    }

    function renderCartSheet() {
      const keys = Object.keys(cart), box = document.getElementById('cartScroll');
      if (keys.length === 0) {
        box.innerHTML = '<div style="text-align:center; color:#9CA3AF; padding:24px;">购物车还是空的</div>';
        document.getElementById('cSub').innerText = 'RM 0.00'; document.getElementById('cTax').innerText = 'RM 0.00'; document.getElementById('cGrand').innerText = 'RM 0.00';
        document.getElementById('checkoutBtn').disabled = true; return;
      }
      let sub = 0;
      box.innerHTML = keys.map(k => {
        const it = cart[k], line = it.unit_price * it.qty; sub += line;
        const safeKey = k.replace(/'/g, "\\'");
        return `<div class="cart-line"><div style="flex:1; padding-right:8px;"><b>${it.name}</b><div style="font-size:11px; color:#6B7280;">${it.variant}</div><small style="color:#C81E1E; font-weight:700;">RM ${line.toFixed(2)}</small></div>
          <div class="stepper"><button class="step-btn step-sub" onclick="changeCartQty('${safeKey}', -1)">−</button><span class="step-num">${it.qty}</span><button class="step-btn step-add" onclick="changeCartQty('${safeKey}', 1)">+</button></div></div>`;
      }).join('');
      const tax = +(sub * 0.16).toFixed(2);
      document.getElementById('cSub').innerText = 'RM ' + sub.toFixed(2); document.getElementById('cTax').innerText = 'RM ' + tax.toFixed(2);
      document.getElementById('cGrand').innerText = 'RM ' + (sub + tax).toFixed(2); document.getElementById('checkoutBtn').disabled = false;
    }

    async function submitOrder() {
      const btn = document.getElementById('checkoutBtn');
      const items = Object.values(cart).map(x => ({ item_id: x.item_id, qty: x.qty, variant: x.variant, is_half: x.is_half }));
      if (items.length === 0) return;
      btn.disabled = true; btn.innerText = '下单中...';
      try {
        if (getSoupCount() > 0) orderedSoupOnce = true;
        const res = await fetch('/api/pos/orders', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            table_no: document.getElementById('tableSelect').value,
            customer_contact: currentCustomer ? currentCustomer.contact : 'guest',
            remarks: document.getElementById('remarksInput').value,
            items: items
          })
        });
        const d = await res.json();
        if (res.ok) {
          clearCart(); document.getElementById('remarksInput').value = ''; closeModal('cartModal');
          showToast(`✅ 下单成功 #POS-${String(d.order_id).padStart(4, '0')}！结账时实付 RM 1 = 1 积分`);
        } else { showToast('❌ 下单失败: ' + (d.message || '错误')); btn.disabled = false; }
      } catch (e) { showToast('❌ 网络异常'); btn.disabled = false; }
      finally { btn.innerText = '确认下单'; }
    }

    async function loadRewards() {
      const contact = currentCustomer ? currentCustomer.contact : '';
      const res = await fetch('/api/rewards?contact=' + encodeURIComponent(contact));
      const d = await res.json();
      if (d.customer) currentCustomer = d.customer;
      updateMemberUI();

      const myRank = currentCustomer ? currentCustomer.rank : -1;
      const tierOrder = ['Silver', 'Gold', 'Platinum', 'Black Gold'];

      document.getElementById('rewardsList').innerHTML = (d.catalog || []).map(r => {
        const reqRank = tierOrder.indexOf(r.min_tier || 'Silver');
        const locked = currentCustomer && myRank < reqRank;
        return `
          <div class="reward-card" style="${locked ? 'opacity:0.62;' : ''}">
            <img src="${r.image_url}" alt="${r.title}" onerror="this.style.display='none'" />
            <div style="flex:1;">
              <div style="font-weight:800; font-size:13px;">${r.title}<span class="tier-req">${r.min_tier}+</span></div>
              <div style="font-size:11px; color:#6B7280; margin:3px 0 6px;">${r.description}</div>
              <div style="display:flex; justify-content:space-between; align-items:center;">
                <span style="color:#C81E1E; font-weight:900; font-size:13px;">${r.points_cost} 积分</span>
                <button class="btn-red" style="flex:none; padding:5px 12px; font-size:11.5px; border-radius:14px;" ${locked ? 'disabled' : ''} onclick="redeemReward(${r.reward_id})">
                  ${locked ? '等级不足' : '立即兑换'}
                </button>
              </div>
            </div>
          </div>`;
      }).join('');

      const vBox = document.getElementById('myVouchersList');
      if (!currentCustomer) { vBox.innerHTML = '<div style="color:#6B7280; text-align:center; padding:20px;">请先登录会员查看专属礼券</div>'; }
      else if ((d.redemptions || []).length === 0) { vBox.innerHTML = `<div style="color:#6B7280; text-align:center; padding:20px;">暂无已兑换礼券</div>`; }
      else {
        vBox.innerHTML = d.redemptions.map(v =>
          `<div class="voucher-pill" style="${v.is_used ? 'opacity:0.45; text-decoration:line-through;' : ''}">
            <div>🎟️ ${v.reward_title}<br><small>核销码: <b>${v.voucher_code}</b> (抵扣 RM ${Number(v.discount_value).toFixed(2)})</small></div>
            <span style="font-size:11px;">${v.is_used ? '已核销' : '可用'}</span>
          </div>`
        ).join('');
      }

      const pBox = document.getElementById('myPointsHistory');
      if (!currentCustomer) { pBox.innerHTML = '<div style="color:#6B7280; text-align:center; padding:20px;">登录后查看积分收支明细</div>'; }
      else if ((d.points_history || []).length === 0) { pBox.innerHTML = '<div style="color:#6B7280; text-align:center; padding:20px;">暂无积分记录，结账后按 RM 1 = 1 分入账</div>'; }
      else {
        pBox.innerHTML = d.points_history.map(p => `
          <div class="pts-log-row">
            <div><div style="font-weight:700;">${p.reason}</div><small style="color:#9CA3AF;">${p.created_at}</small></div>
            <b style="font-size:15px; color:${p.change_pts >= 0 ? '#15803D' : '#C81E1E'};">${p.change_pts >= 0 ? '+' + p.change_pts : p.change_pts} 分</b>
          </div>`).join('');
      }
    }

    async function redeemReward(rewardId) {
      if (!currentCustomer) { openModal('loginModal'); showToast('请先登录会员再兑换积分'); return; }
      const res = await fetch('/api/rewards/redeem', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ contact: currentCustomer.contact, reward_id: rewardId }) });
      const d = await res.json();
      if (res.ok) { currentCustomer.points = d.points_left; updateMemberUI(); showToast(`🎉 兑换成功！核销码：${d.voucher_code}`); loadRewards(); }
      else { showToast('❌ ' + (d.message || '兑换失败')); }
    }

    async function loadOrders() {
      const table = document.getElementById('tableSelect').value, contact = currentCustomer ? currentCustomer.contact : '';
      const res = await fetch(`/api/customer/orders?table=${encodeURIComponent(table)}&contact=${encodeURIComponent(contact)}`);
      const d = await res.json();
      const list = d.data || [];

      currentUnpaidTotal = list.filter(o => o.table_no === table && o.payment_status === 'Unpaid').reduce((acc, o) => acc + Number(o.grand_total), 0);
      const sumBox = document.getElementById('unpaidSummaryBox');
      if (currentUnpaidTotal > 0) {
        sumBox.style.display = 'block';
        document.getElementById('unpaidTotalDisplay').innerText = 'RM ' + currentUnpaidTotal.toFixed(2);
        document.getElementById('tierPerkNote').innerText = (currentCustomer && currentCustomer.discount_pct > 0)
          ? `👑 ${currentCustomer.tier_cn}自助买单自动享 ${currentCustomer.discount_pct}% 折扣，实付 RM 1 = 1 积分`
          : (currentCustomer ? '🪙 结账按实付 RM 1 = 1 积分自动入账' : '💡 登录会员结账可获 RM 1 = 1 积分');
      } else { sumBox.style.display = 'none'; }

      document.getElementById('ordersHeading').innerText = currentCustomer ? `🧾 ${currentCustomer.display_name} 的账单记录` : `🧾 ${table} 游客账单记录`;
      const box = document.getElementById('ordersList');
      if (list.length === 0) { box.innerHTML = '<div style="color:#9CA3AF; text-align:center; padding:24px;">当前暂无订单</div>'; return; }
      box.innerHTML = list.map(o => `
        <div style="background:#fff; border-radius:14px; padding:12px; margin-bottom:10px; box-shadow:0 2px 8px rgba(0,0,0,0.04);">
          <div style="display:flex; justify-content:space-between; font-weight:900; font-size:13.5px;">
            <span>#POS-${String(o.order_id).padStart(4, '0')} • ${o.table_no}</span>
            <span style="color:${o.payment_status === 'Paid' ? '#15803D' : (o.payment_status === 'Voided' ? '#9CA3AF' : '#D97706')};">${o.payment_status === 'Paid' ? '已结账 Paid' : (o.payment_status === 'Voided' ? '已撤单' : '待结账 Unpaid')}</span>
          </div>
          <div style="font-size:11px; color:#6B7280; margin:3px 0 8px;">${o.created_at} • 总计 RM ${Number(o.grand_total).toFixed(2)} ${o.receipt_no ? '• ' + o.receipt_no : ''}</div>
          ${(o.items || []).map(it => `<div style="font-size:12.5px;">• ${it.qty}x ${it.item_name} (RM ${Number(it.line_total).toFixed(2)})</div>`).join('')}
        </div>`).join('');
    }

    function openSelfPay() {
      selfVoucherCode = ''; selfVoucherDisc = 0;
      document.getElementById('spTable').innerText = document.getElementById('tableSelect').value;
      document.getElementById('spVoucher').value = ''; document.getElementById('spVoucherMsg').innerText = '';
      updateSelfPayUI(); openModal('selfPayModal');
    }
    function pickSelfPM(btn, pm) { selfPayPM = pm; document.querySelectorAll('.pm-opt').forEach(b => b.classList.remove('active')); btn.classList.add('active'); }

    async function applySelfVoucher() {
      const code = document.getElementById('spVoucher').value.trim().toUpperCase();
      if (!code) return;
      const contact = currentCustomer ? currentCustomer.contact : '';
      const res = await fetch(`/api/pos/admin/verify-voucher?code=${encodeURIComponent(code)}&contact=${encodeURIComponent(contact)}`);
      const d = await res.json();
      const msgEl = document.getElementById('spVoucherMsg');
      if (res.ok) { selfVoucherCode = code; selfVoucherDisc = Number(d.discount_value || 0); msgEl.style.color = '#15803D'; msgEl.innerText = `✅ 已抵扣: ${d.reward_title} (-RM ${selfVoucherDisc.toFixed(2)})`; }
      else { selfVoucherCode = ''; selfVoucherDisc = 0; msgEl.style.color = '#C81E1E'; msgEl.innerText = '❌ ' + (d.message || '礼券无效'); }
      updateSelfPayUI();
    }

    function updateSelfPayUI() {
      const tierPct = currentCustomer ? (currentCustomer.discount_pct || 0) : 0;
      const tierDisc = +(currentUnpaidTotal * tierPct / 100).toFixed(2);
      const net = Math.max(0, currentUnpaidTotal - tierDisc - selfVoucherDisc);
      document.getElementById('spOrig').innerText = 'RM ' + currentUnpaidTotal.toFixed(2);
      document.getElementById('spTierLabel').innerText = currentCustomer ? `${currentCustomer.tier_cn}专属折扣 (${tierPct}%)` : '会员等级折扣 (未登录)';
      document.getElementById('spTierDisc').innerText = '-RM ' + tierDisc.toFixed(2);
      document.getElementById('spDisc').innerText = '-RM ' + selfVoucherDisc.toFixed(2);
      document.getElementById('spNet').innerText = 'RM ' + net.toFixed(2);
      document.getElementById('spPtsPreview').innerText = currentCustomer ? `🪙 本次实付将获得 +${Math.floor(net)} 积分 (RM 1 = 1 分)` : '';
    }

    async function confirmSelfPay() {
      const btn = document.getElementById('spPayBtn'); btn.disabled = true; btn.innerText = '正在支付...';
      const tierPct = currentCustomer ? (currentCustomer.discount_pct || 0) : 0;
      const tierDisc = +(currentUnpaidTotal * tierPct / 100).toFixed(2);
      try {
        const res = await fetch('/api/pos/admin/checkout', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            table_no: document.getElementById('tableSelect').value,
            cashier_name: currentCustomer ? `Self-Pay (${currentCustomer.tier})` : 'Self-Pay (Guest)',
            customer_contact: currentCustomer ? currentCustomer.contact : 'guest',
            payment_method: selfPayPM,
            discount_amount: +(tierDisc + selfVoucherDisc).toFixed(2),
            voucher_code: selfVoucherCode,
            amount_tendered: 0
          })
        });
        const d = await res.json();
        if (res.ok) {
          if (d.customer) { currentCustomer = d.customer; updateMemberUI(); }
          closeModal('selfPayModal'); loadOrders(); loadRewards();
          const r = d.receipt;
          document.getElementById('digitalReceiptBody').innerHTML = `
            <div><b>电子收据号:</b> ${r.receipt_no}</div>
            <div><b>桌台:</b> ${r.table_no} • <b>方式:</b> ${r.payment_method}</div>
            <div><b>结账时间:</b> ${r.paid_at}</div>
            <hr style="border:none; border-top:1px dashed #ccc;" />
            <div><b>小计:</b> RM ${Number(r.subtotal).toFixed(2)} | <b>税费:</b> RM ${(Number(r.service_charge) + Number(r.sst_tax)).toFixed(2)}</div>
            <div><b>会员/礼券优惠:</b> -RM ${Number(r.discount_amount).toFixed(2)}</div>
            <div style="font-size:16px; font-weight:900; color:#15803D; margin-top:6px;">实付总额: RM ${Number(r.net_payable).toFixed(2)}</div>
            ${r.points_earned > 0 ? `<div style="color:#B45309; font-weight:800; margin-top:4px;">🪙 本次已入账 +${r.points_earned} 积分 (RM 1 = 1 分)</div>` : ''}`;
          openModal('digitalReceiptModal');
        } else { showToast('❌ ' + (d.message || '付款失败')); }
      } catch (e) { showToast('❌ 网络错误'); }
      finally { btn.disabled = false; btn.innerText = '立即确认付款'; }
    }

    async function initApp() {
      await loadMenu();
      const saved = localStorage.getItem('sp_member_contact');
      if (saved) {
        const res = await fetch('/api/rewards?contact=' + encodeURIComponent(saved));
        const d = await res.json();
        if (d.customer) currentCustomer = d.customer;
      }
      updateMemberUI();
    }
    initApp();
  </script>
</body>
</html>
'''


# ==========================================================
# 前端 2：商业级 POS 员工收银与门店后台 (/pos-admin)
# 补全：收银台会员手机号查询打折+返分、菜品含缩略图编辑、历史小票补打
# ==========================================================
POS_ADMIN_HTML = r'''
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SmarterPOS • 商业收银与门店管理后台</title>
  <style>
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", sans-serif; }
    body { margin: 0; background: #f1f5f9; color: #0f172a; }
    .login-screen { position: fixed; inset: 0; background: linear-gradient(135deg, #0f172a, #4a1212, #9e1b1b); display: flex; align-items: center; justify-content: center; z-index: 200; }
    .login-box { background: #fff; padding: 32px; border-radius: 20px; width: 380px; text-align: center; box-shadow: 0 20px 50px rgba(0,0,0,0.4); }
    .login-box h2 { margin: 0 0 6px; font-weight: 900; }
    .login-box input { width: 100%; padding: 11px 14px; border: 1px solid #cbd5e1; border-radius: 10px; margin-bottom: 12px; font-size: 14px; }
    .btn-primary { background: #b71c1c; color: #fff; border: none; padding: 10px 16px; border-radius: 10px; font-weight: 800; cursor: pointer; font-size: 13px; }
    .btn-green { background: #15803d; color: #fff; border: none; padding: 10px 16px; border-radius: 10px; font-weight: 800; cursor: pointer; font-size: 13px; }
    .btn-outline { background: #fff; color: #334155; border: 1px solid #cbd5e1; padding: 7px 11px; border-radius: 8px; font-weight: 700; cursor: pointer; font-size: 12px; }
    .app-shell { display: flex; min-height: 100vh; }
    .sidebar { width: 226px; background: #141824; color: #fff; padding: 20px 14px; display: flex; flex-direction: column; position: sticky; top: 0; height: 100vh; }
    .logo { font-size: 18px; font-weight: 900; padding: 0 10px 18px; border-bottom: 1px solid rgba(255,255,255,0.1); margin-bottom: 16px; }
    .logo span { color: #f87171; }
    .side-btn { background: transparent; color: #cbd5e1; border: none; text-align: left; padding: 12px 14px; border-radius: 10px; font-size: 13.5px; font-weight: 700; cursor: pointer; margin-bottom: 6px; }
    .side-btn.active, .side-btn:hover { background: #b71c1c; color: #fff; }
    .staff-card { margin-top: auto; background: rgba(255,255,255,0.08); padding: 12px; border-radius: 12px; font-size: 12px; }
    .main { flex: 1; padding: 22px 26px; overflow-y: auto; }
    .header-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
    .header-bar h1 { margin: 0; font-size: 21px; font-weight: 900; }
    .panel { display: none; }
    .panel.active { display: block; }
    .table-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 16px; }
    .t-card { background: #fff; border-radius: 16px; padding: 16px; box-shadow: 0 4px 12px rgba(0,0,0,0.05); border-top: 6px solid #10b981; cursor: pointer; }
    .t-card.occupied { border-top-color: #b71c1c; background: #fffafa; }
    .t-card.alerting { border-top-color: #f59e0b; box-shadow: 0 0 0 3px rgba(245,158,11,0.38); }
    .t-status { display: inline-block; font-size: 11px; font-weight: 800; padding: 3px 9px; border-radius: 12px; }
    .st-free { background: #dcfce7; color: #166534; }
    .st-busy { background: #fee2e2; color: #991b1b; }
    .alert-pill { background: #fef3c7; color: #92400e; font-size: 11px; font-weight: 900; padding: 4px 8px; border-radius: 8px; margin-top: 8px; display: inline-block; }
    .kpi-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin-bottom: 20px; }
    .kpi-card { background: #fff; border-radius: 14px; padding: 18px; box-shadow: 0 2px 10px rgba(0,0,0,0.05); }
    .kpi-card small { color: #64748b; font-weight: 700; font-size: 12px; }
    .kpi-card .val { font-size: 25px; font-weight: 900; margin-top: 6px; color: #0f172a; }
    table.data-tbl { width: 100%; border-collapse: collapse; background: #fff; border-radius: 14px; overflow: hidden; box-shadow: 0 2px 10px rgba(0,0,0,0.05); }
    table.data-tbl th, table.data-tbl td { padding: 10px 12px; text-align: left; border-bottom: 1px solid #f1f5f9; font-size: 13px; vertical-align: middle; }
    table.data-tbl th { background: #f8fafc; font-weight: 800; color: #475569; }
    .modal-bg { position: fixed; inset: 0; background: rgba(15,23,42,0.65); display: none; align-items: center; justify-content: center; z-index: 150; padding: 16px; }
    .modal-bg.show { display: flex; }
    .modal-lg { background: #fff; width: 100%; max-width: 780px; border-radius: 18px; padding: 22px; max-height: 92vh; overflow-y: auto; }
    .sub-tabs { display: flex; gap: 8px; margin: 12px 0; border-bottom: 1px solid #e2e8f0; padding-bottom: 10px; }
    .sub-tab { padding: 7px 14px; border-radius: 8px; border: 1px solid #cbd5e1; background: #f8fafc; font-weight: 800; font-size: 12.5px; cursor: pointer; }
    .sub-tab.active { background: #141824; color: #fff; border-color: #141824; }
    .pay-methods { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 10px 0; }
    .pm-btn { padding: 10px; border: 2px solid #e2e8f0; border-radius: 10px; background: #fff; font-weight: 800; cursor: pointer; font-size: 12px; }
    .pm-btn.active { border-color: #b71c1c; background: #fef2f2; color: #b71c1c; }
    .receipt-paper { width: 340px; margin: 0 auto; background: #fff; padding: 20px; border: 1px dashed #333; font-family: "Courier New", monospace; font-size: 12.5px; color: #111; }
    @media print { body * { visibility: hidden; } #receiptPrintArea, #receiptPrintArea * { visibility: visible; } #receiptPrintArea { position: fixed; left: 0; top: 0; width: 100%; border: none; } }
  </style>
</head>
<body>
  <div class="login-screen" id="adminLogin">
    <div class="login-box">
      <div style="font-size:40px; margin-bottom:6px;">💳</div>
      <h2>SmarterPOS 收银与后台</h2>
      <p style="font-size:12px; color:#64748b; margin-bottom:18px;">员工正式账号登录 (cashier / manager / admin)</p>
      <input id="admUser" value="manager" placeholder="Username" />
      <input id="admPass" type="password" value="1234" placeholder="Password" />
      <div id="admErr" style="color:#b71c1c; font-size:12px; font-weight:700; margin-bottom:10px;"></div>
      <button class="btn-primary" style="width:100%;" onclick="adminLogin()">登录收银后台</button>
    </div>
  </div>

  <div class="app-shell">
    <div class="sidebar">
      <div class="logo">SMARTER<span>POS</span></div>
      <button class="side-btn active" id="navFloor" onclick="showPanel('Floor')">🍽️ 桌台与收银买单</button>
      <button class="side-btn" id="navMenu" onclick="showPanel('Menu')">📋 菜品管理 (含图)</button>
      <button class="side-btn" id="navMembers" onclick="showPanel('Members')">👑 正式会员总览</button>
      <button class="side-btn" id="navReport" onclick="showPanel('Report')">📊 今日报表与补打</button>
      <button class="side-btn" id="navQR" onclick="showPanel('QR')">📱 桌台扫码二维码</button>
      <div class="staff-card">
        <div id="staffLabel" style="font-weight:800; color:#ffd740;">未登录</div>
        <div style="opacity:0.75; font-size:11px; margin-top:4px;">与 Flutter HR App 实时同步</div>
        <button class="btn-outline" style="width:100%; margin-top:10px; font-size:11px;" onclick="location.reload()">切换账号 / 退出</button>
      </div>
    </div>

    <div class="main">
      <div class="header-bar">
        <h1 id="pageTitle">🍽️ 桌台实时监控与收银买单</h1>
        <div>
          <button class="btn-outline" onclick="refreshCurrent()">🔄 刷新数据</button>
          <a href="/order" target="_blank" style="text-decoration:none; margin-left:8px;"><button class="btn-primary">打开顾客点餐页 ↗</button></a>
        </div>
      </div>

      <div class="panel active" id="panelFloor"><div class="table-grid" id="tableGrid">加载中...</div></div>

      <div class="panel" id="panelMenu">
        <div style="background:#fff; padding:16px; border-radius:14px; margin-bottom:16px; box-shadow:0 2px 10px rgba(0,0,0,0.05);">
          <h3 style="margin:0 0 10px; font-size:15px;">➕ 新增商业菜品</h3>
          <div style="display:grid; grid-template-columns: 2fr 1.2fr 1fr 2fr 2fr auto; gap:8px;">
            <input id="mName" placeholder="菜品名称" style="padding:8px; border:1px solid #cbd5e1; border-radius:8px;" />
            <select id="mCat" style="padding:8px; border:1px solid #cbd5e1; border-radius:8px;">
              <option>Soup Base</option><option>Premium Meat</option><option>Fresh Seafood</option>
              <option>Paste & Balls</option><option>Veggies & Tofu</option><option>Noodles & Sauce</option><option>Drinks</option>
            </select>
            <input id="mPrice" type="number" step="0.5" placeholder="价格 RM" style="padding:8px; border:1px solid #cbd5e1; border-radius:8px;" />
            <input id="mDesc" placeholder="菜品简介" style="padding:8px; border:1px solid #cbd5e1; border-radius:8px;" />
            <input id="mImg" placeholder="图片 URL (可选)" style="padding:8px; border:1px solid #cbd5e1; border-radius:8px;" />
            <button class="btn-primary" onclick="addMenuItem()">添加</button>
          </div>
        </div>
        <table class="data-tbl">
          <thead><tr><th>图片</th><th>菜品名称</th><th>分类</th><th>单价 (RM)</th><th>状态</th><th>操作</th></tr></thead>
          <tbody id="menuTableBody"></tbody>
        </table>
      </div>

      <div class="panel" id="panelMembers">
        <table class="data-tbl">
          <thead><tr><th>会员称呼</th><th>正式账号</th><th>会员等级</th><th>专属折扣</th><th>累计消费</th><th>可用积分 (1:1)</th><th>注册时间</th></tr></thead>
          <tbody id="membersBody"></tbody>
        </table>
      </div>

      <div class="panel" id="panelReport">
        <div style="display:flex; justify-content:flex-end; margin-bottom:12px;">
          <a href="/api/pos/admin/export-csv" target="_blank"><button class="btn-green">📥 导出今日营业额报表 (Excel / CSV)</button></a>
        </div>
        <div class="kpi-row" id="kpiRow"></div>
        <div style="display:grid; grid-template-columns: 1fr 2fr; gap:16px; align-items:start;">
          <div>
            <h3 style="margin:0 0 10px; font-size:15px;">🔥 今日热销菜品 Top 5</h3>
            <table class="data-tbl"><thead><tr><th>排名</th><th>菜品</th><th>销量</th><th>销售额</th></tr></thead><tbody id="topSellersBody"></tbody></table>
          </div>
          <div>
            <h3 style="margin:0 0 10px; font-size:15px;">🧾 今日已结账收据 (支持补打)</h3>
            <table class="data-tbl"><thead><tr><th>收据号</th><th>桌台</th><th>会员</th><th>支付方式</th><th>实收</th><th>操作</th></tr></thead><tbody id="receiptsBody"></tbody></table>
          </div>
        </div>
      </div>

      <div class="panel" id="panelQR"><div class="table-grid" id="qrGrid"></div></div>
    </div>
  </div>

  <!-- 桌台收银综合弹窗 -->
  <div class="modal-bg" id="checkoutModal">
    <div class="modal-lg">
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <h2 style="margin:0; font-size:19px;" id="coTitle">Table A01 管理</h2>
        <button class="btn-outline" onclick="closeModal('checkoutModal')">关闭</button>
      </div>
      <div class="sub-tabs">
        <button class="sub-tab active" id="stBill" onclick="switchTableTab('Bill')">💳 账单与收银</button>
        <button class="sub-tab" id="stAdd" onclick="switchTableTab('Add')">➕ 代客加菜</button>
        <button class="sub-tab" id="stTransfer" onclick="switchTableTab('Transfer')">🔄 一键换桌</button>
      </div>
      <div id="tabBill">
        <div id="coOrdersList" style="margin:10px 0; max-height:200px; overflow-y:auto;"></div>
        <div style="background:#f8fafc; padding:14px; border-radius:12px; border:1px solid #e2e8f0;">
          <!-- 柜台绑定会员享折扣 & RM 1 = 1 积分 -->
          <div style="display:flex; gap:8px; margin-bottom:8px;">
            <input id="coMemberInput" placeholder="输入顾客会员手机号/邮箱 (享等级折扣 + 1:1 积分)" style="flex:1; padding:8px; border:1px solid #cbd5e1; border-radius:8px;" />
            <button class="btn-outline" onclick="lookupCounterMember()">查询会员</button>
          </div>
          <div id="coMemberMsg" style="font-size:12px; font-weight:700; color:#b45309; margin-bottom:8px;"></div>

          <div style="display:flex; gap:8px; margin-bottom:8px;">
            <input id="coVoucher" placeholder="输入礼券核销码 (如 SP-GOLD88)" style="flex:1; padding:8px; border:1px solid #cbd5e1; border-radius:8px;" />
            <button class="btn-outline" onclick="verifyVoucher()">核销礼券</button>
            <input id="coManualDisc" type="number" step="1" placeholder="手动折扣 RM" oninput="recalcCheckout()" style="width:120px; padding:8px; border:1px solid #cbd5e1; border-radius:8px;" />
          </div>
          <div id="voucherMsg" style="font-size:12px; font-weight:700; color:#15803d; margin-bottom:8px;"></div>

          <div style="font-size:12px; font-weight:800; color:#475569;">选择支付方式:</div>
          <div class="pay-methods">
            <button class="pm-btn active" onclick="selectPM(this, 'Cash')">💵 Cash 现金</button>
            <button class="pm-btn" onclick="selectPM(this, 'DuitNow QR')">📱 DuitNow QR</button>
            <button class="pm-btn" onclick="selectPM(this, 'Credit Card')">💳 Credit Card</button>
            <button class="pm-btn" onclick="selectPM(this, 'TnG eWallet')">🔵 TnG eWallet</button>
          </div>
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-top:10px;">
            <div id="cashBox" style="display:flex; align-items:center; gap:8px;">
              <label style="font-size:12.5px; font-weight:700;">实收现金:</label>
              <input id="cashTendered" type="number" step="1" oninput="recalcCheckout()" style="width:110px; padding:7px; border:1px solid #cbd5e1; border-radius:8px; font-weight:800;" />
              <span style="font-size:13px; font-weight:900; color:#b71c1c;" id="cashChange">找零: RM 0.00</span>
            </div>
            <div style="display:flex; align-items:center; gap:6px; background:#eff6ff; padding:6px 10px; border-radius:8px; border:1px solid #bfdbfe;">
              <span style="font-size:12px; font-weight:800; color:#1d4ed8;">AA 拆单人数:</span>
              <input id="aaPax" type="number" min="1" value="1" oninput="recalcCheckout()" style="width:52px; padding:4px 6px; border:1px solid #93c5fd; border-radius:6px; font-weight:800;" />
              <span style="font-size:12.5px; font-weight:900; color:#1e3a8a;" id="aaResult">每人: RM 0.00</span>
            </div>
          </div>
          <div style="margin-top:12px; border-top:1px dashed #cbd5e1; padding-top:10px; font-size:13px;">
            <div style="display:flex; justify-content:space-between;"><span>菜品小计:</span><b id="coSub">RM 0.00</b></div>
            <div style="display:flex; justify-content:space-between;"><span>服务费 (10%) + SST (6%):</span><b id="coTax">RM 0.00</b></div>
            <div style="display:flex; justify-content:space-between; color:#15803d;"><span>会员折扣 + 礼券/手动优惠:</span><b id="coDisc">-RM 0.00</b></div>
            <div style="display:flex; justify-content:space-between; font-size:20px; font-weight:900; color:#b71c1c; margin-top:6px;">
              <span>应收总额:</span><span id="coNet">RM 0.00</span>
            </div>
          </div>
        </div>
        <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:14px;">
          <button class="btn-outline" onclick="clearTableAlert()">消除呼叫提醒</button>
          <button class="btn-primary" id="confirmPayBtn" onclick="confirmCheckout()">✅ 确认收款结账 & 打印小票</button>
        </div>
      </div>

      <div id="tabAdd" style="display:none;">
        <div style="display:flex; gap:8px; margin-bottom:12px;">
          <select id="counterDish" style="flex:2; padding:9px; border:1px solid #cbd5e1; border-radius:8px;"></select>
          <select id="counterHalf" style="flex:1; padding:9px; border:1px solid #cbd5e1; border-radius:8px;"><option value="0">整份</option><option value="1">半份 (55%)</option></select>
          <input id="counterQty" type="number" min="1" value="1" style="width:70px; padding:9px; border:1px solid #cbd5e1; border-radius:8px;" />
          <button class="btn-primary" onclick="submitCounterOrder()">确认加菜</button>
        </div>
      </div>

      <div id="tabTransfer" style="display:none;">
        <div style="display:flex; gap:10px; align-items:center;">
          <select id="targetTableSel" style="flex:1; padding:10px; border:1px solid #cbd5e1; border-radius:8px; font-weight:700;"></select>
          <button class="btn-primary" onclick="confirmTransferTable()">确认换桌</button>
        </div>
      </div>
    </div>
  </div>

  <!-- 编辑菜品弹窗 (含图片 URL) -->
  <div class="modal-bg" id="editMenuModal">
    <div class="modal-lg" style="max-width:440px;">
      <h3 style="margin:0 0 12px;">✏️ 编辑菜品信息</h3>
      <input type="hidden" id="emId" />
      <div style="margin-bottom:8px;"><label style="font-size:12px; font-weight:700;">菜品名称</label><input id="emName" style="width:100%; padding:8px; border:1px solid #cbd5e1; border-radius:8px;" /></div>
      <div style="margin-bottom:8px;"><label style="font-size:12px; font-weight:700;">分类</label>
        <select id="emCat" style="width:100%; padding:8px; border:1px solid #cbd5e1; border-radius:8px;">
          <option>Soup Base</option><option>Premium Meat</option><option>Fresh Seafood</option>
          <option>Paste & Balls</option><option>Veggies & Tofu</option><option>Noodles & Sauce</option><option>Drinks</option>
        </select>
      </div>
      <div style="margin-bottom:8px;"><label style="font-size:12px; font-weight:700;">单价 (RM)</label><input id="emPrice" type="number" step="0.5" style="width:100%; padding:8px; border:1px solid #cbd5e1; border-radius:8px;" /></div>
      <div style="margin-bottom:8px;"><label style="font-size:12px; font-weight:700;">简介</label><input id="emDesc" style="width:100%; padding:8px; border:1px solid #cbd5e1; border-radius:8px;" /></div>
      <div style="margin-bottom:14px;"><label style="font-size:12px; font-weight:700;">菜品图片 URL</label><input id="emImg" style="width:100%; padding:8px; border:1px solid #cbd5e1; border-radius:8px;" /></div>
      <div style="display:flex; justify-content:flex-end; gap:8px;">
        <button class="btn-outline" onclick="closeModal('editMenuModal')">取消</button>
        <button class="btn-primary" onclick="saveMenuEdit()">保存修改</button>
      </div>
    </div>
  </div>

  <!-- 打印小票弹窗 -->
  <div class="modal-bg" id="receiptModal">
    <div class="modal-lg" style="max-width:420px; text-align:center;">
      <div id="receiptPrintArea" class="receipt-paper"></div>
      <div style="display:flex; gap:10px; margin-top:16px;">
        <button class="btn-outline" style="flex:1;" onclick="closeModal('receiptModal')">关闭</button>
        <button class="btn-primary" style="flex:1;" onclick="window.print()">🖨️ 打印收据</button>
      </div>
    </div>
  </div>

  <script>
    let currentStaff = null, currentPanel = 'Floor', activeTable = null;
    let allTablesCache = [], allMenuCache = [];
    let activeSub = 0, activeTax = 0, activeGrand = 0, voucherDiscount = 0, verifiedVoucherCode = '', selectedPM = 'Cash';
    let counterMember = null;

    function openModal(id) { document.getElementById(id).classList.add('show'); }
    function closeModal(id) { document.getElementById(id).classList.remove('show'); }

    async function adminLogin() {
      const res = await fetch('/api/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: document.getElementById('admUser').value.trim(), password: document.getElementById('admPass').value.trim() })
      });
      const d = await res.json();
      if (res.ok) {
        currentStaff = d.user;
        document.getElementById('adminLogin').style.display = 'none';
        document.getElementById('staffLabel').innerText = `${currentStaff.full_name} (${currentStaff.role_title})`;
        loadFloor(); loadMenuAdmin();
        setInterval(() => { if (currentPanel === 'Floor') loadFloor(); }, 5000);
      } else { document.getElementById('admErr').innerText = d.message || '账号或密码错误'; }
    }

    function showPanel(name) {
      currentPanel = name;
      ['Floor', 'Menu', 'Members', 'Report', 'QR'].forEach(p => {
        document.getElementById('panel' + p).classList.toggle('active', p === name);
        document.getElementById('nav' + p).classList.toggle('active', p === name);
      });
      const titles = { Floor: '🍽️ 桌台实时监控与收银买单', Menu: '📋 商业菜品管理 (含图 CRUD)', Members: '👑 正式会员档案与积分总览', Report: '📊 今日实收营业额与历史补打', QR: '📱 各桌台独立扫码点餐二维码' };
      document.getElementById('pageTitle').innerText = titles[name];
      refreshCurrent();
    }

    function refreshCurrent() {
      if (currentPanel === 'Floor') loadFloor();
      if (currentPanel === 'Menu') loadMenuAdmin();
      if (currentPanel === 'Members') loadMembersAdmin();
      if (currentPanel === 'Report') loadSalesReport();
      if (currentPanel === 'QR') loadQRs();
    }

    function switchTableTab(t) { ['Bill', 'Add', 'Transfer'].forEach(x => { document.getElementById('tab' + x).style.display = x === t ? 'block' : 'none'; document.getElementById('st' + x).classList.toggle('active', x === t); }); }

    async function loadFloor() {
      const res = await fetch('/api/pos/admin/tables'); const d = await res.json(); allTablesCache = d.tables || [];
      const alertLabels = { 'Request Bill': '💳 顾客呼叫买单！', 'Refill Soup': '🍲 顾客呼叫加汤！', 'Tissue / Apron': '🧻 顾客要纸巾/围裙！', 'Call Waiter': '🔔 顾客呼叫服务员！' };
      document.getElementById('tableGrid').innerHTML = allTablesCache.map(t => {
        const busy = t.unpaid_orders_count > 0, alerting = t.service_alert && t.service_alert.length > 0;
        return `<div class="t-card ${busy ? 'occupied' : ''} ${alerting ? 'alerting' : ''}" onclick="openTableCheckout('${t.table_no}')">
          <div style="display:flex; justify-content:space-between; align-items:center;"><strong style="font-size:17px;">${t.table_no}</strong><span class="t-status ${busy ? 'st-busy' : 'st-free'}">${busy ? '用餐中 / 待买单' : '空闲'}</span></div>
          <div style="font-size:12px; color:#64748b; margin-top:6px;">负责服务员: <b>${t.staff_names}</b></div>
          <div style="font-size:22px; font-weight:900; color:${busy ? '#b71c1c' : '#94a3b8'}; margin-top:10px;">RM ${Number(t.unpaid_total).toFixed(2)}</div>
          <div style="font-size:11px; color:#64748b;">未结订单数: ${t.unpaid_orders_count} 轮</div>
          ${alerting ? `<div class="alert-pill">${alertLabels[t.service_alert] || t.service_alert}</div>` : ''}
        </div>`;
      }).join('');
    }

    async function loadMembersAdmin() {
      const res = await fetch('/api/pos/admin/members'); const d = await res.json();
      document.getElementById('membersBody').innerHTML = (d.members || []).map(m => `
        <tr>
          <td><b>${m.display_name}</b></td><td>${m.contact}</td>
          <td><span class="t-status" style="background:#fef3c7; color:#92400e;">${m.tier} (${m.tier_cn})</span></td>
          <td><b>${m.discount_pct}% OFF</b></td>
          <td>RM ${Number(m.total_spent).toFixed(2)}</td>
          <td style="font-weight:900; color:#b71c1c;">${m.points} pts</td>
          <td>${m.created_at}</td>
        </tr>`).join('');
    }

    async function openTableCheckout(tableNo) {
      activeTable = tableNo; switchTableTab('Bill'); voucherDiscount = 0; verifiedVoucherCode = ''; counterMember = null;
      document.getElementById('coMemberInput').value = ''; document.getElementById('coMemberMsg').innerText = '';
      document.getElementById('coVoucher').value = ''; document.getElementById('coManualDisc').value = '';
      document.getElementById('voucherMsg').innerText = ''; document.getElementById('cashTendered').value = ''; document.getElementById('aaPax').value = '1';
      document.getElementById('coTitle').innerText = `${tableNo} 收银与桌台操作`;
      document.getElementById('counterDish').innerHTML = allMenuCache.filter(m => m.is_available).map(m => `<option value="${m.item_id}">${m.name} (RM ${Number(m.price).toFixed(2)})</option>`).join('');
      document.getElementById('targetTableSel').innerHTML = allTablesCache.filter(t => t.table_no !== tableNo).map(t => `<option value="${t.table_no}">${t.table_no} (${t.unpaid_orders_count > 0 ? '用餐中' : '空闲'})</option>`).join('');

      const res = await fetch('/api/pos/admin/table-bill?table=' + encodeURIComponent(tableNo));
      const d = await res.json(); const orders = d.orders || [];
      activeSub = Number(d.subtotal || 0); activeTax = Number(d.service_charge || 0) + Number(d.sst_tax || 0); activeGrand = Number(d.grand_total || 0);

      // 若客人扫码下单时已登录正式会员，自动带出该会员享受折扣与积分
      const memOrder = orders.find(o => o.customer_contact && o.customer_contact !== 'guest' && o.customer_contact !== 'counter order');
      if (memOrder) {
        document.getElementById('coMemberInput').value = memOrder.customer_contact;
        await lookupCounterMember();
      }

      const box = document.getElementById('coOrdersList');
      if (orders.length === 0) {
        box.innerHTML = '<div style="text-align:center; color:#94a3b8; padding:24px;">该桌目前没有未结账订单，可切到「➕ 代客加菜」开台。</div>';
        document.getElementById('confirmPayBtn').disabled = true;
      } else {
        document.getElementById('confirmPayBtn').disabled = false;
        box.innerHTML = orders.map(o => `<div style="border:1px solid #e2e8f0; border-radius:10px; padding:10px 12px; margin-bottom:8px;">
          <div style="display:flex; justify-content:space-between; align-items:center; font-weight:800; font-size:13px;">
            <span>#POS-${String(o.order_id).padStart(4, '0')} (${o.created_at}) • ${o.customer_contact}</span>
            <button class="btn-outline" style="color:#b71c1c; border-color:#fecaca; padding:3px 8px; font-size:11px;" onclick="voidOrder(${o.order_id})">撤单/退菜</button>
          </div>
          <div style="margin-top:6px; font-size:12.5px;">${(o.items || []).map(it => `<div style="display:flex; justify-content:space-between;"><span>${it.qty}x ${it.item_name}</span><b>RM ${Number(it.line_total).toFixed(2)}</b></div>`).join('')}</div>
          ${o.remarks ? `<div style="font-size:11.5px; color:#b71c1c; margin-top:4px;">备注: ${o.remarks}</div>` : ''}
        </div>`).join('');
      }
      recalcCheckout(); openModal('checkoutModal');
    }

    async function lookupCounterMember() {
      const contact = document.getElementById('coMemberInput').value.trim();
      const msg = document.getElementById('coMemberMsg');
      if (!contact) { counterMember = null; msg.innerText = ''; recalcCheckout(); return; }
      const res = await fetch('/api/rewards?contact=' + encodeURIComponent(contact));
      const d = await res.json();
      if (d.customer) {
        counterMember = d.customer;
        msg.style.color = '#15803d';
        msg.innerText = `👑 已识别会员：${counterMember.display_name} (${counterMember.tier_cn}) • 自动享 ${counterMember.discount_pct}% 折扣 • 结账返 RM 1 = 1 积分`;
      } else {
        counterMember = null;
        msg.style.color = '#b71c1c';
        msg.innerText = '❌ 未找到该会员账号';
      }
      recalcCheckout();
    }

    async function submitCounterOrder() {
      const itemId = Number(document.getElementById('counterDish').value), isHalf = document.getElementById('counterHalf').value === '1', qty = Math.max(1, Number(document.getElementById('counterQty').value || 1));
      const res = await fetch('/api/pos/orders', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ table_no: activeTable, customer_contact: counterMember ? counterMember.contact : 'counter order', remarks: `Added by ${currentStaff ? currentStaff.full_name : 'Cashier'}`, items: [{ item_id: itemId, qty, is_half: isHalf, variant: isHalf ? '半份 (吧台加菜)' : '整份 (吧台加菜)' }] }) });
      if (res.ok) { loadFloor(); openTableCheckout(activeTable); }
    }

    async function confirmTransferTable() {
      const toTable = document.getElementById('targetTableSel').value;
      const res = await fetch('/api/pos/admin/transfer-table', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ from_table: activeTable, to_table: toTable }) });
      if (res.ok) { alert(`✅ 已转移至 ${toTable}`); closeModal('checkoutModal'); loadFloor(); }
    }

    async function voidOrder(orderId) {
      if (!confirm('确认撤销？撤销后对应服务员计件自动冲正扣减！')) return;
      const res = await fetch('/api/pos/admin/void-order', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ order_id: orderId }) });
      if (res.ok) { openTableCheckout(activeTable); loadFloor(); }
    }

    async function verifyVoucher() {
      const code = document.getElementById('coVoucher').value.trim().toUpperCase();
      if (!code) return;
      const res = await fetch('/api/pos/admin/verify-voucher?code=' + encodeURIComponent(code));
      const d = await res.json();
      if (res.ok) { voucherDiscount = Number(d.discount_value || 0); verifiedVoucherCode = code; document.getElementById('voucherMsg').style.color = '#15803d'; document.getElementById('voucherMsg').innerText = `✅ 核销成功: ${d.reward_title} (-RM ${voucherDiscount.toFixed(2)})`; }
      else { voucherDiscount = 0; verifiedVoucherCode = ''; document.getElementById('voucherMsg').style.color = '#b71c1c'; document.getElementById('voucherMsg').innerText = '❌ ' + (d.message || '无效'); }
      recalcCheckout();
    }

    function selectPM(btn, pm) { selectedPM = pm; document.querySelectorAll('.pm-btn').forEach(b => b.classList.remove('active')); btn.classList.add('active'); document.getElementById('cashBox').style.display = pm === 'Cash' ? 'flex' : 'none'; }

    function getTotalCounterDiscount() {
      const tierPct = counterMember ? (counterMember.discount_pct || 0) : 0;
      const tierDisc = +(activeGrand * tierPct / 100).toFixed(2);
      const manual = Number(document.getElementById('coManualDisc').value || 0);
      return +(tierDisc + voucherDiscount + manual).toFixed(2);
    }

    function recalcCheckout() {
      const totalDisc = getTotalCounterDiscount();
      const net = Math.max(0, activeGrand - totalDisc);
      document.getElementById('coSub').innerText = 'RM ' + activeSub.toFixed(2);
      document.getElementById('coTax').innerText = 'RM ' + activeTax.toFixed(2);
      document.getElementById('coDisc').innerText = '-RM ' + totalDisc.toFixed(2);
      document.getElementById('coNet').innerText = 'RM ' + net.toFixed(2);
      document.getElementById('cashChange').innerText = '找零: RM ' + Math.max(0, Number(document.getElementById('cashTendered').value || 0) - net).toFixed(2);
      document.getElementById('aaResult').innerText = `每人: RM ${(net / Math.max(1, Number(document.getElementById('aaPax').value || 1))).toFixed(2)}`;
    }

    async function clearTableAlert() { await fetch('/api/pos/table-alert', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ table_no: activeTable, alert_type: '' }) }); loadFloor(); closeModal('checkoutModal'); }

    async function confirmCheckout() {
      const res = await fetch('/api/pos/admin/checkout', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          table_no: activeTable,
          cashier_name: currentStaff ? currentStaff.full_name : 'Cashier',
          customer_contact: counterMember ? counterMember.contact : 'guest',
          payment_method: selectedPM,
          discount_amount: getTotalCounterDiscount(),
          voucher_code: verifiedVoucherCode,
          amount_tendered: Number(document.getElementById('cashTendered').value || 0)
        })
      });
      const d = await res.json();
      if (res.ok) { closeModal('checkoutModal'); loadFloor(); renderReceipt(d.receipt, d.items); openModal('receiptModal'); }
      else { alert(d.message || '结账失败'); }
    }

    async function reprintReceipt(receiptNo) {
      const res = await fetch('/api/pos/admin/receipt/' + encodeURIComponent(receiptNo));
      const d = await res.json();
      if (res.ok) { renderReceipt(d.receipt, d.items); openModal('receiptModal'); }
    }

    function renderReceipt(r, items) {
      document.getElementById('receiptPrintArea').innerHTML = `
        <div style="text-align:center; font-weight:900; font-size:15px;">SMARTER POS F&B SDN. BHD.</div>
        <div style="text-align:center; font-size:11px; margin-bottom:10px;">Sutera Utama Outlet, Johor Bahru<br>TAX INVOICE / OFFICIAL RECEIPT</div>
        <div style="border-top:1px dashed #333; border-bottom:1px dashed #333; padding:6px 0; font-size:11.5px;">
          Receipt: ${r.receipt_no}<br>Table: ${r.table_no} | Cashier: ${r.cashier_name}<br>Member: ${r.customer_contact || 'Guest'}<br>Date: ${r.paid_at}
        </div>
        <div style="padding:8px 0;">${(items || []).map(i => `<div style="display:flex; justify-content:space-between; margin:2px 0;"><span>${i.qty}x ${i.item_name}</span><span>${Number(i.line_total).toFixed(2)}</span></div>`).join('')}</div>
        <div style="border-top:1px dashed #333; padding-top:6px;">
          <div style="display:flex; justify-content:space-between;"><span>Subtotal</span><span>RM ${Number(r.subtotal).toFixed(2)}</span></div>
          <div style="display:flex; justify-content:space-between;"><span>Service Charge (10%)</span><span>RM ${Number(r.service_charge).toFixed(2)}</span></div>
          <div style="display:flex; justify-content:space-between;"><span>SST (6%)</span><span>RM ${Number(r.sst_tax).toFixed(2)}</span></div>
          <div style="display:flex; justify-content:space-between;"><span>Discount</span><span>-RM ${Number(r.discount_amount).toFixed(2)}</span></div>
          <div style="display:flex; justify-content:space-between; font-weight:900; font-size:15px; margin-top:6px;"><span>TOTAL PAID</span><span>RM ${Number(r.net_payable).toFixed(2)}</span></div>
          <div style="display:flex; justify-content:space-between; margin-top:4px;"><span>Method</span><span>${r.payment_method}</span></div>
          ${r.payment_method === 'Cash' ? `<div style="display:flex; justify-content:space-between;"><span>Tendered / Change</span><span>${Number(r.amount_tendered).toFixed(2)} / ${Number(r.change_due).toFixed(2)}</span></div>` : ''}
          ${r.points_earned > 0 ? `<div style="margin-top:6px; font-weight:bold;">Points Earned: +${r.points_earned} pts (RM 1 = 1 pt)</div>` : ''}
        </div>
        <div style="text-align:center; margin-top:12px; font-size:11px;">*** Thank You! Please Come Again ***</div>`;
    }

    async function loadMenuAdmin() {
      const res = await fetch('/api/pos/admin/menu-all'); const d = await res.json(); allMenuCache = d.items || [];
      document.getElementById('menuTableBody').innerHTML = allMenuCache.map(i => `<tr>
        <td><img src="${i.image_url}" style="width:44px; height:44px; border-radius:8px; object-fit:cover; background:#fee2e2;" onerror="this.style.display='none'" /></td>
        <td><b>${i.name}</b><br><small style="color:#64748b;">${i.description}</small></td><td>${i.category}</td><td><b>RM ${Number(i.price).toFixed(2)}</b></td>
        <td><span class="t-status ${i.is_available ? 'st-free' : 'st-busy'}">${i.is_available ? '在售中' : '已估清'}</span></td>
        <td style="white-space:nowrap;"><button class="btn-outline" onclick="openEditMenu(${i.item_id})">编辑</button> <button class="btn-outline" onclick="toggleItem(${i.item_id}, ${i.is_available ? 0 : 1})">${i.is_available ? '估清' : '上架'}</button> <button class="btn-outline" style="color:#b71c1c;" onclick="deleteMenuItem(${i.item_id})">删除</button></td>
      </tr>`).join('');
    }
    function openEditMenu(id) { const it = allMenuCache.find(x => x.item_id === id); if (!it) return; document.getElementById('emId').value = it.item_id; document.getElementById('emName').value = it.name; document.getElementById('emCat').value = it.category; document.getElementById('emPrice').value = it.price; document.getElementById('emDesc').value = it.description; document.getElementById('emImg').value = it.image_url || ''; openModal('editMenuModal'); }
    async function saveMenuEdit() { await fetch('/api/pos/admin/menu-update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ item_id: Number(document.getElementById('emId').value), name: document.getElementById('emName').value.trim(), category: document.getElementById('emCat').value, price: Number(document.getElementById('emPrice').value), description: document.getElementById('emDesc').value.trim(), image_url: document.getElementById('emImg').value.trim() }) }); closeModal('editMenuModal'); loadMenuAdmin(); }
    async function deleteMenuItem(id) { if (!confirm('确认删除？')) return; await fetch('/api/pos/admin/menu-delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ item_id: id }) }); loadMenuAdmin(); }
    async function addMenuItem() { const p = { name: document.getElementById('mName').value.trim(), category: document.getElementById('mCat').value, price: Number(document.getElementById('mPrice').value || 0), description: document.getElementById('mDesc').value.trim(), image_url: document.getElementById('mImg').value.trim() || 'https://images.unsplash.com/photo-1555126634-323283e090fa?auto=format&fit=crop&w=500&q=80' }; if (!p.name || p.price <= 0) return; await fetch('/api/pos/admin/menu-add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(p) }); document.getElementById('mName').value = ''; document.getElementById('mPrice').value = ''; document.getElementById('mDesc').value = ''; loadMenuAdmin(); }
    async function toggleItem(id, avail) { await fetch('/api/pos/admin/menu-toggle', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ item_id: id, is_available: avail }) }); loadMenuAdmin(); }

    async function loadSalesReport() {
      const res = await fetch('/api/pos/admin/sales-today'); const d = await res.json();
      document.getElementById('kpiRow').innerHTML = `
        <div class="kpi-card"><small>今日实收营业额</small><div class="val" style="color:#15803d;">RM ${Number(d.paid_revenue).toFixed(2)}</div></div>
        <div class="kpi-card"><small>当前在桌未结账</small><div class="val" style="color:#b71c1c;">RM ${Number(d.unpaid_revenue).toFixed(2)}</div></div>
        <div class="kpi-card"><small>今日已结账单数</small><div class="val">${d.paid_bills_count} 单</div></div>
        <div class="kpi-card"><small>支付占比</small><div class="val" style="font-size:12.5px; line-height:1.5;">${d.method_summary}</div></div>`;
      document.getElementById('topSellersBody').innerHTML = (d.top_sellers || []).length === 0 ? '<tr><td colspan="4" style="text-align:center; color:#94a3b8;">今日暂无销量</td></tr>' : (d.top_sellers || []).map((t, idx) => `<tr><td><b>#${idx + 1}</b></td><td>${t.item_name}</td><td><b>${t.total_qty}</b></td><td style="color:#15803d; font-weight:800;">RM ${Number(t.total_rev).toFixed(2)}</td></tr>`).join('');
      document.getElementById('receiptsBody').innerHTML = (d.receipts || []).map(r => `<tr><td><b>${r.receipt_no}</b></td><td>${r.table_no}</td><td>${r.customer_contact || 'Guest'}</td><td>${r.payment_method}</td><td style="font-weight:900; color:#15803d;">RM ${Number(r.net_payable).toFixed(2)}</td><td><button class="btn-outline" onclick="reprintReceipt('${r.receipt_no}')">🖨️ 补打</button></td></tr>`).join('');
    }

    async function loadQRs() {
      const res = await fetch('/api/pos/admin/tables'); const d = await res.json(); const base = window.location.origin + '/order?table=';
      document.getElementById('qrGrid').innerHTML = (d.tables || []).map(t => {
        const url = base + encodeURIComponent(t.table_no);
        const qrImg = 'https://api.qrserver.com/v1/create-qr-code/?size=160x160&data=' + encodeURIComponent(url);
        return `<div class="t-card" style="cursor:default; text-align:center;"><strong style="font-size:17px;">${t.table_no}</strong><div style="font-size:12px; color:#64748b; margin:4px 0 10px;">归属服务员: ${t.staff_names}</div><img src="${qrImg}" style="width:150px; height:150px; border:1px solid #e2e8f0; border-radius:10px; padding:6px; background:#fff; margin-bottom:8px;" /><div style="font-size:10.5px; color:#64748b; word-break:break-all; margin-bottom:10px;">${url}</div><a href="${url}" target="_blank" style="text-decoration:none;"><button class="btn-primary" style="width:100%; font-size:12px;">打开该桌点餐页 ↗</button></a></div>`;
      }).join('');
    }
  </script>
</body>
</html>
'''

@app.route('/')
@app.route('/order')
def customer_order_portal():
    return render_template_string(CUSTOMER_MOBILE_HTML)

@app.route('/pos-admin')
@app.route('/admin')
def pos_admin_portal():
    return render_template_string(POS_ADMIN_HTML)

# ==========================================================
# 正式会员 APIs (登录 / 注册 / 积分明细 / 礼券兑换)
# ==========================================================
@app.route('/api/customer/auth', methods=['POST'])
def customer_auth():
    d = request.get_json() or {}
    mode = d.get('mode', 'login')
    contact = d.get('contact', '').strip().lower()
    password = d.get('password', '').strip()
    name = d.get('name', '').strip()

    if not contact or len(password) < 6:
        return jsonify({"status": "error", "message": "请输入有效手机号/邮箱及至少 6 位密码"}), 400

    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        row = cursor.execute("SELECT * FROM customers WHERE contact = ?", (contact,)).fetchone()
        if mode == 'register':
            if row: return jsonify({"status": "error", "message": "该账号已注册，请直接登录"}), 409
            display_name = name if name else contact.split('@')[0]
            cursor.execute('INSERT INTO customers (contact, password, display_name, points, total_spent, created_at) VALUES (?, ?, ?, 0, 0.0, ?)',
                           (contact, password, display_name, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            conn.commit()
            row = cursor.execute("SELECT * FROM customers WHERE contact = ?", (contact,)).fetchone()
            return jsonify({"status": "success", "customer": enrich_customer(row)}), 200
        else:
            if not row: return jsonify({"status": "error", "message": "账号不存在，请先注册新会员"}), 404
            if row['password'] != password: return jsonify({"status": "error", "message": "密码错误"}), 401
            return jsonify({"status": "success", "customer": enrich_customer(row)}), 200

@app.route('/api/rewards', methods=['GET'])
def get_rewards():
    contact = request.args.get('contact', '').strip().lower()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        catalog = [dict(r) for r in cursor.execute("SELECT * FROM rewards_catalog ORDER BY points_cost").fetchall()]
        customer, redemptions, pts_hist = None, [], []
        if contact:
            c = cursor.execute("SELECT * FROM customers WHERE contact = ?", (contact,)).fetchone()
            if c:
                customer = enrich_customer(c)
                redemptions = [dict(r) for r in cursor.execute("SELECT * FROM customer_redemptions WHERE customer_contact = ? ORDER BY redemption_id DESC", (contact,)).fetchall()]
                pts_hist = [dict(r) for r in cursor.execute("SELECT * FROM points_history WHERE customer_contact = ? ORDER BY id DESC LIMIT 30", (contact,)).fetchall()]
    return jsonify({"status": "success", "catalog": catalog, "customer": customer, "redemptions": redemptions, "points_history": pts_hist}), 200

@app.route('/api/rewards/redeem', methods=['POST'])
def redeem_reward():
    d = request.get_json() or {}
    contact, reward_id = d.get('contact', '').strip().lower(), int(d.get('reward_id', 0))
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        c = cursor.execute("SELECT * FROM customers WHERE contact = ?", (contact,)).fetchone()
        r = cursor.execute("SELECT * FROM rewards_catalog WHERE reward_id = ?", (reward_id,)).fetchone()
        if not c or not r: return jsonify({"status": "error", "message": "账号或礼券不存在"}), 404

        c_info = enrich_customer(c)
        req_tier = r['min_tier'] or 'Silver'
        if TIER_ORDER.index(c_info['tier']) < TIER_ORDER.index(req_tier):
            return jsonify({"status": "error", "message": f"需要 {req_tier} 及以上会员等级才可兑换"}), 403
        if c['points'] < r['points_cost']:
            return jsonify({"status": "error", "message": f"积分不足（需 {r['points_cost']} 分，当前 {c['points']} 分）"}), 400

        new_pts = c['points'] - r['points_cost']
        code = 'SP-' + ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        now_s = datetime.now().strftime("%Y-%m-%d %H:%M")
        cursor.execute("UPDATE customers SET points = ? WHERE contact = ?", (new_pts, contact))
        cursor.execute('INSERT INTO customer_redemptions (customer_contact, reward_title, discount_value, points_spent, voucher_code, is_used, redeemed_at) VALUES (?, ?, ?, ?, ?, 0, ?)',
                       (contact, r['title'], r['discount_value'], r['points_cost'], code, now_s))
        cursor.execute('INSERT INTO points_history (customer_contact, change_pts, reason, created_at) VALUES (?, ?, ?, ?)',
                       (contact, -r['points_cost'], f"兑换 {r['title']} ({code})", now_s))
        conn.commit()
    return jsonify({"status": "success", "points_left": new_pts, "voucher_code": code}), 200

@app.route('/api/customer/orders', methods=['GET'])
def get_customer_orders():
    table, contact = request.args.get('table', '').strip(), request.args.get('contact', '').strip().lower()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        if contact: orders = [dict(r) for r in cursor.execute("SELECT * FROM orders WHERE customer_contact = ? ORDER BY order_id DESC LIMIT 20", (contact,)).fetchall()]
        else: orders = [dict(r) for r in cursor.execute("SELECT * FROM orders WHERE table_no = ? AND customer_contact = 'guest' ORDER BY order_id DESC LIMIT 15", (table,)).fetchall()]
        for o in orders:
            o['items'] = [dict(x) for x in cursor.execute("SELECT item_name, qty, line_total FROM order_items WHERE order_id = ?", (o['order_id'],)).fetchall()]
    return jsonify({"status": "success", "data": orders}), 200

@app.route('/api/pos/admin/members', methods=['GET'])
def admin_get_members():
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.cursor().execute("SELECT * FROM customers ORDER BY total_spent DESC").fetchall()
    return jsonify({"status": "success", "members": [enrich_customer(r) for r in rows]}), 200

# ==========================================================
# POS 收银、结账(实付 RM 1 = 1 积分)、补打小票、菜品 CRUD APIs
# ==========================================================
@app.route('/api/pos/table-alert', methods=['POST'])
def set_table_alert():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute("UPDATE table_assignments SET service_alert = ? WHERE table_no = ?", (d.get('alert_type', ''), d.get('table_no', '')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/pos/admin/tables', methods=['GET'])
def admin_get_tables():
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        user_map = {r['staff_id']: r['full_name'] for r in cursor.execute("SELECT staff_id, full_name FROM users").fetchall()}
        tables = []
        for t in cursor.execute("SELECT * FROM table_assignments ORDER BY table_no").fetchall():
            ids = [int(x.strip()) for x in t['staff_ids'].split(',') if x.strip().isdigit()]
            agg = cursor.execute("SELECT COUNT(*), COALESCE(SUM(grand_total), 0) FROM orders WHERE table_no = ? AND payment_status = 'Unpaid'", (t['table_no'],)).fetchone()
            tables.append({"table_no": t['table_no'], "staff_names": " + ".join(user_map.get(i, f"#{i}") for i in ids),
                           "service_alert": t['service_alert'] or '', "unpaid_orders_count": agg[0], "unpaid_total": round(float(agg[1]), 2)})
    return jsonify({"status": "success", "tables": tables}), 200

@app.route('/api/pos/admin/table-bill', methods=['GET'])
def admin_table_bill():
    table_no = request.args.get('table', '')
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        orders = [dict(r) for r in cursor.execute("SELECT * FROM orders WHERE table_no = ? AND payment_status = 'Unpaid' ORDER BY order_id", (table_no,)).fetchall()]
        sub = svc = sst = grand = Decimal('0.00')
        for o in orders:
            o['items'] = [dict(x) for x in cursor.execute("SELECT item_name, qty, line_total FROM order_items WHERE order_id = ?", (o['order_id'],)).fetchall()]
            sub += Decimal(str(o['subtotal'])); svc += Decimal(str(o['service_charge'])); sst += Decimal(str(o['sst_tax'])); grand += Decimal(str(o['grand_total']))
    return jsonify({"status": "success", "table_no": table_no, "orders": orders, "subtotal": float(sub), "service_charge": float(svc), "sst_tax": float(sst), "grand_total": float(grand)}), 200

@app.route('/api/pos/admin/transfer-table', methods=['POST'])
def admin_transfer_table():
    d = request.get_json() or {}
    from_t, to_t = d.get('from_table', ''), d.get('to_table', '')
    if not from_t or not to_t or from_t == to_t: return jsonify({"status": "error", "message": "无效桌台"}), 400
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        orders = cursor.execute("SELECT order_id FROM orders WHERE table_no = ? AND payment_status = 'Unpaid'", (from_t,)).fetchall()
        if not orders: return jsonify({"status": "error", "message": "原桌无未结账订单"}), 400
        for o in orders:
            cursor.execute("UPDATE orders SET table_no = ? WHERE order_id = ?", (to_t, o['order_id']))
            cursor.execute("UPDATE piecework_ledger SET table_no = ? WHERE order_id = ?", (to_t, o['order_id']))
        cursor.execute("UPDATE table_assignments SET service_alert = '' WHERE table_no = ?", (from_t,))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/pos/admin/void-order', methods=['POST'])
def admin_void_order():
    order_id = int((request.get_json() or {}).get('order_id', 0))
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute("UPDATE orders SET payment_status = 'Voided' WHERE order_id = ?", (order_id,))
        conn.execute("DELETE FROM piecework_ledger WHERE order_id = ?", (order_id,))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/pos/admin/verify-voucher', methods=['GET'])
def admin_verify_voucher():
    code, contact = request.args.get('code', '').strip().upper(), request.args.get('contact', '').strip().lower()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        row = conn.cursor().execute("SELECT * FROM customer_redemptions WHERE voucher_code = ?", (code,)).fetchone()
    if not row: return jsonify({"status": "error", "message": "核销码不存在"}), 404
    if row['is_used'] == 1: return jsonify({"status": "error", "message": "该礼券已被核销使用"}), 400
    if contact and row['customer_contact'] != contact: return jsonify({"status": "error", "message": "该礼券属于其他会员账号"}), 403
    return jsonify({"status": "success", "reward_title": row['reward_title'], "discount_value": row['discount_value']}), 200

@app.route('/api/pos/admin/checkout', methods=['POST'])
def admin_checkout():
    d = request.get_json() or {}
    table_no, cashier, pm = d.get('table_no', ''), d.get('cashier_name', 'Cashier'), d.get('payment_method', 'Cash')
    c_contact = d.get('customer_contact', 'guest').strip().lower()
    disc = Decimal(str(d.get('discount_amount', 0.0))).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
    v_code = d.get('voucher_code', '').strip().upper()
    tendered = Decimal(str(d.get('amount_tendered', 0.0))).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)

    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        orders = cursor.execute("SELECT * FROM orders WHERE table_no = ? AND payment_status = 'Unpaid'", (table_no,)).fetchall()
        if not orders: return jsonify({"status": "error", "message": "该桌无待结账订单"}), 400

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

        if v_code: cursor.execute("UPDATE customer_redemptions SET is_used = 1 WHERE voucher_code = ?", (v_code,))

        # 正式商业规则：结账实付 RM 1 = 1 积分（一块一分），自动累计消费并写入积分明细
        pts_earned = 0
        updated_customer = None
        if c_contact and c_contact not in ('guest', 'counter order'):
            c_row = cursor.execute("SELECT * FROM customers WHERE contact = ?", (c_contact,)).fetchone()
            if c_row:
                pts_earned = int(net)  # 严格 RM 1 = 1 积分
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
        receipt_obj = {"receipt_no": receipt_no, "table_no": table_no, "cashier_name": cashier, "customer_contact": c_contact, "subtotal": float(sub),
                       "service_charge": float(svc), "sst_tax": float(sst), "discount_amount": float(disc), "net_payable": float(net),
                       "payment_method": pm, "amount_tendered": float(tendered), "change_due": float(change_due), "points_earned": pts_earned, "paid_at": paid_at}
    return jsonify({"status": "success", "receipt": receipt_obj, "items": all_items, "customer": updated_customer}), 200

@app.route('/api/pos/admin/receipt/<receipt_no>', methods=['GET'])
def admin_get_receipt(receipt_no):
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        r = cursor.execute("SELECT * FROM receipts WHERE receipt_no = ?", (receipt_no,)).fetchone()
        if not r: return jsonify({"status": "error", "message": "收据不存在"}), 404
        items = [dict(x) for x in cursor.execute('''
            SELECT oi.item_name, oi.qty, oi.line_total
            FROM order_items oi JOIN orders o ON oi.order_id = o.order_id
            WHERE o.receipt_no = ?
        ''', (receipt_no,)).fetchall()]
    return jsonify({"status": "success", "receipt": dict(r), "items": items}), 200

@app.route('/api/pos/admin/menu-all', methods=['GET'])
def admin_menu_all():
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        items = [dict(r) for r in conn.cursor().execute("SELECT * FROM menu_items ORDER BY category, item_id").fetchall()]
    return jsonify({"status": "success", "items": items}), 200

@app.route('/api/pos/admin/menu-add', methods=['POST'])
def admin_menu_add():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute('INSERT INTO menu_items (name, category, price, description, image_url, is_available) VALUES (?, ?, ?, ?, ?, 1)',
                     (d['name'], d['category'], float(d['price']), d.get('description', ''), d.get('image_url', '')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/pos/admin/menu-update', methods=['POST'])
def admin_menu_update():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute('UPDATE menu_items SET name = ?, category = ?, price = ?, description = ?, image_url = ? WHERE item_id = ?',
                     (d['name'], d['category'], float(d['price']), d.get('description', ''), d.get('image_url', ''), int(d['item_id'])))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/pos/admin/menu-delete', methods=['POST'])
def admin_menu_delete():
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute("DELETE FROM menu_items WHERE item_id = ?", (int((request.get_json() or {}).get('item_id', 0)),))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/pos/admin/menu-toggle', methods=['POST'])
def admin_menu_toggle():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute("UPDATE menu_items SET is_available = ? WHERE item_id = ?", (int(d['is_available']), int(d['item_id'])))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/pos/admin/sales-today', methods=['GET'])
def admin_sales_today():
    t_date = today_str()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        receipts = [dict(r) for r in cursor.execute("SELECT * FROM receipts WHERE substr(paid_at, 1, 10) = ? ORDER BY paid_at DESC", (t_date,)).fetchall()]
        paid_rev = sum(float(r['net_payable']) for r in receipts)
        unpaid_rev = float(cursor.execute("SELECT COALESCE(SUM(grand_total), 0) FROM orders WHERE payment_status = 'Unpaid'").fetchone()[0])
        pm_totals = {"Cash": 0.0, "DuitNow QR": 0.0, "Credit Card": 0.0, "TnG eWallet": 0.0}
        for r in receipts: pm_totals[r['payment_method']] = pm_totals.get(r['payment_method'], 0.0) + float(r['net_payable'])
        top_sellers = [dict(r) for r in cursor.execute('''
            SELECT oi.item_name, SUM(oi.qty) AS total_qty, ROUND(SUM(oi.line_total), 2) AS total_rev
            FROM order_items oi JOIN orders o ON oi.order_id = o.order_id
            WHERE substr(o.created_at, 1, 10) = ? AND o.payment_status != 'Voided'
            GROUP BY oi.item_name ORDER BY total_qty DESC LIMIT 5
        ''', (t_date,)).fetchall()]
    return jsonify({"status": "success", "paid_revenue": round(paid_rev, 2), "unpaid_revenue": round(unpaid_rev, 2), "paid_bills_count": len(receipts),
                    "method_summary": " | ".join(f"{k}: RM {v:.0f}" for k, v in pm_totals.items()), "top_sellers": top_sellers, "receipts": receipts}), 200

@app.route('/api/pos/admin/export-csv', methods=['GET'])
def admin_export_csv():
    t_date = today_str()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.cursor().execute("SELECT * FROM receipts WHERE substr(paid_at, 1, 10) = ? ORDER BY paid_at DESC", (t_date,)).fetchall()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['Receipt No', 'Table', 'Cashier', 'Member', 'Subtotal (RM)', 'Service Charge (RM)', 'SST (RM)', 'Discount (RM)', 'Net Paid (RM)', 'Points Earned', 'Payment Method', 'Paid At'])
    for r in rows: writer.writerow([r['receipt_no'], r['table_no'], r['cashier_name'], r['customer_contact'], r['subtotal'], r['service_charge'], r['sst_tax'], r['discount_amount'], r['net_payable'], r['points_earned'], r['payment_method'], r['paid_at']])
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename=SmarterPOS_Sales_{t_date}.csv"})

@app.route('/api/pos/menu', methods=['GET'])
def get_pos_menu():
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.cursor().execute("SELECT * FROM menu_items WHERE is_available = 1 ORDER BY item_id").fetchall()]
    return jsonify({"status": "success", "items": rows}), 200

@app.route('/api/pos/orders', methods=['POST'])
def create_pos_order():
    d = request.get_json() or {}
    table_no = d.get('table_no', 'Table A01')
    customer_contact = d.get('customer_contact', 'guest').strip().lower()
    remarks = d.get('remarks', '').strip()
    cart_items = d.get('items', [])
    if not cart_items: return jsonify({"status": "error", "message": "购物车为空"}), 400

    try:
        with sqlite3.connect('hr_system.db') as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            subtotal = Decimal('0.00')
            validated = []
            for item in cart_items:
                item_id, qty, is_half, variant = int(item['item_id']), int(item['qty']), bool(item.get('is_half', False)), str(item.get('variant', '')).strip()
                if qty <= 0: continue
                m = cursor.execute("SELECT name, price FROM menu_items WHERE item_id = ?", (item_id,)).fetchone()
                if not m: continue
                base_p = Decimal(str(m['price']))
                unit_p = (base_p * Decimal('0.55')).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP) if is_half else base_p
                line_t = (unit_p * qty).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
                subtotal += line_t
                validated.append((item_id, f"{m['name']} [{variant}]" if variant else m['name'], qty, float(unit_p), float(line_t)))

            if not validated: return jsonify({"status": "error", "message": "未找到有效菜品"}), 400
            svc = (subtotal * Decimal('0.10')).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
            sst = (subtotal * Decimal('0.06')).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
            grand = (subtotal + svc + sst).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            primary_staff_id = get_table_staff_ids(cursor, table_no)[0]

            cursor.execute('''
                INSERT INTO orders (table_no, served_by_staff_id, customer_contact, subtotal, service_charge, sst_tax, grand_total, remarks, payment_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Unpaid', ?)
            ''', (table_no, primary_staff_id, customer_contact, float(subtotal), float(svc), float(sst), float(grand), remarks, now_str))
            order_id = cursor.lastrowid
            for v in validated:
                cursor.execute('INSERT INTO order_items (order_id, item_id, item_name, qty, unit_price, line_total) VALUES (?, ?, ?, ?, ?, ?)', (order_id, v[0], v[1], v[2], v[3], v[4]))
            compute_and_insert_piecework(cursor, order_id, table_no, subtotal, now_str)
            conn.commit()
        return jsonify({"status": "success", "order_id": order_id, "grand_total": float(grand)}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ==========================================================
# 员工计件 & 原有 HR APIs (供 Flutter App 调用)
# ==========================================================
@app.route('/api/piecework/today/<int:staff_id>', methods=['GET'])
def get_staff_today_piecework(staff_id):
    t_date = today_str()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        u = cursor.execute("SELECT full_name, role_title FROM users WHERE staff_id = ?", (staff_id,)).fetchone()
        if not u: return jsonify({"status": "error", "message": "Staff not found"}), 404
        rows = [dict(r) for r in cursor.execute("SELECT * FROM piecework_ledger WHERE staff_id = ? AND work_date = ? ORDER BY ledger_id DESC", (staff_id, t_date)).fetchall()]
        total_rm = sum((Decimal(str(r['final_amount'])) for r in rows), Decimal('0.00')).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
        my_tables = [f"{tr['table_no']}{'(平摊)' if len(tr['staff_ids'].split(',')) > 1 else ''}" for tr in cursor.execute("SELECT table_no, staff_ids FROM table_assignments").fetchall() if str(staff_id) in [x.strip() for x in tr['staff_ids'].split(',')]]
    return jsonify({"status": "success", "work_date": t_date, "staff_name": u['full_name'], "role_title": u['role_title'], "today_total_rm": str(total_rm), "order_count": len(rows), "assigned_tables": my_tables, "records": rows}), 200

@app.route('/api/piecework/manager/today', methods=['GET'])
def get_manager_today_piecework():
    t_date = today_str()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        users = [dict(r) for r in cursor.execute("SELECT staff_id, full_name, role_title, branch FROM users ORDER BY staff_id").fetchall()]
        user_map = {u['staff_id']: u['full_name'] for u in users}
        records = [dict(r) for r in cursor.execute('SELECT p.*, u.full_name AS staff_name, u.role_title FROM piecework_ledger p JOIN users u ON p.staff_id = u.staff_id WHERE p.work_date = ? ORDER BY p.ledger_id DESC', (t_date,)).fetchall()]
        summary = []
        for u in users:
            s_recs = [r for r in records if r['staff_id'] == u['staff_id']]
            total = sum((Decimal(str(r['final_amount'])) for r in s_recs), Decimal('0.00')).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
            summary.append({"staff_id": u['staff_id'], "full_name": u['full_name'], "role_title": u['role_title'], "branch": u['branch'], "order_count": len(s_recs), "today_total_rm": str(total)})
        tables = [{"table_no": t['table_no'], "staff_ids": [int(x.strip()) for x in t['staff_ids'].split(',') if x.strip().isdigit()],
                   "staff_names": " + ".join(user_map.get(int(x.strip()), f"#{x}") for x in t['staff_ids'].split(',') if x.strip().isdigit()),
                   "is_split": len(t['staff_ids'].split(',')) > 1} for t in cursor.execute("SELECT table_no, staff_ids FROM table_assignments ORDER BY table_no").fetchall()]
    return jsonify({"status": "success", "work_date": t_date, "staff_summary": summary, "tables": tables, "records": records, "all_staff": users}), 200

@app.route('/api/piecework/handover', methods=['POST'])
def handover_table():
    d = request.get_json() or {}
    table_no, staff_ids = d.get('table_no'), d.get('staff_ids', [])
    if not table_no or not staff_ids: return jsonify({"status": "error", "message": "Table and staff required"}), 400
    ids_csv = ",".join(str(x) for x in sorted(list(set(int(x) for x in staff_ids))))
    now_str, t_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S"), today_str()
    with sqlite3.connect('hr_system.db') as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('INSERT INTO table_assignments (table_no, staff_ids, updated_at) VALUES (?, ?, ?) ON CONFLICT(table_no) DO UPDATE SET staff_ids = excluded.staff_ids, updated_at = excluded.updated_at', (table_no, ids_csv, now_str))
        if bool(d.get('apply_to_today', True)):
            for o in cursor.execute("SELECT order_id, subtotal, created_at FROM orders WHERE table_no = ? AND substr(created_at, 1, 10) = ? AND payment_status != 'Voided'", (table_no, t_date)).fetchall():
                cursor.execute("DELETE FROM piecework_ledger WHERE order_id = ?", (o['order_id'],))
                compute_and_insert_piecework(cursor, o['order_id'], table_no, Decimal(str(o['subtotal'])), o['created_at'])
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/piecework/adjust', methods=['POST'])
def adjust_piecework():
    d = request.get_json() or {}
    new_amt = Decimal(str(d.get('final_amount', '0.00'))).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
    remark = d.get('manager_remark', '').strip()
    if not remark: return jsonify({"status": "error", "message": "Remark required"}), 400
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute("UPDATE piecework_ledger SET final_amount = ?, manager_remark = ? WHERE ledger_id = ?", (float(new_amt), remark, int(d.get('ledger_id', 0))))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/login', methods=['POST'])
def login():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        row = conn.cursor().execute('SELECT staff_id, username, full_name, role_level, role_title, branch, basic_salary, custom_bonus, bank_info, epf_no, ic_no, socso_no, eis_no, tax_no, phone, join_date, department, emergency_contact, assigned_manager FROM users WHERE LOWER(username) = ? AND password = ?',
                                    (d.get('username', '').strip().lower(), d.get('password', '').strip())).fetchone()
    if row: return jsonify({"status": "success", "user": get_user_dict(row)}), 200
    return jsonify({"status": "error", "message": "Invalid username or password"}), 401

@app.route('/api/status', methods=['POST'])
def get_status():
    sid = (request.get_json() or {}).get('staff_id', 1)
    with sqlite3.connect('hr_system.db') as conn:
        cursor = conn.cursor()
        last = cursor.execute('SELECT event_type, event_time, gps_coords, selfie_tag FROM attendance_events WHERE staff_id = ? ORDER BY event_id DESC LIMIT 1', (sid,)).fetchone()
        s_count, t_hrs = cursor.execute("SELECT COUNT(*), COALESCE(SUM(shift_hours), 0) FROM attendance_events WHERE staff_id = ? AND event_type = 'OUT'", (sid,)).fetchone()
        ann = cursor.execute('SELECT title, content, author, created_at FROM announcements ORDER BY id DESC LIMIT 1').fetchone()
    return jsonify({"is_clocked_in": bool(last and last[0] == 'IN'), "clock_in_time": last[1] if (last and last[0] == 'IN') else "",
                    "last_gps": last[2] if last else "1.5152° N, 103.6660° E", "kpi": {"shifts": s_count, "hours": round(t_hrs, 2), "est_ot": round(420.00 + (s_count * 25.0) + (t_hrs * 10.0), 2)},
                    "announcement": {"title": ann[0], "content": ann[1], "author": ann[2], "date": ann[3]} if ann else {"title": "Notice", "content": "Active"}}), 200

@app.route('/api/clock-in', methods=['POST'])
def clock_in():
    d = request.get_json() or {}
    sid, t = d.get('staff_id', 1), datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute('INSERT INTO attendance_events (staff_id, event_type, event_time, shift_hours, location, branch, gps_coords, distance_m, selfie_tag, verify_status) VALUES (?, "IN", ?, 0.0, ?, ?, ?, ?, ?, "On-Time • GPS & Selfie Verified")',
                     (sid, t, d.get('location', 'Sutera Mall Outlet'), d.get('branch', 'Sutera Utama Outlet'), d.get('gps_coords', '1.5152° N, 103.6660° E'), int(d.get('distance_m', 14)), d.get('selfie_tag', f"SELFIE_{sid}.jpg")))
        conn.commit()
    return jsonify({"status": "success", "type": "IN", "time": t}), 200

@app.route('/api/clock-out', methods=['POST'])
def clock_out():
    d = request.get_json() or {}
    sid, now = d.get('staff_id', 1), datetime.now()
    t = now.strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect('hr_system.db') as conn:
        cursor = conn.cursor()
        last = cursor.execute("SELECT event_time FROM attendance_events WHERE staff_id = ? AND event_type = 'IN' ORDER BY event_id DESC LIMIT 1", (sid,)).fetchone()
        diff = max(round((now - datetime.strptime(last[0], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600, 2), 0.02) if last else 8.0
        cursor.execute('INSERT INTO attendance_events (staff_id, event_type, event_time, shift_hours, location, branch, gps_coords, distance_m, selfie_tag, verify_status) VALUES (?, "OUT", ?, ?, ?, ?, ?, ?, ?, "Shift Completed • GPS & Selfie OK")',
                       (sid, t, diff, d.get('location', 'Sutera Mall Outlet'), d.get('branch', 'Sutera Utama Outlet'), d.get('gps_coords', '1.5152° N, 103.6660° E'), int(d.get('distance_m', 16)), d.get('selfie_tag', f"SELFIE_OUT_{sid}.jpg")))
        conn.commit()
    return jsonify({"status": "success", "type": "OUT", "time": t, "total_hours": diff}), 200

@app.route('/api/history', methods=['POST'])
def get_history():
    d = request.get_json() or {}
    sid, view_all, branch_filter, staff_filter = d.get('staff_id', 1), d.get('view_all', False), d.get('branch_filter', 'All Branches'), d.get('staff_filter', 'All Staff')
    with sqlite3.connect('hr_system.db') as conn:
        query = 'SELECT e.event_id, u.staff_id, u.full_name, u.role_title, u.ic_no, e.event_type, e.event_time, e.shift_hours, e.location, COALESCE(e.branch, u.branch), COALESCE(e.gps_coords, "1.5152° N, 103.6660° E"), COALESCE(e.distance_m, 15), COALESCE(e.selfie_tag, "SELFIE_VERIFIED.jpg"), COALESCE(e.verify_status, "GPS & Selfie Verified") FROM attendance_events e JOIN users u ON e.staff_id = u.staff_id WHERE 1=1'
        params = []
        if not view_all: query += ' AND e.staff_id = ?'; params.append(sid)
        else:
            if branch_filter and branch_filter != 'All Branches': query += ' AND COALESCE(e.branch, u.branch) = ?'; params.append(branch_filter)
            if staff_filter and staff_filter != 'All Staff': query += ' AND u.full_name = ?'; params.append(staff_filter)
        rows = conn.cursor().execute(query + ' ORDER BY e.event_id DESC LIMIT 60', params).fetchall()
    return jsonify({"status": "success", "data": [{"event_id": r[0], "staff_id": r[1], "staff_name": r[2], "role_title": r[3], "ic_no": r[4], "type": r[5], "time": r[6], "hours": r[7], "location": r[8], "branch": r[9], "gps_coords": r[10], "distance_m": r[11], "selfie_tag": r[12], "verify_status": r[13]} for r in rows]}), 200

@app.route('/api/leave', methods=['POST'])
def apply_leave():
    d = request.get_json() or {}
    sid = d.get('staff_id', 1)
    with sqlite3.connect('hr_system.db') as conn:
        u_row = conn.cursor().execute('SELECT branch, assigned_manager FROM users WHERE staff_id = ?', (sid,)).fetchone()
        conn.execute('INSERT INTO leave_request (staff_id, branch, assigned_manager, leave_type, start_date, end_date, reason, status) VALUES (?, ?, ?, ?, ?, ?, ?, "Pending")',
                     (sid, u_row[0] if u_row else 'Sutera Utama Outlet', u_row[1] if u_row else 'Eugene Tang', d['leave_type'], d['start_date'], d['end_date'], d.get('reason', '')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/leave-list', methods=['POST'])
def get_leave_list():
    d = request.get_json() or {}
    sid, view_all, branch_filter = d.get('staff_id', 1), d.get('view_all', False), d.get('branch_filter', 'All Branches')
    with sqlite3.connect('hr_system.db') as conn:
        cursor = conn.cursor()
        query = 'SELECT l.leave_id, u.full_name, u.role_title, COALESCE(l.branch, u.branch), COALESCE(l.assigned_manager, u.assigned_manager), l.leave_type, l.start_date, l.end_date, l.reason, l.status, l.reviewer_name, l.review_remark, l.reviewed_at FROM leave_request l JOIN users u ON l.staff_id = u.staff_id WHERE 1=1'
        params = []
        if not view_all: query += ' AND l.staff_id = ?'; params.append(sid)
        elif branch_filter and branch_filter != 'All Branches': query += ' AND COALESCE(l.branch, u.branch) = ?'; params.append(branch_filter)
        rows = cursor.execute(query + ' ORDER BY l.leave_id DESC', params).fetchall()
        app_rows = cursor.execute("SELECT leave_type, start_date, end_date FROM leave_request WHERE staff_id = ? AND status = 'Approved'", (sid,)).fetchall()
    used_al = used_mc = used_hl = 0
    for lt, s_str, e_str in app_rows:
        try: days = max((datetime.strptime(e_str, "%Y-%m-%d") - datetime.strptime(s_str, "%Y-%m-%d")).days + 1, 1)
        except Exception: days = 1
        if lt.startswith('AL'): used_al += days
        elif lt.startswith('MC'): used_mc += days
        elif lt.startswith('HL'): used_hl += days
    return jsonify({"status": "success", "data": [{"id": r[0], "staff_name": r[1], "role_title": r[2], "branch": r[3], "assigned_manager": r[4], "type": r[5], "start": r[6], "end": r[7], "reason": r[8] or "Personal", "status": r[9], "reviewer_name": r[10] or "", "review_remark": r[11] or "", "reviewed_at": r[12] or ""} for r in rows],
                    "quotas": {"al_left": max(12 - used_al, 0), "mc_left": max(14 - used_mc, 0), "hl_left": max(60 - used_hl, 0)}}), 200

@app.route('/api/leave-approve', methods=['POST'])
def approve_leave():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute('UPDATE leave_request SET status = ?, reviewer_name = ?, review_remark = ?, reviewed_at = ? WHERE leave_id = ?',
                     (d.get('status'), d.get('reviewer_name'), d.get('review_remark'), datetime.now().strftime("%Y-%m-%d %H:%M"), d.get('leave_id')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/claim-submit', methods=['POST'])
def submit_claim():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        conn.execute("INSERT INTO expense_claims (staff_id, category, amount, description, claim_date) VALUES (?, ?, ?, ?, ?)",
                     (d.get('staff_id', 1), d['category'], float(d['amount']), d.get('description', ''), today_str()))
        conn.commit()
    return jsonify({"status": "success"}), 200

@app.route('/api/claim-list', methods=['POST'])
def get_claim_list():
    d = request.get_json() or {}
    with sqlite3.connect('hr_system.db') as conn:
        cursor = conn.cursor()
        if d.get('view_all', False): rows = cursor.execute('SELECT c.claim_id, u.full_name, c.category, c.amount, c.description, c.claim_date, c.status, c.reviewer_name, c.review_remark FROM expense_claims c JOIN users u ON c.staff_id = u.staff_id ORDER BY c.claim_id DESC').fetchall()
        else: rows = cursor.execute('SELECT c.claim_id, u.full_name, c.category, c.amount, c.description, c.claim_date, c.status, c.reviewer_name, c.review_remark FROM expense_claims c JOIN users u ON c.staff_id = u.staff_id WHERE c.staff_id = ? ORDER BY c.claim_id DESC', (d.get('staff_id', 1),)).fetchall()
    return jsonify({"status": "success", "data": [{"id": x[0], "staff_name": x[1], "category": x[2], "amount": x[3], "description": x[4], "date": x[5], "status": x[6], "reviewer_name": x[7] or "", "review_remark": x[8] or ""} for x in rows]}), 200

@app.route('/api/payslips-all', methods=['POST'])
def get_all_payslips():
    sid = (request.get_json() or {}).get('staff_id', 1)
    with sqlite3.connect('hr_system.db') as conn:
        cursor = conn.cursor()
        u = get_user_dict(cursor.execute('SELECT staff_id, username, full_name, role_level, role_title, branch, basic_salary, custom_bonus, bank_info, epf_no, ic_no, socso_no, eis_no, tax_no, phone, join_date, department, emergency_contact, assigned_manager FROM users WHERE staff_id = ?', (sid,)).fetchone())
        o_count, t_hrs = cursor.execute("SELECT COUNT(*), COALESCE(SUM(shift_hours), 0) FROM attendance_events WHERE staff_id = ? AND event_type = 'OUT'", (sid,)).fetchone()
        claims = round(float(cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM expense_claims WHERE staff_id = ? AND status = 'Approved'", (sid,)).fetchone()[0]), 2)
        live_piecework = round(float(cursor.execute("SELECT COALESCE(SUM(final_amount), 0) FROM piecework_ledger WHERE staff_id = ?", (sid,)).fetchone()[0]), 2)

    b_pay, c_bonus, live_ot = float(u['basic_salary']), float(u['custom_bonus']), round(420.00 + (o_count * 25.0) + (t_hrs * 10.0), 2)
    def make_my_slip(month, num, period_str, date_str, basic, ot, comm, bonus, claim_amt=0.0, status="Paid"):
        gross = round(basic + ot + comm + bonus + claim_amt, 2)
        emp_epf, emp_socso, emp_eis = round(basic * 0.11, 2), (19.75 if basic <= 4000 else 29.75), round(min(basic, 5000) * 0.002, 2)
        pcb_tax = 0.00 if gross < 3400 else round((gross - 3400) * 0.03, 2)
        total_deduction = round(emp_epf + emp_socso + emp_eis + pcb_tax, 2)
        return {"company_name": "SMARTER POS F&B SDN. BHD.", "company_reg": "201801012345 (1274361-T)", "staff_id": f"EMP-{u['staff_id']:03d}", "staff_name": u['full_name'], "ic_no": u['ic_no'], "role_title": u['role_title'], "department": u['department'], "branch": u['branch'], "bank_info": u['bank_info'], "epf_no": u['epf_no'], "socso_no": u['socso_no'], "eis_no": u['eis_no'], "tax_no": u['tax_no'], "month": month, "month_num": num, "pay_period": period_str, "pay_date": date_str, "status": status, "basic_salary": basic, "ot_pay": ot, "commission": comm, "attendance_bonus": bonus, "claims_reimbursement": claim_amt, "gross_pay": gross, "epf": emp_epf, "socso": emp_socso, "eis": emp_eis, "pcb": pcb_tax, "total_deduction": total_deduction, "employer_epf": round(basic * (0.13 if basic <= 5000 else 0.12), 2), "employer_socso": round(min(basic, 5000) * 0.0175, 2), "employer_eis": emp_eis, "employer_hrdf": round(gross * 0.01, 2), "net_pay": round(gross - total_deduction, 2)}

    return jsonify({"status": "success", "data": {
        "2026": [make_my_slip("December", "12", "01/12/2026 - 31/12/2026", "2026-12-31", b_pay, live_ot, round(380.00 + live_piecework, 2), c_bonus, claims, "Live Sync"), make_my_slip("November", "11", "01/11/2026 - 30/11/2026", "2026-11-30", b_pay, 320.00, 410.00, 150.00), make_my_slip("October", "10", "01/10/2026 - 31/10/2026", "2026-10-31", b_pay, 510.00, 520.00, 150.00)],
        "2025": [make_my_slip("December", "12", "01/12/2025 - 31/12/2025", "2025-12-31", b_pay - 200, 600.00, 800.00, 150.00), make_my_slip("November", "11", "01/11/2025 - 30/11/2025", "2025-11-30", b_pay - 200, 250.00, 350.00, 150.00)]
    }}), 200

@app.route('/api/users', methods=['POST'])
def get_all_users():
    with sqlite3.connect('hr_system.db') as conn:
        rows = conn.cursor().execute('SELECT staff_id, username, full_name, role_level, role_title, branch, basic_salary, custom_bonus, bank_info, epf_no, ic_no, socso_no, eis_no, tax_no, phone, join_date, department, emergency_contact, assigned_manager FROM users ORDER BY staff_id').fetchall()
    return jsonify({"status": "success", "data": [get_user_dict(x) for x in rows]}), 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
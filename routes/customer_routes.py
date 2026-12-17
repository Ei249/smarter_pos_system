from flask import Blueprint, request, jsonify, render_template
from werkzeug.security import generate_password_hash
import sqlite3
import random
import string
from datetime import datetime
from config import DB_PATH
from auth_utils import verify_password
from database import TIER_ORDER, enrich_customer, process_table_checkout

customer_bp = Blueprint('customer_bp', __name__)

@customer_bp.route('/')
@customer_bp.route('/order')
def customer_order_portal():
    return render_template('order.html')

@customer_bp.route('/pos-admin')
@customer_bp.route('/admin')
def pos_admin_portal():
    return render_template('pos_admin.html')

@customer_bp.route('/api/customer/auth', methods=['POST'])
def customer_auth():
    d = request.get_json() or {}
    mode = d.get('mode', 'login')
    contact = d.get('contact', '').strip().lower()
    password = d.get('password', '').strip()
    name = d.get('name', '').strip()
    if not contact or len(password) < 6:
        return jsonify({"status": "error", "message": "请输入有效手机号/邮箱及至少 6 位密码"}), 400

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        row = cursor.execute("SELECT * FROM customers WHERE contact = ?", (contact,)).fetchone()
        if mode == 'register':
            if row: return jsonify({"status": "error", "message": "该账号已注册，请直接登录"}), 409
            display_name = name if name else contact.split('@')[0]
            cursor.execute('INSERT INTO customers (contact, password, display_name, points, total_spent, created_at) VALUES (?, ?, ?, 0, 0.0, ?)',
                           (contact, generate_password_hash(password), display_name, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            conn.commit()
            row = cursor.execute("SELECT * FROM customers WHERE contact = ?", (contact,)).fetchone()
            return jsonify({"status": "success", "customer": enrich_customer(row)}), 200
        else:
            if not row: return jsonify({"status": "error", "message": "账号不存在，请先注册新会员"}), 404
            if not verify_password(cursor, 'customers', 'customer_id', row['customer_id'], row['password'], password):
                return jsonify({"status": "error", "message": "密码错误"}), 401
            conn.commit()
            return jsonify({"status": "success", "customer": enrich_customer(row)}), 200

@customer_bp.route('/api/rewards', methods=['GET'])
def get_rewards():
    contact = request.args.get('contact', '').strip().lower()
    with sqlite3.connect(DB_PATH) as conn:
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

@customer_bp.route('/api/rewards/redeem', methods=['POST'])
def redeem_reward():
    d = request.get_json() or {}
    contact, reward_id = d.get('contact', '').strip().lower(), int(d.get('reward_id', 0))
    with sqlite3.connect(DB_PATH) as conn:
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

@customer_bp.route('/api/customer/orders', methods=['GET'])
def get_customer_orders():
    table, contact = request.args.get('table', '').strip(), request.args.get('contact', '').strip().lower()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        if contact: orders = [dict(r) for r in cursor.execute("SELECT * FROM orders WHERE customer_contact = ? ORDER BY order_id DESC LIMIT 20", (contact,)).fetchall()]
        else: orders = [dict(r) for r in cursor.execute("SELECT * FROM orders WHERE table_no = ? AND customer_contact = 'guest' ORDER BY order_id DESC LIMIT 15", (table,)).fetchall()]
        for o in orders:
            o['items'] = [dict(x) for x in cursor.execute("SELECT item_name, qty, line_total FROM order_items WHERE order_id = ?", (o['order_id'],)).fetchall()]
    return jsonify({"status": "success", "data": orders}), 200

@customer_bp.route('/api/customer/self-checkout', methods=['POST'])
def customer_self_checkout():
    """顾客手机自助买单独立接口（与需员工 JWT 鉴权的收银台接口隔离）"""
    d = request.get_json() or {}
    res, err, code = process_table_checkout(
        d.get('table_no', ''), d.get('cashier_name', 'Self-Pay (Mobile)'), d.get('payment_method', 'DuitNow QR'),
        d.get('customer_contact', 'guest'), d.get('discount_amount', 0.0), d.get('voucher_code', ''), 0.0
    )
    if err: return jsonify({"status": "error", "message": err}), code
    return jsonify(res), 200
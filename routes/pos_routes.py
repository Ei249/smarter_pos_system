from flask import Blueprint, request, jsonify, Response
import sqlite3
import io
import csv
import os
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from config import DB_PATH
from auth_utils import token_required
from database import today_str, enrich_customer, get_table_staff_ids, compute_and_insert_piecework, process_table_checkout

pos_bp = Blueprint('pos_bp', __name__)

@pos_bp.route('/api/pos/menu', methods=['GET'])
def get_pos_menu():
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.cursor().execute("SELECT * FROM menu_items WHERE is_available = 1 ORDER BY item_id").fetchall()]
    return jsonify({"status": "success", "items": rows}), 200

@pos_bp.route('/api/pos/orders', methods=['POST'])
def create_pos_order():
    d = request.get_json() or {}
    table_no = d.get('table_no', 'Table A01')
    customer_contact = d.get('customer_contact', 'guest').strip().lower()
    remarks = d.get('remarks', '').strip()
    cart_items = d.get('items', [])
    if not cart_items: return jsonify({"status": "error", "message": "购物车为空"}), 400

    try:
        with sqlite3.connect(DB_PATH) as conn:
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

@pos_bp.route('/api/pos/table-alert', methods=['POST'])
def set_table_alert():
    d = request.get_json() or {}
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE table_assignments SET service_alert = ? WHERE table_no = ?", (d.get('alert_type', ''), d.get('table_no', '')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@pos_bp.route('/api/pos/admin/verify-voucher', methods=['GET'])
def admin_verify_voucher():
    code, contact = request.args.get('code', '').strip().upper(), request.args.get('contact', '').strip().lower()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.cursor().execute("SELECT * FROM customer_redemptions WHERE voucher_code = ?", (code,)).fetchone()
    if not row: return jsonify({"status": "error", "message": "核销码不存在"}), 404
    if row['is_used'] == 1: return jsonify({"status": "error", "message": "该礼券已被核销使用"}), 400
    if contact and row['customer_contact'] != contact: return jsonify({"status": "error", "message": "该礼券属于其他会员账号"}), 403
    return jsonify({"status": "success", "reward_title": row['reward_title'], "discount_value": row['discount_value']}), 200

@pos_bp.route('/api/pos/admin/tables', methods=['GET'])
@token_required(min_role=1)
def admin_get_tables():
    with sqlite3.connect(DB_PATH) as conn:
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

@pos_bp.route('/api/pos/admin/table-bill', methods=['GET'])
@token_required(min_role=1)
def admin_table_bill():
    table_no = request.args.get('table', '')
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        orders = [dict(r) for r in cursor.execute("SELECT * FROM orders WHERE table_no = ? AND payment_status = 'Unpaid' ORDER BY order_id", (table_no,)).fetchall()]
        sub = svc = sst = grand = Decimal('0.00')
        for o in orders:
            o['items'] = [dict(x) for x in cursor.execute("SELECT item_name, qty, line_total FROM order_items WHERE order_id = ?", (o['order_id'],)).fetchall()]
            sub += Decimal(str(o['subtotal'])); svc += Decimal(str(o['service_charge'])); sst += Decimal(str(o['sst_tax'])); grand += Decimal(str(o['grand_total']))
    return jsonify({"status": "success", "table_no": table_no, "orders": orders, "subtotal": float(sub), "service_charge": float(svc), "sst_tax": float(sst), "grand_total": float(grand)}), 200

@pos_bp.route('/api/pos/admin/transfer-table', methods=['POST'])
@token_required(min_role=1)
def admin_transfer_table():
    d = request.get_json() or {}
    from_t, to_t = d.get('from_table', ''), d.get('to_table', '')
    if not from_t or not to_t or from_t == to_t: return jsonify({"status": "error", "message": "无效桌台"}), 400
    with sqlite3.connect(DB_PATH) as conn:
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

@pos_bp.route('/api/pos/admin/void-order', methods=['POST'])
@token_required(min_role=1)
def admin_void_order():
    order_id = int((request.get_json() or {}).get('order_id', 0))
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE orders SET payment_status = 'Voided' WHERE order_id = ?", (order_id,))
        conn.execute("DELETE FROM piecework_ledger WHERE order_id = ?", (order_id,))
        conn.commit()
    return jsonify({"status": "success"}), 200

@pos_bp.route('/api/pos/admin/checkout', methods=['POST'])
@token_required(min_role=1)
def admin_checkout():
    d = request.get_json() or {}
    res, err, code = process_table_checkout(
        d.get('table_no', ''), d.get('cashier_name', 'Cashier'), d.get('payment_method', 'Cash'),
        d.get('customer_contact', 'guest'), d.get('discount_amount', 0.0),
        d.get('voucher_code', ''), d.get('amount_tendered', 0.0)
    )
    if err: return jsonify({"status": "error", "message": err}), code
    return jsonify(res), 200

@pos_bp.route('/api/pos/admin/receipt/<receipt_no>', methods=['GET'])
@token_required(min_role=1)
def admin_get_receipt(receipt_no):
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        r = cursor.execute("SELECT * FROM receipts WHERE receipt_no = ?", (receipt_no,)).fetchone()
        if not r: return jsonify({"status": "error", "message": "收据不存在"}), 404
        items = [dict(x) for x in cursor.execute('SELECT oi.item_name, oi.qty, oi.line_total FROM order_items oi JOIN orders o ON oi.order_id = o.order_id WHERE o.receipt_no = ?', (receipt_no,)).fetchall()]
    return jsonify({"status": "success", "receipt": dict(r), "items": items}), 200

@pos_bp.route('/api/pos/admin/menu-all', methods=['GET'])
@token_required(min_role=1)
def admin_menu_all():
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        items = [dict(r) for r in conn.cursor().execute("SELECT * FROM menu_items ORDER BY category, item_id").fetchall()]
    return jsonify({"status": "success", "items": items}), 200

@pos_bp.route('/api/pos/admin/menu-add', methods=['POST'])
@token_required(min_role=2)
def admin_menu_add():
    d = request.get_json() or {}
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute('INSERT INTO menu_items (name, category, price, description, image_url, is_available) VALUES (?, ?, ?, ?, ?, 1)',
                     (d['name'], d['category'], float(d['price']), d.get('description', ''), d.get('image_url', '')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@pos_bp.route('/api/pos/admin/menu-update', methods=['POST'])
@token_required(min_role=2)
def admin_menu_update():
    d = request.get_json() or {}
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute('UPDATE menu_items SET name = ?, category = ?, price = ?, description = ?, image_url = ? WHERE item_id = ?',
                     (d['name'], d['category'], float(d['price']), d.get('description', ''), d.get('image_url', ''), int(d['item_id'])))
        conn.commit()
    return jsonify({"status": "success"}), 200

@pos_bp.route('/api/pos/admin/menu-delete', methods=['POST'])
@token_required(min_role=2)
def admin_menu_delete():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM menu_items WHERE item_id = ?", (int((request.get_json() or {}).get('item_id', 0)),))
        conn.commit()
    return jsonify({"status": "success"}), 200

@pos_bp.route('/api/pos/admin/menu-toggle', methods=['POST'])
@token_required(min_role=1)
def admin_menu_toggle():
    d = request.get_json() or {}
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE menu_items SET is_available = ? WHERE item_id = ?", (int(d['is_available']), int(d['item_id'])))
        conn.commit()
    return jsonify({"status": "success"}), 200

@pos_bp.route('/api/pos/admin/members', methods=['GET'])
@token_required(min_role=1)
def admin_get_members():
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.cursor().execute("SELECT * FROM customers ORDER BY total_spent DESC").fetchall()
    return jsonify({"status": "success", "members": [enrich_customer(r) for r in rows]}), 200

@pos_bp.route('/api/pos/admin/sales-today', methods=['GET'])
@token_required(min_role=1)
def admin_sales_today():
    t_date = today_str()
    with sqlite3.connect(DB_PATH) as conn:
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

@pos_bp.route('/api/pos/admin/export-csv', methods=['GET'])
@token_required(min_role=1)
def admin_export_csv():
    t_date = today_str()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.cursor().execute("SELECT * FROM receipts WHERE substr(paid_at, 1, 10) = ? ORDER BY paid_at DESC", (t_date,)).fetchall()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['Receipt No', 'Table', 'Cashier', 'Member', 'Subtotal (RM)', 'Service Charge (RM)', 'SST (RM)', 'Discount (RM)', 'Net Paid (RM)', 'Points Earned', 'Payment Method', 'Paid At'])
    for r in rows: writer.writerow([r['receipt_no'], r['table_no'], r['cashier_name'], r['customer_contact'], r['subtotal'], r['service_charge'], r['sst_tax'], r['discount_amount'], r['net_payable'], r['points_earned'], r['payment_method'], r['paid_at']])
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename=SmarterPOS_Sales_{t_date}.csv"})

@pos_bp.route('/api/pos/admin/backup-db', methods=['POST'])
@token_required(min_role=2)
def admin_backup_db():
    os.makedirs('backups', exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join('backups', f"hr_system_{ts}.db")
    with sqlite3.connect(DB_PATH) as src, sqlite3.connect(backup_path) as dst:
        src.backup(dst)
    files = sorted([f for f in os.listdir('backups') if f.startswith('hr_system_') and f.endswith('.db')], reverse=True)
    for old_file in files[7:]:
        os.remove(os.path.join('backups', old_file))
    return jsonify({"status": "success", "backup_file": backup_path}), 200
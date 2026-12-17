from flask import Blueprint, request, jsonify
import sqlite3
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from config import DB_PATH
from auth_utils import verify_password, generate_token, token_required
from database import get_user_dict, today_str, compute_and_insert_piecework

hr_bp = Blueprint('hr_bp', __name__)

@hr_bp.route('/api/login', methods=['POST'])
def login():
    d = request.get_json() or {}
    username = d.get('username', '').strip().lower()
    password = d.get('password', '').strip()
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        row = cursor.execute('''
            SELECT staff_id, username, full_name, role_level, role_title, branch, basic_salary, custom_bonus,
                   bank_info, epf_no, ic_no, socso_no, eis_no, tax_no, phone, join_date, department,
                   emergency_contact, assigned_manager, password
            FROM users WHERE LOWER(username) = ?
        ''', (username,)).fetchone()
        if row and verify_password(cursor, 'users', 'staff_id', row[0], row[19], password):
            conn.commit()
            user_obj = get_user_dict(row[:19])
            token = generate_token(user_obj)
            return jsonify({"status": "success", "token": token, "user": user_obj}), 200
    return jsonify({"status": "error", "message": "Invalid username or password"}), 401

@hr_bp.route('/api/piecework/today/<int:staff_id>', methods=['GET'])
@token_required(min_role=1)
def get_staff_today_piecework(staff_id):
    t_date = today_str()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        u = cursor.execute("SELECT full_name, role_title FROM users WHERE staff_id = ?", (staff_id,)).fetchone()
        if not u: return jsonify({"status": "error", "message": "Staff not found"}), 404
        rows = [dict(r) for r in cursor.execute("SELECT * FROM piecework_ledger WHERE staff_id = ? AND work_date = ? ORDER BY ledger_id DESC", (staff_id, t_date)).fetchall()]
        total_rm = sum((Decimal(str(r['final_amount'])) for r in rows), Decimal('0.00')).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
        my_tables = [f"{tr['table_no']}{'(平摊)' if len(tr['staff_ids'].split(',')) > 1 else ''}" for tr in cursor.execute("SELECT table_no, staff_ids FROM table_assignments").fetchall() if str(staff_id) in [x.strip() for x in tr['staff_ids'].split(',')]]
    return jsonify({"status": "success", "work_date": t_date, "staff_name": u['full_name'], "role_title": u['role_title'], "today_total_rm": str(total_rm), "order_count": len(rows), "assigned_tables": my_tables, "records": rows}), 200

@hr_bp.route('/api/piecework/manager/today', methods=['GET'])
@token_required(min_role=2)
def get_manager_today_piecework():
    t_date = today_str()
    with sqlite3.connect(DB_PATH) as conn:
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

@hr_bp.route('/api/piecework/handover', methods=['POST'])
@token_required(min_role=2)
def handover_table():
    d = request.get_json() or {}
    table_no, staff_ids = d.get('table_no'), d.get('staff_ids', [])
    if not table_no or not staff_ids: return jsonify({"status": "error", "message": "Table and staff required"}), 400
    ids_csv = ",".join(str(x) for x in sorted(list(set(int(x) for x in staff_ids))))
    now_str, t_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S"), today_str()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('INSERT INTO table_assignments (table_no, staff_ids, updated_at) VALUES (?, ?, ?) ON CONFLICT(table_no) DO UPDATE SET staff_ids = excluded.staff_ids, updated_at = excluded.updated_at', (table_no, ids_csv, now_str))
        if bool(d.get('apply_to_today', True)):
            for o in cursor.execute("SELECT order_id, subtotal, created_at FROM orders WHERE table_no = ? AND substr(created_at, 1, 10) = ? AND payment_status != 'Voided'", (table_no, t_date)).fetchall():
                cursor.execute("DELETE FROM piecework_ledger WHERE order_id = ?", (o['order_id'],))
                compute_and_insert_piecework(cursor, o['order_id'], table_no, Decimal(str(o['subtotal'])), o['created_at'])
        conn.commit()
    return jsonify({"status": "success"}), 200

@hr_bp.route('/api/piecework/adjust', methods=['POST'])
@token_required(min_role=2)
def adjust_piecework():
    d = request.get_json() or {}
    new_amt = Decimal(str(d.get('final_amount', '0.00'))).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP)
    remark = d.get('manager_remark', '').strip()
    if not remark: return jsonify({"status": "error", "message": "Remark required"}), 400
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE piecework_ledger SET final_amount = ?, manager_remark = ? WHERE ledger_id = ?", (float(new_amt), remark, int(d.get('ledger_id', 0))))
        conn.commit()
    return jsonify({"status": "success"}), 200

@hr_bp.route('/api/status', methods=['POST'])
@token_required(min_role=1)
def get_status():
    sid = (request.get_json() or {}).get('staff_id', 1)
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        last = cursor.execute('SELECT event_type, event_time, gps_coords, selfie_tag FROM attendance_events WHERE staff_id = ? ORDER BY event_id DESC LIMIT 1', (sid,)).fetchone()
        s_count, t_hrs = cursor.execute("SELECT COUNT(*), COALESCE(SUM(shift_hours), 0) FROM attendance_events WHERE staff_id = ? AND event_type = 'OUT'", (sid,)).fetchone()
        ann = cursor.execute('SELECT title, content, author, created_at FROM announcements ORDER BY id DESC LIMIT 1').fetchone()
    return jsonify({"is_clocked_in": bool(last and last[0] == 'IN'), "clock_in_time": last[1] if (last and last[0] == 'IN') else "",
                    "last_gps": last[2] if last else "1.5152° N, 103.6660° E", "kpi": {"shifts": s_count, "hours": round(t_hrs, 2), "est_ot": round(420.00 + (s_count * 25.0) + (t_hrs * 10.0), 2)},
                    "announcement": {"title": ann[0], "content": ann[1], "author": ann[2], "date": ann[3]} if ann else {"title": "Notice", "content": "Active"}}), 200

@hr_bp.route('/api/clock-in', methods=['POST'])
@token_required(min_role=1)
def clock_in():
    d = request.get_json() or {}
    sid, t = d.get('staff_id', 1), datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute('INSERT INTO attendance_events (staff_id, event_type, event_time, shift_hours, location, branch, gps_coords, distance_m, selfie_tag, verify_status) VALUES (?, "IN", ?, 0.0, ?, ?, ?, ?, ?, "On-Time • GPS & Selfie Verified")',
                     (sid, t, d.get('location', 'Sutera Mall Outlet'), d.get('branch', 'Sutera Utama Outlet'), d.get('gps_coords', '1.5152° N, 103.6660° E'), int(d.get('distance_m', 14)), d.get('selfie_tag', f"SELFIE_{sid}.jpg")))
        conn.commit()
    return jsonify({"status": "success", "type": "IN", "time": t}), 200

@hr_bp.route('/api/clock-out', methods=['POST'])
@token_required(min_role=1)
def clock_out():
    d = request.get_json() or {}
    sid, now = d.get('staff_id', 1), datetime.now()
    t = now.strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        last = cursor.execute("SELECT event_time FROM attendance_events WHERE staff_id = ? AND event_type = 'IN' ORDER BY event_id DESC LIMIT 1", (sid,)).fetchone()
        diff = max(round((now - datetime.strptime(last[0], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600, 2), 0.02) if last else 8.0
        cursor.execute('INSERT INTO attendance_events (staff_id, event_type, event_time, shift_hours, location, branch, gps_coords, distance_m, selfie_tag, verify_status) VALUES (?, "OUT", ?, ?, ?, ?, ?, ?, ?, "Shift Completed • GPS & Selfie OK")',
                       (sid, t, diff, d.get('location', 'Sutera Mall Outlet'), d.get('branch', 'Sutera Utama Outlet'), d.get('gps_coords', '1.5152° N, 103.6660° E'), int(d.get('distance_m', 16)), d.get('selfie_tag', f"SELFIE_OUT_{sid}.jpg")))
        conn.commit()
    return jsonify({"status": "success", "type": "OUT", "time": t, "total_hours": diff}), 200

@hr_bp.route('/api/history', methods=['POST'])
@token_required(min_role=1)
def get_history():
    d = request.get_json() or {}
    sid, view_all, branch_filter, staff_filter = d.get('staff_id', 1), d.get('view_all', False), d.get('branch_filter', 'All Branches'), d.get('staff_filter', 'All Staff')
    with sqlite3.connect(DB_PATH) as conn:
        query = 'SELECT e.event_id, u.staff_id, u.full_name, u.role_title, u.ic_no, e.event_type, e.event_time, e.shift_hours, e.location, COALESCE(e.branch, u.branch), COALESCE(e.gps_coords, "1.5152° N, 103.6660° E"), COALESCE(e.distance_m, 15), COALESCE(e.selfie_tag, "SELFIE_VERIFIED.jpg"), COALESCE(e.verify_status, "GPS & Selfie Verified") FROM attendance_events e JOIN users u ON e.staff_id = u.staff_id WHERE 1=1'
        params = []
        if not view_all: query += ' AND e.staff_id = ?'; params.append(sid)
        else:
            if branch_filter and branch_filter != 'All Branches': query += ' AND COALESCE(e.branch, u.branch) = ?'; params.append(branch_filter)
            if staff_filter and staff_filter != 'All Staff': query += ' AND u.full_name = ?'; params.append(staff_filter)
        rows = conn.cursor().execute(query + ' ORDER BY e.event_id DESC LIMIT 60', params).fetchall()
    return jsonify({"status": "success", "data": [{"event_id": r[0], "staff_id": r[1], "staff_name": r[2], "role_title": r[3], "ic_no": r[4], "type": r[5], "time": r[6], "hours": r[7], "location": r[8], "branch": r[9], "gps_coords": r[10], "distance_m": r[11], "selfie_tag": r[12], "verify_status": r[13]} for r in rows]}), 200

@hr_bp.route('/api/leave', methods=['POST'])
@token_required(min_role=1)
def apply_leave():
    d = request.get_json() or {}
    sid = d.get('staff_id', 1)
    with sqlite3.connect(DB_PATH) as conn:
        u_row = conn.cursor().execute('SELECT branch, assigned_manager FROM users WHERE staff_id = ?', (sid,)).fetchone()
        conn.execute('INSERT INTO leave_request (staff_id, branch, assigned_manager, leave_type, start_date, end_date, reason, status) VALUES (?, ?, ?, ?, ?, ?, ?, "Pending")',
                     (sid, u_row[0] if u_row else 'Sutera Utama Outlet', u_row[1] if u_row else 'Eugene Tang', d['leave_type'], d['start_date'], d['end_date'], d.get('reason', '')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@hr_bp.route('/api/leave-list', methods=['POST'])
@token_required(min_role=1)
def get_leave_list():
    d = request.get_json() or {}
    sid, view_all, branch_filter = d.get('staff_id', 1), d.get('view_all', False), d.get('branch_filter', 'All Branches')
    with sqlite3.connect(DB_PATH) as conn:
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

@hr_bp.route('/api/leave-approve', methods=['POST'])
@token_required(min_role=2)
def approve_leave():
    d = request.get_json() or {}
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute('UPDATE leave_request SET status = ?, reviewer_name = ?, review_remark = ?, reviewed_at = ? WHERE leave_id = ?',
                     (d.get('status'), d.get('reviewer_name'), d.get('review_remark'), datetime.now().strftime("%Y-%m-%d %H:%M"), d.get('leave_id')))
        conn.commit()
    return jsonify({"status": "success"}), 200

@hr_bp.route('/api/claim-submit', methods=['POST'])
@token_required(min_role=1)
def submit_claim():
    d = request.get_json() or {}
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO expense_claims (staff_id, category, amount, description, claim_date) VALUES (?, ?, ?, ?, ?)",
                     (d.get('staff_id', 1), d['category'], float(d['amount']), d.get('description', ''), today_str()))
        conn.commit()
    return jsonify({"status": "success"}), 200

@hr_bp.route('/api/claim-list', methods=['POST'])
@token_required(min_role=1)
def get_claim_list():
    d = request.get_json() or {}
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if d.get('view_all', False): rows = cursor.execute('SELECT c.claim_id, u.full_name, c.category, c.amount, c.description, c.claim_date, c.status, c.reviewer_name, c.review_remark FROM expense_claims c JOIN users u ON c.staff_id = u.staff_id ORDER BY c.claim_id DESC').fetchall()
        else: rows = cursor.execute('SELECT c.claim_id, u.full_name, c.category, c.amount, c.description, c.claim_date, c.status, c.reviewer_name, c.review_remark FROM expense_claims c JOIN users u ON c.staff_id = u.staff_id WHERE c.staff_id = ? ORDER BY c.claim_id DESC', (d.get('staff_id', 1),)).fetchall()
    return jsonify({"status": "success", "data": [{"id": x[0], "staff_name": x[1], "category": x[2], "amount": x[3], "description": x[4], "date": x[5], "status": x[6], "reviewer_name": x[7] or "", "review_remark": x[8] or ""} for x in rows]}), 200

@hr_bp.route('/api/payslips-all', methods=['POST'])
@token_required(min_role=1)
def get_all_payslips():
    sid = (request.get_json() or {}).get('staff_id', 1)
    with sqlite3.connect(DB_PATH) as conn:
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

@hr_bp.route('/api/users', methods=['POST'])
@token_required(min_role=2)
def get_all_users():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.cursor().execute('SELECT staff_id, username, full_name, role_level, role_title, branch, basic_salary, custom_bonus, bank_info, epf_no, ic_no, socso_no, eis_no, tax_no, phone, join_date, department, emergency_contact, assigned_manager FROM users ORDER BY staff_id').fetchall()
    return jsonify({"status": "success", "data": [get_user_dict(x) for x in rows]}), 200
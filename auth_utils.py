from functools import wraps
from datetime import datetime, timedelta, timezone
from flask import request, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
import jwt
from config import SECRET_KEY, JWT_EXPIRY_HOURS

def verify_password(cursor, table, id_col, row_id, stored_pw, input_pw):
    if not stored_pw:
        return False
    if stored_pw.startswith(('scrypt:', 'pbkdf2:')):
        return check_password_hash(stored_pw, input_pw)
    if stored_pw == input_pw:
        new_hash = generate_password_hash(input_pw)
        cursor.execute(f"UPDATE {table} SET password = ? WHERE {id_col} = ?", (new_hash, row_id))
        return True
    return False

def generate_token(user_dict):
    payload = {
        "staff_id": user_dict["staff_id"],
        "username": user_dict["username"],
        "full_name": user_dict["full_name"],
        "role_level": user_dict["role_level"],
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRY_HOURS)
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")

def token_required(min_role=1):
    """后端接口 JWT + 角色等级鉴权装饰器（防止越权调用敏感接口）"""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            auth_header = request.headers.get("Authorization", "")
            token = ""
            if auth_header.startswith("Bearer "):
                token = auth_header.split(" ", 1)[1].strip()
            elif request.args.get("token"):
                token = request.args.get("token", "").strip()

            if not token:
                return jsonify({"status": "error", "message": "未授权：缺少登录令牌 (Missing JWT Token)"}), 401
            try:
                payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
            except jwt.ExpiredSignatureError:
                return jsonify({"status": "error", "message": "登录已过期，请重新登录"}), 401
            except jwt.InvalidTokenError:
                return jsonify({"status": "error", "message": "无效的登录令牌"}), 401

            if int(payload.get("role_level", 0)) < min_role:
                return jsonify({"status": "error", "message": f"权限不足：此操作需要 L{min_role} 及以上管理权限"}), 403

            request.current_user = payload
            return f(*args, **kwargs)
        return wrapper
    return decorator
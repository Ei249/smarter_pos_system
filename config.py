import os

DB_PATH = "hr_system.db"
SECRET_KEY = os.environ.get("SMARTERPOS_SECRET", "SmarterPOS-Enterprise-JWT-Key-2026")
JWT_EXPIRY_HOURS = 12
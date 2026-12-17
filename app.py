# cSpell:disable
from flask import Flask
from database import init_db
from routes.hr_routes import hr_bp
from routes.pos_routes import pos_bp
from routes.customer_routes import customer_bp

app = Flask(__name__)

@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

init_db()
app.register_blueprint(hr_bp)
app.register_blueprint(pos_bp)
app.register_blueprint(customer_bp)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
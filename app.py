"""
双模型教学对比助手 — 入口文件
"""
from flask import Flask
from flask_cors import CORS
from config import MAX_UPLOAD_SIZE
from routes import register_routes
from routes_admin import register_admin_routes

app = Flask(__name__, static_folder="static", static_url_path="")
app.config['MAX_CONTENT_LENGTH'] = MAX_UPLOAD_SIZE
CORS(app)
register_routes(app)
register_admin_routes(app)

if __name__ == "__main__":
    print("=" * 50)
    print("  模型对比助手")
    print("  http://localhost:8100")
    print("=" * 50)
    app.run(host="0.0.0.0", port=8100, debug=False, threaded=True)

import os
from dotenv import load_dotenv

load_dotenv()

from app import create_app

app = create_app()

if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    raw_port = os.getenv("PORT", "5000").strip()
    port = int(raw_port) if raw_port.isdigit() else 5000
    app.run(host=host, port=port, debug=app.config["DEBUG"])

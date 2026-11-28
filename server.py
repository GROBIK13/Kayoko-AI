from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "name": "KAJOKO-AI",
        "version": "5.8",
        "status": "online"
    })

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    message = data.get("message", "").strip()

    if not message:
        return jsonify({"error": "Пустое сообщение"}), 400

    # Здесь позже подключим настоящую модель KOJOKO v5.8
    return jsonify({
        "response": "Модель пока не подключена.",
        "model": "KOJOKO v5.8"
    })

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)


from flask import Flask, request, jsonify, render_template
import requests

app = Flask(__name__)

@app.route("/")
def home():
    return render_template("index.html")

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json()
    user_message = data.get("message")

    try:
        response = requests.post(
            "http://localhost:11434/api/generate",
            json={
                "model": "llama3.2",
                "prompt": user_message,
                "stream": False
            }
        )

        result = response.json()
        reply = result["response"]

    except Exception as e:
        reply = "AI Error: " + str(e)

    return jsonify({"reply": reply})

if __name__ == "__main__":
    app.run(debug=True)
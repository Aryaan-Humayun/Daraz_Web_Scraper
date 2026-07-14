import asyncio
import time
from collections import defaultdict

from flask import Flask, jsonify, render_template, request
from flask_cors import CORS

from scraper import scrape_daraz_product
from validators import validate_daraz_url

app = Flask(__name__)
CORS(app)

SCRAPE_TIMEOUT_SECONDS = 45
RATE_LIMIT_MAX_REQUESTS = 10
RATE_LIMIT_WINDOW_SECONDS = 60

request_log: dict[str, list[float]] = defaultdict(list)


def is_rate_limited(ip: str) -> bool:
    now = time.time()
    recent = [t for t in request_log[ip] if now - t < RATE_LIMIT_WINDOW_SECONDS]
    if len(recent) >= RATE_LIMIT_MAX_REQUESTS:
        request_log[ip] = recent
        return True
    recent.append(now)
    request_log[ip] = recent
    return False


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/api/scrape", methods=["POST"])
def scrape():
    ip = request.remote_addr or "unknown"
    if is_rate_limited(ip):
        return jsonify({"error": "Rate limit exceeded. Please wait a moment and try again."}), 429

    body = request.get_json(silent=True) or {}
    url = body.get("url", "")

    is_valid, result = validate_daraz_url(url)
    if not is_valid:
        return jsonify(
            {"error": "Invalid Daraz product URL. Please provide a link like https://www.daraz.pk/products/..."}
        ), 400

    cleaned_url = result
    start = time.time()
    print(f"Scraping: {cleaned_url}")

    try:
        product = asyncio.run(
            asyncio.wait_for(scrape_daraz_product(cleaned_url), timeout=SCRAPE_TIMEOUT_SECONDS)
        )
    except asyncio.TimeoutError:
        print(f"Scrape timed out after {time.time() - start:.1f}s: {cleaned_url}")
        return jsonify({"error": "Scraping timed out. Please try again."}), 500

    print(f"Finished scraping {cleaned_url} in {time.time() - start:.1f}s")

    if "error" in product:
        return jsonify({"error": product["error"]}), 500

    return jsonify(product), 200


@app.errorhandler(404)
def not_found(_error):
    return jsonify({"error": "Not found"}), 404


@app.errorhandler(500)
def server_error(_error):
    return jsonify({"error": "Internal server error"}), 500


if __name__ == "__main__":
    app.run(debug=True, port=5000)

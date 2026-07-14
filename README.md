---
title: Daraz Product Scraper
emoji: 🛒
colorFrom: orange
colorTo: red
sdk: docker
app_port: 7860
pinned: false
---

# Daraz Product Scraper

Paste any Daraz.pk product link to scrape and display full product details including title, price, images, specs, ratings, and reviews.

## Run Locally

```
pip install -r requirements.txt
playwright install chromium
python app.py
```

Open http://localhost:5000

## Deploy on Railway

Connect your GitHub repo to Railway. Railway auto detects the Procfile and builds the app. The first deploy takes 3 to 5 minutes since it needs to install Chromium.

## Tech Stack

- Flask
- Playwright
- BeautifulSoup4
- Tailwind CSS

## API

`POST /api/scrape` with body `{"url": "daraz.pk product link"}` returns the full product JSON (title, brand, price, images, description, specifications, rating, reviews, seller, and more).

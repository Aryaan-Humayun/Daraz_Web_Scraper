import asyncio
import json
import re
import sys
from datetime import datetime, timezone

from playwright.async_api import async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from config import BROWSER_TIMEOUT, MAX_REVIEWS

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

STEALTH_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
window.chrome = { runtime: {} };
"""

JSON_LD_PATTERN = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
NEXT_DATA_PATTERN = re.compile(
    r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL
)
PAGE_DATA_VAR_NAMES = [
    "__moduleData__",
    "window.pageData",
    "pageData",
    "__INITIAL_STATE__",
    "__NUXT__",
]


async def get_browser_context():
    """Launch a stealth headless Chromium browser and return (playwright, browser, context)."""
    playwright = await async_playwright().start()
    browser = await playwright.chromium.launch(
        headless=True,
        args=[
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
        ],
    )
    context = await browser.new_context(
        user_agent=USER_AGENT,
        viewport={"width": 1920, "height": 1080},
        locale="en-US",
    )
    await context.add_init_script(STEALTH_SCRIPT)
    return playwright, browser, context


def _extract_balanced_json(text: str, start_idx: int) -> str | None:
    """Return the JSON substring starting at the '{' found at start_idx, matching braces."""
    depth = 0
    in_string = False
    escape = False
    for i in range(start_idx, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start_idx : i + 1]
    return None


def _extract_page_data_blob(html: str) -> dict | None:
    for var_name in PAGE_DATA_VAR_NAMES:
        match = re.search(re.escape(var_name) + r"\s*=\s*(\{)", html)
        if not match:
            continue
        json_str = _extract_balanced_json(html, match.start(1))
        if not json_str:
            continue
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            continue
    return None


def _extract_next_data(html: str) -> dict | None:
    match = NEXT_DATA_PATTERN.search(html)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def _extract_json_ld(html: str) -> dict | None:
    for block in JSON_LD_PATTERN.findall(html):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        candidates = data if isinstance(data, list) else [data]
        for item in candidates:
            if isinstance(item, dict) and item.get("@type") == "Product":
                return item
    return None


def _deep_search(obj, candidate_keys: list[str]):
    """Recursively search a nested dict/list for the first non empty value among candidate keys."""
    if isinstance(obj, dict):
        for key in candidate_keys:
            if key in obj and obj[key] not in (None, "", [], {}):
                return obj[key]
        for value in obj.values():
            found = _deep_search(value, candidate_keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _deep_search(item, candidate_keys)
            if found is not None:
                return found
    return None


def _first_present(*values):
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return None


def _normalize_image_list(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, dict):
        raw = [raw]
    images = []
    for item in raw:
        if isinstance(item, str):
            images.append(item)
        elif isinstance(item, dict):
            url = _first_present(
                item.get("url"), item.get("src"), item.get("image"), item.get("big")
            )
            if url:
                images.append(url)
    seen = set()
    deduped = []
    for img in images:
        if img not in seen:
            seen.add(img)
            deduped.append(img)
    return deduped


def _normalize_specifications(raw) -> list[dict]:
    specs = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            specs.append({"key": str(key), "value": str(value)})
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            key = _first_present(item.get("key"), item.get("name"), item.get("attrName"))
            value = _first_present(item.get("value"), item.get("attrValue"))
            if key and value:
                specs.append({"key": str(key), "value": str(value)})
    return specs


def _normalize_reviews(raw) -> list[dict]:
    reviews = []
    if not isinstance(raw, list):
        return reviews
    for item in raw[:MAX_REVIEWS]:
        if not isinstance(item, dict):
            continue
        reviews.append(
            {
                "author": str(
                    _first_present(
                        item.get("author"), item.get("reviewerName"), item.get("buyerName")
                    )
                    or "Anonymous"
                ),
                "stars": int(
                    _first_present(item.get("stars"), item.get("rating"), item.get("ratingScore"))
                    or 0
                ),
                "date": str(
                    _first_present(item.get("date"), item.get("reviewDate"), item.get("createTime"))
                    or ""
                ),
                "text": str(
                    _first_present(
                        item.get("text"), item.get("content"), item.get("reviewContent")
                    )
                    or ""
                ),
                "images": _normalize_image_list(
                    item.get("images") or item.get("reviewImages")
                ),
            }
        )
    return reviews


def _normalize_variants(raw) -> list[dict]:
    variants = []
    if not isinstance(raw, list):
        return variants
    for item in raw:
        if not isinstance(item, dict):
            continue
        variant_type = _first_present(item.get("type"), item.get("name"), item.get("propName"))
        raw_options = item.get("options") or item.get("values") or item.get("propValues") or []
        options = []
        if isinstance(raw_options, list):
            for opt in raw_options:
                if isinstance(opt, str):
                    options.append(opt)
                elif isinstance(opt, dict):
                    val = _first_present(opt.get("name"), opt.get("value"), opt.get("text"))
                    if val:
                        options.append(str(val))
        if variant_type and options:
            variants.append({"type": str(variant_type), "options": options})
    return variants


def _build_product_from_json(data) -> dict:
    """Best effort extraction of ScrapedProduct fields from an arbitrary JSON blob."""
    if not isinstance(data, dict):
        return {}

    product: dict = {}

    # __moduleData__ nests the real product record at data.root.fields.product.
    # A blob-wide deep search for "title"/"name" can match noise first (e.g. a
    # variant option's "title" under fields.productOption, which sorts before
    # fields.product in this blob), so try the known-good path first.
    module_fields = data.get("data", {}).get("root", {}).get("fields") if isinstance(data.get("data"), dict) else None
    module_product = module_fields.get("product") if isinstance(module_fields, dict) else None

    title = module_product.get("title") if isinstance(module_product, dict) else None
    if not title:
        title = _deep_search(data, ["title", "name", "productTitle", "skuName", "displayName"])
    if title:
        product["title"] = str(title)

    brand = module_product.get("brand") if isinstance(module_product, dict) else None
    if not brand:
        brand = _deep_search(data, ["brandName", "brand"])
    if isinstance(brand, dict):
        brand = brand.get("name")
    if brand:
        product["brand"] = str(brand)

    breadcrumbs_raw = _deep_search(data, ["breadcrumb", "breadcrumbs", "categoryPath", "category"])
    crumbs = []
    if isinstance(breadcrumbs_raw, list):
        for crumb in breadcrumbs_raw:
            if isinstance(crumb, str):
                crumbs.append(crumb)
            elif isinstance(crumb, dict):
                name = _first_present(crumb.get("name"), crumb.get("title"))
                if name:
                    crumbs.append(str(name))
    elif isinstance(breadcrumbs_raw, str):
        # JSON-LD often gives a single "A > B > C" string instead of a list.
        crumbs = [part.strip() for part in breadcrumbs_raw.split(">") if part.strip()]
    if crumbs:
        product["category_breadcrumbs"] = crumbs

    current_price = _deep_search(data, ["salePrice", "currentPrice", "price", "skuPrice"])
    if isinstance(current_price, dict):
        current_price = _first_present(current_price.get("price"), current_price.get("lowPrice"))
    if current_price:
        product["current_price"] = str(current_price)

    original_price = _deep_search(
        data, ["originalPrice", "listPrice", "strikePrice", "priceBeforeDiscount"]
    )
    if original_price:
        product["original_price"] = str(original_price)

    discount_percentage = _deep_search(data, ["discount", "discountPercentage", "discountRate"])
    if discount_percentage:
        product["discount_percentage"] = str(discount_percentage)

    currency = _deep_search(data, ["currency", "currencyCode", "priceCurrency"])
    if currency:
        product["currency"] = str(currency)

    images = _normalize_image_list(_deep_search(data, ["images", "gallery", "skuImages", "image"]))
    if images:
        product["images"] = images

    description_html = _deep_search(data, ["description", "descriptionHtml", "htmlContent"])
    if description_html:
        product["description_html"] = str(description_html)

    specifications = _normalize_specifications(
        _deep_search(data, ["specifications", "attributes", "productAttributes"])
    )
    if specifications:
        product["specifications"] = specifications

    rating_average = _deep_search(data, ["averageRating", "ratingAverage", "ratingValue"])
    total_ratings = _deep_search(data, ["totalRatings", "ratingCount"])
    total_reviews = _deep_search(data, ["totalReviews", "reviewsCount"]) or total_ratings
    breakdown_raw = _deep_search(data, ["ratingBreakdown", "starBreakdown", "ratingDistribution"])
    breakdown = None
    if isinstance(breakdown_raw, dict):
        breakdown = {
            "five": int(_first_present(breakdown_raw.get("5"), breakdown_raw.get("five")) or 0),
            "four": int(_first_present(breakdown_raw.get("4"), breakdown_raw.get("four")) or 0),
            "three": int(_first_present(breakdown_raw.get("3"), breakdown_raw.get("three")) or 0),
            "two": int(_first_present(breakdown_raw.get("2"), breakdown_raw.get("two")) or 0),
            "one": int(_first_present(breakdown_raw.get("1"), breakdown_raw.get("one")) or 0),
        }
    if rating_average or total_ratings:
        product["rating"] = {
            "average": float(rating_average) if rating_average not in (None, "") else None,
            "total_ratings": int(total_ratings or 0),
            "total_reviews": int(total_reviews or 0),
            "breakdown": breakdown,
        }

    reviews = _normalize_reviews(_deep_search(data, ["reviews", "reviewList", "buyerReviews"]))
    if reviews:
        product["reviews"] = reviews

    seller_raw = _deep_search(data, ["seller", "sellerInfo", "shop"])
    if isinstance(seller_raw, dict):
        seller_name = _first_present(
            seller_raw.get("name"), seller_raw.get("sellerName"), seller_raw.get("shopName")
        )
        seller_rating = _first_present(seller_raw.get("rating"), seller_raw.get("sellerRating"))
        if seller_name or seller_rating:
            product["seller"] = {
                "name": str(seller_name) if seller_name else None,
                "rating": str(seller_rating) if seller_rating else None,
            }

    variants = _normalize_variants(_deep_search(data, ["variants", "skuBase", "variations"]))
    if variants:
        product["variants"] = variants

    return product


async def _extract_dom_fallback(page) -> dict:
    """Best effort DOM extraction. Selectors are approximate and may need tuning per FR8."""
    data: dict = {}

    try:
        h1 = await page.query_selector("h1")
        if h1:
            text = (await h1.inner_text()).strip()
            if text:
                data["title"] = text
    except Exception:
        pass

    try:
        price_el = await page.query_selector("span.pdp-price")
        if price_el:
            data["current_price"] = (await price_el.inner_text()).strip()
    except Exception:
        pass

    try:
        original_price_el = await page.query_selector(
            "span.pdp-price_type_deleted, del.pdp-price"
        )
        if original_price_el:
            data["original_price"] = (await original_price_el.inner_text()).strip()
    except Exception:
        pass

    try:
        discount_el = await page.query_selector(".pdp-product-price__discount")
        if discount_el:
            data["discount_percentage"] = (await discount_el.inner_text()).strip()
    except Exception:
        pass

    try:
        images = await page.eval_on_selector_all(
            ".gallery-preview-panel img, .pdp-mod-common-image img, .item-gallery img",
            "els => els.map(e => e.getAttribute('src') || e.getAttribute('data-src')).filter(Boolean)",
        )
        if images:
            seen = set()
            deduped = [img for img in images if not (img in seen or seen.add(img))]
            data["images"] = deduped
    except Exception:
        pass

    try:
        crumbs = await page.eval_on_selector_all(
            "[class*='breadcrumb'] a",
            "els => els.map(e => e.innerText.trim()).filter(Boolean)",
        )
        if crumbs:
            data["category_breadcrumbs"] = crumbs
    except Exception:
        pass

    try:
        description_el = await page.query_selector(
            ".html-content.detail-content, .pdp-product-detail .detail-content"
        )
        description_html = (await description_el.inner_html()).strip() if description_el else ""
        if len(description_html) < 30:
            # Sellers often leave the long-form description empty; the highlights
            # block is a shorter but reliably populated summary to fall back on.
            highlights_el = await page.query_selector(".html-content.pdp-product-highlights")
            if highlights_el:
                description_html = (await highlights_el.inner_html()).strip()
        if description_html:
            data["description_html"] = description_html
    except Exception:
        pass

    try:
        # Each spec row has no ":" separator between key/value in the markup
        # (<li><span class="key-title">Brand</span><div class="key-value">No Brand</div></li>),
        # so key/value must be read from their own child elements, not split from text.
        spec_rows = await page.eval_on_selector_all(
            ".specification-keys .key-li, .pdp-product-specification li",
            """els => els.map(li => {
                const keyEl = li.querySelector('.key-title');
                const valEl = li.querySelector('.key-value');
                return {
                    key: (keyEl ? keyEl.innerText : '').trim(),
                    value: (valEl ? valEl.innerText : '').trim(),
                };
            }).filter(s => s.key && s.value)""",
        )
        if spec_rows:
            data["specifications"] = spec_rows
    except Exception:
        pass

    try:
        rating_el = await page.query_selector(".score-average")
        if rating_el:
            rating_text = (await rating_el.inner_text()).strip()
            try:
                average = float(rating_text)
            except ValueError:
                average = None

            total_ratings = 0
            count_el = await page.query_selector(".pdp-review-summary__link")
            if count_el:
                count_text = (await count_el.inner_text()).strip()
                digits = re.search(r"\d+", count_text)
                if digits:
                    total_ratings = int(digits.group())

            data["rating"] = {
                "average": average,
                "total_ratings": total_ratings,
                "total_reviews": total_ratings,
                "breakdown": None,
            }
    except Exception:
        pass

    try:
        review_cards = await page.query_selector_all(".mod-reviews .item")
        reviews = []
        for card in review_cards[:MAX_REVIEWS]:
            try:
                author_el = await card.query_selector(".middle span")
                text_el = await card.query_selector(".item-content .content")
                date_el = await card.query_selector(".middle .date, .item-content .date")
                # Stars are drawn as SVG paths; a filled star's masked path uses the
                # brand yellow fill, an empty star's uses gray - count the yellow ones.
                filled_star_count = await card.eval_on_selector_all(
                    ".top path[mask]",
                    "paths => paths.filter(p => (p.getAttribute('style') || '').includes('255, 200, 60')).length",
                )
                reviews.append(
                    {
                        "author": (await author_el.inner_text()).strip()
                        if author_el
                        else "Anonymous",
                        "stars": filled_star_count,
                        "date": (await date_el.inner_text()).strip() if date_el else "",
                        "text": (await text_el.inner_text()).strip() if text_el else "",
                        "images": [],
                    }
                )
            except Exception:
                continue
        if reviews:
            data["reviews"] = reviews
    except Exception:
        pass

    try:
        seller_name_el = await page.query_selector(
            ".seller-name__detail-name, .seller-name__detail"
        )
        seller_rating_el = await page.query_selector(".seller-info-value.rating-positive")
        if seller_name_el or seller_rating_el:
            data["seller"] = {
                "name": (await seller_name_el.inner_text()).strip() if seller_name_el else None,
                "rating": (await seller_rating_el.inner_text()).strip()
                if seller_rating_el
                else None,
            }
    except Exception:
        pass

    return data


async def scrape_daraz_product(url: str) -> dict:
    playwright = None
    browser = None
    try:
        playwright, browser, context = await get_browser_context()
        page = await context.new_page()

        await page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_TIMEOUT)
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except PlaywrightTimeoutError:
            # Daraz keeps background ad/analytics/polling requests alive indefinitely,
            # so the page rarely reaches true networkidle. DOM content is already
            # usable after domcontentloaded, so treat this as best effort, not fatal.
            pass

        html = await page.content()

        json_ld_data = _extract_json_ld(html)
        page_data = _extract_next_data(html) or _extract_page_data_blob(html)

        product = _build_product_from_json(page_data) if page_data else {}

        if not product.get("title") or not product.get("current_price"):
            dom_data = await _extract_dom_fallback(page)
            for key, value in dom_data.items():
                if not product.get(key):
                    product[key] = value

        if json_ld_data:
            supplementary = _build_product_from_json(json_ld_data)
            for key, value in supplementary.items():
                if not product.get(key):
                    product[key] = value

        if not product.get("title"):
            return {
                "error": "Could not extract product data. The page may not be a valid "
                "Daraz product or the page layout has changed."
            }

        product.setdefault("brand", None)
        product.setdefault("category_breadcrumbs", [])
        product.setdefault("original_price", None)
        product.setdefault("discount_percentage", None)
        product.setdefault("currency", "PKR")
        product.setdefault("images", [])
        product.setdefault("description_html", "")
        product.setdefault("specifications", [])
        product.setdefault("rating", None)
        product.setdefault("reviews", [])
        product.setdefault("seller", None)
        product.setdefault("variants", [])
        product["url"] = url
        product["scraped_at"] = datetime.now(timezone.utc).isoformat()

        return product

    except PlaywrightTimeoutError as exc:
        return {"error": f"Timed out while loading the page: {exc}"}
    except Exception as exc:
        return {"error": f"Failed to scrape product: {exc}"}
    finally:
        if browser:
            await browser.close()
        if playwright:
            await playwright.stop()


if __name__ == "__main__":
    test_url = sys.argv[1] if len(sys.argv) > 1 else "https://www.daraz.pk/products/example-i123456789.html"
    result = asyncio.run(scrape_daraz_product(test_url))
    print(json.dumps(result, indent=2, default=str))

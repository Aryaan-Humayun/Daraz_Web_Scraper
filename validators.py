import re
from urllib.parse import urlparse

from config import DARAZ_DOMAIN

PRODUCT_PATH_PATTERN = re.compile(r"/products/[\w\-]*-i\d+.*\.html", re.IGNORECASE)


def validate_daraz_url(url: str) -> tuple[bool, str]:
    """Validate that a URL is a Daraz.pk product link.

    Returns (True, cleaned_url) on success, or (False, error_message) on failure.
    """
    if not url or not isinstance(url, str):
        return False, "Please provide a URL."

    cleaned_url = url.strip()

    try:
        parsed = urlparse(cleaned_url)
    except ValueError:
        return False, "That does not look like a valid URL."

    if parsed.scheme not in ("http", "https"):
        return False, "URL must start with http:// or https://."

    if DARAZ_DOMAIN not in parsed.netloc.lower():
        return False, "URL must be a daraz.pk link."

    if "/products/" not in parsed.path.lower() and not PRODUCT_PATH_PATTERN.search(parsed.path):
        return False, "URL must be a Daraz product link, e.g. https://www.daraz.pk/products/example-i123456789.html"

    return True, cleaned_url

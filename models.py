from datetime import datetime

from pydantic import BaseModel


class ProductSpecification(BaseModel):
    key: str
    value: str


class ProductReview(BaseModel):
    author: str
    stars: int
    date: str
    text: str
    images: list[str] = []


class RatingBreakdown(BaseModel):
    five: int = 0
    four: int = 0
    three: int = 0
    two: int = 0
    one: int = 0


class ProductRating(BaseModel):
    average: float | None = None
    total_ratings: int = 0
    total_reviews: int = 0
    breakdown: RatingBreakdown | None = None


class SellerInfo(BaseModel):
    name: str | None = None
    rating: str | None = None


class ProductVariant(BaseModel):
    type: str
    options: list[str] = []


class ScrapedProduct(BaseModel):
    title: str
    brand: str | None = None
    category_breadcrumbs: list[str] = []
    current_price: str
    original_price: str | None = None
    discount_percentage: str | None = None
    currency: str
    images: list[str] = []
    description_html: str = ""
    specifications: list[ProductSpecification] = []
    rating: ProductRating | None = None
    reviews: list[ProductReview] = []
    seller: SellerInfo | None = None
    variants: list[ProductVariant] = []
    url: str
    scraped_at: datetime

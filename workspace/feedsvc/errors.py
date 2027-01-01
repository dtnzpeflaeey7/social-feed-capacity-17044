"""Typed errors shared by the service layer and the HTTP adapter."""
from __future__ import annotations


class FeedError(Exception):
    status = 500
    code = "feed_error"

    def __init__(self, message: str = ""):
        super().__init__(message or self.code)
        self.message = message or self.code

    def to_dict(self) -> dict:
        return {"error": self.code, "message": self.message}


class ValidationError(FeedError):
    status = 400
    code = "validation_error"


class NotFoundError(FeedError):
    status = 404
    code = "not_found"


class ForbiddenError(FeedError):
    status = 403
    code = "forbidden"


class ConflictError(FeedError):
    status = 409
    code = "conflict"


class RateLimitedError(FeedError):
    status = 429
    code = "rate_limited"

    def __init__(self, message: str = "rate limited", retry_after: float = 1.0):
        super().__init__(message)
        self.retry_after = max(0.0, float(retry_after))

    def to_dict(self) -> dict:
        body = super().to_dict()
        body["retry_after"] = round(self.retry_after, 3)
        return body

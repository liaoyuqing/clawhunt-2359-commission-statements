from __future__ import annotations


class DomainError(Exception):
    """Business rule violation mapped to an HTTP error by the app."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, Request


def require_key(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    key = request.app.state.settings.api_key
    if key and not hmac.compare_digest(x_api_key or "", key):
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")

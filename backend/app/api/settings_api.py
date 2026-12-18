"""Settings: secrets (write-only), model routing, preferences."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.logs import audit
from app.core.secrets import KNOWN_SECRETS, secrets
from app.db import get_db
from app.llm.router import PROVIDERS, provider_status
from app.models import Setting

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/secrets")
def secret_status():
    st = secrets().status()
    return [{"name": n, "label": KNOWN_SECRETS.get(n, n), "set": st.get(n, False)} for n in st]


class SecretBody(BaseModel):
    value: str = Field(min_length=1, max_length=20000)


@router.put("/secrets/{name}")
def set_secret(name: str, body: SecretBody):
    if name not in KNOWN_SECRETS:
        raise HTTPException(400, "unknown secret name")
    secrets().set(name, body.value.strip())
    audit("user", "secret.set", name)
    from app.llm import router as _r
    _r._cooldown.clear()  # a new key may fix what failed before
    return {"name": name, "set": True}


@router.delete("/secrets/{name}")
def delete_secret(name: str):
    existed = secrets().delete(name)
    audit("user", "secret.delete", name)
    return {"name": name, "deleted": existed}


@router.get("/models")
def models():
    return provider_status()


class Routing(BaseModel):
    reasoning: str | None = None
    extraction: str | None = None
    classification: str | None = None
    fallbacks: list[str] | None = None


@router.put("/models")
def set_models(body: Routing, db: Session = Depends(get_db)):
    vals = body.model_dump(exclude_none=True)
    for k, v in vals.items():
        for spec in (v if isinstance(v, list) else [v]):
            if spec.partition(":")[0] not in PROVIDERS or not spec.partition(":")[2]:
                raise HTTPException(400, f"invalid model spec '{spec}' (use provider:model)")
    row = db.get(Setting, "model_routing") or Setting(key="model_routing", value={})
    row.value = {**(row.value or {}), **vals}
    db.merge(row)
    audit("user", "settings.models", None, vals, db=db)
    db.commit()  # provider_status() reads routing in its own session
    from app.llm import router as _r
    _r._cooldown.clear()
    return provider_status()


@router.get("/prefs/{key}")
def get_pref(key: str, db: Session = Depends(get_db)) -> Any:
    row = db.get(Setting, f"pref:{key}")
    return {"key": key, "value": row.value if row else None}


class PrefBody(BaseModel):
    value: Any


@router.put("/prefs/{key}")
def set_pref(key: str, body: PrefBody, db: Session = Depends(get_db)):
    if len(key) > 60:
        raise HTTPException(400, "key too long")
    db.merge(Setting(key=f"pref:{key}", value=body.value))
    return {"key": key, "value": body.value}

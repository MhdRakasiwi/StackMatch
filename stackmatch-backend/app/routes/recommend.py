"""
app/routes/recommend.py
========================
Router rekomendasi & search StackMatch.

Endpoints (diprefiks /api/v1 oleh main.py):
  POST /recommend  – Rekomendasi umum (tanpa filter tag)
  POST /search     – Search dengan filter tag opsional

Auth bersifat opsional di kedua endpoint:
  - Jika header Authorization: Bearer hadir → simpan ke usage history
  - Jika tidak hadir → lanjut tanpa menyimpan riwayat
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.security import HTTPBearer
from pydantic import BaseModel, field_validator

from app.services.model_service import MODEL_STORE, hybrid_search
from app.utils.auth import decode_token

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/recommend", tags=["Recommend"])

# ---------------------------------------------------------------------------
# Shared HTTPBearer (auto_error=False → tidak raise jika header tidak ada)
# ---------------------------------------------------------------------------
_optional_bearer = HTTPBearer(auto_error=False)

# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------
_CONFIG_PATH = Path(__file__).resolve().parents[2] / "model_config.json"
_DEFAULT_VALID_TAGS = ["python", "javascript", "java", "kotlin", "android"]

_TOP_N_DEFAULT = 5
_TOP_N_MIN     = 1
_TOP_N_MAX     = 20


def _get_config() -> dict[str, Any]:
    """Ambil config: prioritaskan MODEL_STORE, fallback ke file, lalu default."""
    if MODEL_STORE.get("config"):
        return MODEL_STORE["config"]
    if _CONFIG_PATH.exists():
        try:
            return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _get_valid_tags() -> list[str]:
    """Ambil daftar tag valid dari config (lowercase)."""
    cfg = _get_config()
    tags = cfg.get("valid_tags", _DEFAULT_VALID_TAGS)
    return [t.lower() for t in tags]


def _normalize_top_n(value: int | None) -> int:
    """Normalisasi top_n: jika di luar [1, 20] → set ke default 5 (bukan error)."""
    if value is None:
        return _TOP_N_DEFAULT
    if value < _TOP_N_MIN or value > _TOP_N_MAX:
        return _TOP_N_DEFAULT
    return value


# ---------------------------------------------------------------------------
# Usage History
# In-memory store: { user_id: [ {id, query, tag, timestamp, result_count}, ... ] }
# Persist store  : data/usage_history.json  (list of all entries across users)
# ---------------------------------------------------------------------------
_history_store: dict[str, list[dict[str, Any]]] = {}
_history_lock: Lock = Lock()
_USAGE_FILE = Path(__file__).resolve().parents[2] / "data" / "usage_history.json"


def _load_usage_file() -> list[dict[str, Any]]:
    """Baca semua entri dari usage_history.json."""
    if not _USAGE_FILE.exists():
        return []
    try:
        data = json.loads(_USAGE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _append_usage_file(entry: dict[str, Any]) -> None:
    """Tambahkan satu entri ke usage_history.json (append, bukan overwrite)."""
    try:
        _USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        all_entries = _load_usage_file()
        all_entries.append(entry)
        _USAGE_FILE.write_text(
            json.dumps(all_entries, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("Gagal menyimpan usage history ke file: %s", exc)


def _save_to_history(
    user_id: str,
    query: str,
    tag: str | None,
    result_count: int = 0,
) -> None:
    """
    Tambahkan satu entri ke usage history user.
    - In-memory: FIFO trim ke max_items terbaru.
    - Persist   : append ke data/usage_history.json.
    """
    cfg = _get_config()
    max_items: int = int(cfg.get("usage_history_max", 100))

    entry: dict[str, Any] = {
        "id":           str(uuid.uuid4()),
        "user_id":      user_id,
        "query":        query,
        "tag":          tag,
        "timestamp":    datetime.now(tz=timezone.utc).isoformat(),
        "result_count": result_count,
    }
    with _history_lock:
        history = _history_store.setdefault(user_id, [])
        history.append(entry)
        if len(history) > max_items:
            _history_store[user_id] = history[-max_items:]
        _append_usage_file(entry)


def get_user_history(user_id: str) -> list[dict[str, Any]]:
    """Ambil semua history user dari in-memory store (urutan terbaru duluan)."""
    with _history_lock:
        return list(reversed(_history_store.get(user_id, [])))


# ---------------------------------------------------------------------------
# Optional auth helper
# ---------------------------------------------------------------------------
def _try_get_user_id(request: Request) -> str | None:
    """
    Ekstrak user_id dari Bearer token jika ada.
    Return None jika header tidak ada atau token tidak valid (tidak raise error).
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.lower().startswith("bearer "):
        return None
    token = auth_header[7:].strip()
    if not token:
        return None
    try:
        payload = decode_token(token)
        if payload.get("type") != "access":
            return None
        return payload.get("sub")
    except HTTPException:
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------
class RecommendRequest(BaseModel):
    query: str
    top_n: int | None = None
    lang:  str        = "auto"

    @field_validator("query")
    @classmethod
    def validate_query(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Query tidak boleh kosong.")
        if len(v) > 500:
            raise ValueError("Query maksimal 500 karakter.")
        return v


class SearchRequest(BaseModel):
    query:     str
    tag:       str | None  = None
    top_n:     int | None  = None
    lang:      str         = "auto"
    min_score: float       = 0.0

    @field_validator("query")
    @classmethod
    def validate_query(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Query tidak boleh kosong.")
        if len(v) > 500:
            raise ValueError("Query maksimal 500 karakter.")
        return v

    @field_validator("min_score")
    @classmethod
    def validate_min_score(cls, v: float) -> float:
        if not (0.0 <= v <= 1.0):
            raise ValueError("min_score harus antara 0.0 dan 1.0.")
        return v


# ---------------------------------------------------------------------------
# POST /recommend
# ---------------------------------------------------------------------------
@router.post(
    "",                          # prefix /recommend sudah dari router
    summary="Rekomendasi pertanyaan serupa (tanpa filter tag)",
    status_code=status.HTTP_200_OK,
)
async def recommend(body: RecommendRequest, request: Request):
    """
    Cari pertanyaan Stack Overflow yang relevan dengan query.

    - Auth **opsional**: jika Bearer token valid disertakan, query akan disimpan ke
      usage history.
    - `top_n` di luar [1, 20] akan otomatis diset ke **5** (bukan error).
    - `lang` saat ini informatif saja; deteksi bahasa otomatis dilakukan oleh pipeline.
    """
    top_n = _normalize_top_n(body.top_n)

    # Jalankan pipeline
    try:
        results, query_translated = _run_search(
            query=body.query,
            tag=None,
            top_n=top_n,
            min_score=0.0,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Pipeline error: {exc}",
        )
    except Exception as exc:
        logger.exception("Unexpected error di /recommend")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Internal error: {exc}",
        )

    # Simpan ke history jika user login
    user_id = _try_get_user_id(request)
    if user_id:
        _save_to_history(user_id, body.query, tag=None, result_count=len(results))

    return {
        "results":          results,
        "query_translated": query_translated,
        "total":            len(results),
    }


# ---------------------------------------------------------------------------
# POST /search  (router prefix-nya /recommend, tapi path /search terpisah)
# ---------------------------------------------------------------------------
_search_router = APIRouter(prefix="/search", tags=["Search"])


@_search_router.post(
    "",
    summary="Search dengan filter tag opsional",
    status_code=status.HTTP_200_OK,
)
async def search(body: SearchRequest, request: Request):
    """
    Cari pertanyaan Stack Overflow dengan filter tag opsional.

    - **tag** harus berupa salah satu dari `valid_tags` di `model_config.json`.
      Jika tidak valid, return 400 beserta daftar tag yang diizinkan.
    - `top_n` di luar [1, 20] akan otomatis diset ke **5**.
    - `min_score` harus antara 0.0–1.0.
    - Auth **opsional**: query + tag disimpan ke history jika token valid.
    """
    # Validasi tag
    applied_tag: str | None = None
    if body.tag is not None:
        tag_lower   = body.tag.strip().lower()
        valid_tags  = _get_valid_tags()
        if tag_lower not in valid_tags:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "message": f"Tag '{body.tag}' tidak valid.",
                    "valid_tags": valid_tags,
                },
            )
        applied_tag = tag_lower

    top_n = _normalize_top_n(body.top_n)

    # Jalankan pipeline
    try:
        results, query_translated = _run_search(
            query=body.query,
            tag=applied_tag,
            top_n=top_n,
            min_score=body.min_score,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Pipeline error: {exc}",
        )
    except Exception as exc:
        logger.exception("Unexpected error di /search")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Internal error: {exc}",
        )

    # Simpan ke history jika user login
    user_id = _try_get_user_id(request)
    if user_id:
        _save_to_history(user_id, body.query, tag=applied_tag, result_count=len(results))

    return {
        "results":          results,
        "query_translated": query_translated,
        "tag_applied":      applied_tag,
        "total":            len(results),
    }


# ---------------------------------------------------------------------------
# Daftarkan sub-router /search ke dalam router utama /recommend
# (main.py hanya mendeteksi satu 'router' per modul; kita gabungkan di sini)
# ---------------------------------------------------------------------------
router.include_router(_search_router)


# ---------------------------------------------------------------------------
# Helper: jalankan hybrid_search dan kembalikan (results, query_translated)
# ---------------------------------------------------------------------------
def _run_search(
    query: str,
    tag: str | None,
    top_n: int,
    min_score: float,
) -> tuple[list[dict[str, Any]], str]:
    """
    Wrapper tipis untuk hybrid_search.
    Kembalikan (results, query_translated) — query_translated diambil dari
    hasil pertama jika ada (pipeline sudah menerjemahkan secara internal).
    """
    results = hybrid_search(query=query, tag=tag, top_n=top_n, min_score=min_score)

    # Ambil terjemahan query dari internal model_service jika tersedia
    # (model_service tidak mengekspos translated query secara langsung;
    #  kita panggil helper translate-nya sebagai preview untuk response)
    query_translated = _peek_translation(query)

    return results, query_translated


def _peek_translation(query: str) -> str:
    """
    Kembalikan terjemahan query (EN) untuk field query_translated di response.
    Tidak mengganggu pipeline — jika gagal, kembalikan query asli.
    """
    try:
        from app.services.model_service import _is_english, _translate_to_english  # noqa: PLC0415

        if _is_english(query):
            return query
        return _translate_to_english(query)
    except Exception:
        return query

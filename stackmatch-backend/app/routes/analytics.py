"""
app/routes/analytics.py
========================
Router analytics StackMatch — semua endpoint memerlukan autentikasi.

Endpoints (diprefiks /api/v1 oleh main.py):
  POST /analytics/feedback              – Kirim feedback rating untuk satu pertanyaan
  GET  /analytics/feedback              – Cek apakah user sudah memberi rating (by question_id)
  GET  /analytics/usage                 – Riwayat query pengguna dengan paginasi

Storage:
  data/feedback.json       – list of feedback dict
  data/usage_history.json  – list of usage history dict (ditulis oleh recommend.py)
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, field_validator

from app.services.model_service import MODEL_STORE
from app.utils.auth import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/analytics", tags=["Analytics"])

# ---------------------------------------------------------------------------
# File paths
# ---------------------------------------------------------------------------
_DATA_DIR        = Path(__file__).resolve().parents[2] / "data"
_FEEDBACK_FILE   = _DATA_DIR / "feedback.json"
_USAGE_FILE      = _DATA_DIR / "usage_history.json"

# ---------------------------------------------------------------------------
# Thread locks
# ---------------------------------------------------------------------------
_feedback_lock: Lock = Lock()
_usage_lock:    Lock = Lock()

# ---------------------------------------------------------------------------
# Generic JSON file helpers
# ---------------------------------------------------------------------------

def _read_json_list(path: Path) -> list[dict[str, Any]]:
    """Baca file JSON yang berisi list. Return [] jika tidak ada atau rusak."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning("Gagal membaca %s: %s", path, exc)
        return []


def _write_json_list(path: Path, data: list[dict[str, Any]]) -> None:
    """Tulis list ke file JSON (pretty-printed, buat direktori jika perlu)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.error("Gagal menulis %s: %s", path, exc)
        raise


# ---------------------------------------------------------------------------
# Dataset helper – cek keberadaan question_id
# ---------------------------------------------------------------------------

def _question_exists(question_id: int | str) -> bool:
    """
    Cek apakah question_id ada di dataset yang sudah dimuat.
    Mencocokkan kolom: id, question_id, Id (case-sensitive first match).
    """
    ds = MODEL_STORE.get("dataset")
    if ds is None:
        # Dataset belum dimuat → lewati validasi, biarkan lolos
        logger.warning("Dataset belum dimuat, validasi question_id dilewati.")
        return True

    q_id_str = str(question_id)
    for col in ("id", "question_id", "Id"):
        if col in ds.columns:
            if q_id_str in ds[col].astype(str).values:
                return True
    return False


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------

class FeedbackRequest(BaseModel):
    question_id: int
    query:       str
    rating:      int
    comment:     str | None = None

    @field_validator("rating")
    @classmethod
    def validate_rating(cls, v: int) -> int:
        if not (1 <= v <= 5):
            raise ValueError("Rating harus antara 1 sampai 5.")
        return v

    @field_validator("comment")
    @classmethod
    def validate_comment(cls, v: str | None) -> str | None:
        if v is not None:
            v = v.strip()
            if len(v) > 200:
                raise ValueError("Comment maksimal 200 karakter.")
            return v if v else None
        return None

    @field_validator("query")
    @classmethod
    def validate_query(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("query tidak boleh kosong.")
        return v


# ---------------------------------------------------------------------------
# POST /analytics/feedback
# ---------------------------------------------------------------------------

@router.post(
    "/feedback",
    status_code=status.HTTP_201_CREATED,
    summary="Kirim feedback rating untuk sebuah pertanyaan",
)
async def submit_feedback(
    body:         FeedbackRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Simpan penilaian (rating 1–5) dari user terhadap satu pertanyaan hasil rekomendasi.

    - `question_id` harus ada di dataset → 400 jika tidak ditemukan.
    - `rating` harus antara **1–5** → 422 jika di luar range (divalidasi Pydantic).
    - `comment` opsional, maks **200** karakter.
    - Duplikasi (user + question_id yang sama) **diizinkan** — setiap feedback disimpan
      sebagai entri baru sehingga history rating lengkap tersimpan.
    """
    # Validasi keberadaan question_id di dataset
    if not _question_exists(body.question_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"question_id {body.question_id!r} tidak ditemukan di dataset.",
        )

    feedback_id = f"fb_{uuid.uuid4().hex[:12]}"

    new_entry: dict[str, Any] = {
        "feedback_id": feedback_id,
        "user_id":     current_user["id"],
        "question_id": body.question_id,
        "query":       body.query,
        "rating":      body.rating,
        "comment":     body.comment,
        "timestamp":   datetime.now(tz=timezone.utc).isoformat(),
    }

    with _feedback_lock:
        entries = _read_json_list(_FEEDBACK_FILE)
        entries.append(new_entry)
        _write_json_list(_FEEDBACK_FILE, entries)

    return {
        "message":     "Feedback diterima",
        "feedback_id": feedback_id,
    }


# ---------------------------------------------------------------------------
# GET /analytics/feedback?question_id=<int>
# ---------------------------------------------------------------------------

@router.get(
    "/feedback",
    summary="Cek apakah user sudah memberi rating untuk sebuah pertanyaan",
)
async def get_feedback(
    question_id:  int | None = Query(
        default=None,
        description="ID pertanyaan yang ingin dicek (wajib, harus integer).",
    ),
    current_user: dict = Depends(get_current_user),
):
    """
    Kembalikan feedback **terbaru** user ini untuk `question_id` yang diminta.

    - `question_id` **wajib** dan harus berupa integer → 400 jika tidak disertakan.
    - Jika belum pernah memberi rating: `has_rated: false`.
    - Jika sudah: `has_rated: true` beserta `rating`, `comment`, `feedback_id`.
    """
    if question_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Parameter 'question_id' wajib disertakan dan harus berupa integer.",
        )

    user_id = current_user["id"]

    with _feedback_lock:
        all_entries = _read_json_list(_FEEDBACK_FILE)

    # Cari feedback terbaru milik user ini untuk question_id tersebut
    matches = [
        e for e in all_entries
        if str(e.get("user_id"))      == str(user_id)
        and str(e.get("question_id")) == str(question_id)
    ]

    if not matches:
        return {
            "question_id": question_id,
            "has_rated":   False,
            "rating":      None,
            "comment":     None,
            "feedback_id": None,
        }

    # Ambil entry terbaru berdasarkan timestamp
    latest = max(matches, key=lambda e: e.get("timestamp", ""))

    return {
        "question_id": question_id,
        "has_rated":   True,
        "rating":      latest.get("rating"),
        "comment":     latest.get("comment"),
        "feedback_id": latest.get("feedback_id"),
    }


# ---------------------------------------------------------------------------
# GET /analytics/usage?limit=20&offset=0
# ---------------------------------------------------------------------------

@router.get(
    "/usage",
    summary="Riwayat query pengguna dengan paginasi",
)
async def get_usage(
    limit:        int  = Query(default=20, ge=1,  le=100, description="Maks item (1–100), default 20"),
    offset:       int  = Query(default=0,  ge=0,          description="Offset awal, default 0"),
    current_user: dict = Depends(get_current_user),
):
    """
    Kembalikan riwayat query yang sudah dilakukan oleh user yang sedang login.

    - Dibaca dari `data/usage_history.json` dan difilter berdasarkan `user_id`.
    - Diurutkan dari **terbaru** ke terlama.
    - `tag` bernilai **null** jika query berasal dari endpoint `/recommend`.
    - `result_count` adalah jumlah hasil yang dikembalikan saat query dilakukan.
    - Paginasi: `limit` maks **100**, `offset` mulai dari **0**.
    """
    user_id = current_user["id"]

    with _usage_lock:
        all_entries = _read_json_list(_USAGE_FILE)

    # Filter berdasarkan user_id
    user_entries = [
        e for e in all_entries
        if str(e.get("user_id")) == str(user_id)
    ]

    # Urutkan terbaru duluan (descending timestamp)
    user_entries.sort(key=lambda e: e.get("timestamp", ""), reverse=True)

    total  = len(user_entries)
    paged  = user_entries[offset: offset + limit]

    history = [
        {
            "id":           e.get("id"),
            "query":        e.get("query"),
            "tag":          e.get("tag"),          # None jika dari /recommend
            "timestamp":    e.get("timestamp"),
            "result_count": e.get("result_count", 0),
        }
        for e in paged
    ]

    return {
        "history": history,
        "total":   total,
        "limit":   limit,
        "offset":  offset,
    }

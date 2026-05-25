"""
app/services/model_service.py
==============================
Pipeline ML StackMatch — TF-IDF + SBERT + FAISS hybrid search.

Ekspor publik:
  load_all_models(model_path: str | Path) -> dict
      Load semua artefak ke MODEL_STORE dan kembalikan referensinya.

  hybrid_search(
      query:     str,
      tag:       str | None = None,
      top_n:     int        = 5,
      min_score: float      = 0.0,
  ) -> list[dict]
      Jalankan hybrid search dan kembalikan list hasil ranking.

MODEL_STORE keys:
  vectorizer        – sklearn TfidfVectorizer
  tfidf_matrix      – scipy sparse matrix  (n_docs × vocab)
  faiss_index       – faiss.Index  (semua tag)
  faiss_kotlin      – faiss.Index  (khusus tag kotlin)
  faiss_kotlin_indices – np.ndarray  (peta baris ke dataset global)
  dataset           – pandas DataFrame
  sbert             – SentenceTransformer
  config            – dict  (dari model_config.json)
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Optional ML imports — graceful fallback jika belum terinstall
# ---------------------------------------------------------------------------
try:
    import faiss  # type: ignore
    _FAISS_OK = True
except ImportError:
    faiss = None  # type: ignore
    _FAISS_OK = False
    logging.getLogger(__name__).warning(
        "'faiss' tidak terinstall — FAISS search dinonaktifkan. "
        "Install: pip install faiss-cpu"
    )

try:
    import joblib  # type: ignore
    _JOBLIB_OK = True
except ImportError:
    joblib = None  # type: ignore
    _JOBLIB_OK = False

try:
    import numpy as np  # type: ignore
    _NUMPY_OK = True
except ImportError:
    np = None  # type: ignore
    _NUMPY_OK = False

try:
    import pandas as pd  # type: ignore
    _PANDAS_OK = True
except ImportError:
    pd = None  # type: ignore
    _PANDAS_OK = False

try:
    from sklearn.metrics.pairwise import cosine_similarity  # type: ignore
    _SKLEARN_OK = True
except ImportError:
    cosine_similarity = None  # type: ignore
    _SKLEARN_OK = False

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Global artefak store
# ---------------------------------------------------------------------------
MODEL_STORE: dict[str, Any] = {}

# Lokasi model_config.json  (di root project, dua level atas file ini)
_CONFIG_PATH = Path(__file__).resolve().parents[2] / "model_config.json"

# ---------------------------------------------------------------------------
# Config defaults (dipakai jika model_config.json tidak ada)
# ---------------------------------------------------------------------------
_DEFAULT_CONFIG: dict[str, Any] = {
    "alpha": 0.4,
    "beta": 0.5,
    "gamma": 0.1,
    "top_n_default": 5,
    "min_score_default": 0.0,
    "sbert_model": "all-MiniLM-L6-v2",
    "faiss_candidates_multiplier": 3,
    "translation": {"source_lang": "auto", "target_lang": "en"},
}


def _load_config() -> dict[str, Any]:
    """Baca model_config.json, fallback ke default jika tidak ada."""
    if _CONFIG_PATH.exists():
        try:
            with _CONFIG_PATH.open("r", encoding="utf-8") as f:
                cfg = json.load(f)
                logger.info("model_config.json dimuat dari %s", _CONFIG_PATH)
                return cfg
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Gagal membaca model_config.json: %s – pakai default", exc)
    return _DEFAULT_CONFIG.copy()


# ---------------------------------------------------------------------------
# Loader utama
# ---------------------------------------------------------------------------
def load_all_models(model_path: str | Path) -> dict[str, Any]:
    """
    Load semua artefak ML ke MODEL_STORE.

    Args:
        model_path: Path direktori yang berisi file model (pkl / faiss / parquet).

    Returns:
        Referensi ke MODEL_STORE (dict).

    File yang dimuat:
        tfidf_vectorizer.pkl       – sklearn TfidfVectorizer
        tfidf_matrix.pkl           – scipy sparse TF-IDF matrix
        faiss_index.faiss          – FAISS index utama
        faiss_kotlin.faiss         – FAISS index khusus kotlin
        faiss_kotlin_indices.pkl   – array pemetaan row kotlin → dataset global
        dataframe.parquet          – pandas DataFrame dataset
        all-MiniLM-L6-v2           – SentenceTransformer (download otomatis)
    """
    base = Path(model_path)
    cfg  = _load_config()

    MODEL_STORE["config"] = cfg

    # ── TF-IDF Vectorizer ────────────────────────────────────────────────────
    _load_artifact(
        key="vectorizer",
        path=base / "tfidf_vectorizer.pkl",
        loader=joblib.load,
        label="TF-IDF Vectorizer",
    )

    # ── TF-IDF Matrix ────────────────────────────────────────────────────────
    _load_artifact(
        key="tfidf_matrix",
        path=base / "tfidf_matrix.pkl",
        loader=joblib.load,
        label="TF-IDF Matrix",
    )

    # ── FAISS Index utama ────────────────────────────────────────────────────
    _load_artifact(
        key="faiss_index",
        path=base / "faiss_index.faiss",
        loader=faiss.read_index,
        label="FAISS Index (main)",
    )

    # ── FAISS Index kotlin ───────────────────────────────────────────────────
    _load_artifact(
        key="faiss_kotlin",
        path=base / "faiss_kotlin.faiss",
        loader=faiss.read_index,
        label="FAISS Index (kotlin)",
    )

    # ── Kotlin global-index mapping ──────────────────────────────────────────
    _load_artifact(
        key="faiss_kotlin_indices",
        path=base / "faiss_kotlin_indices.pkl",
        loader=joblib.load,
        label="FAISS Kotlin Indices",
    )

    # ── Dataset (DataFrame) ──────────────────────────────────────────────────
    _load_artifact(
        key="dataset",
        path=base / "dataframe.parquet",
        loader=pd.read_parquet,
        label="Dataset (parquet)",
    )

    # ── SBERT ────────────────────────────────────────────────────────────────
    sbert_model_name: str = cfg.get("sbert_model", "all-MiniLM-L6-v2")
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore
        logger.info("Memuat SBERT model '%s'…", sbert_model_name)
        MODEL_STORE["sbert"] = SentenceTransformer(sbert_model_name)
        logger.info("  ✔  SBERT '%s' dimuat", sbert_model_name)
    except Exception as exc:
        logger.warning("  ⚠  Gagal memuat SBERT '%s': %s", sbert_model_name, exc)
        MODEL_STORE["sbert"] = None

    return MODEL_STORE


def _load_artifact(
    key: str,
    path: Path,
    loader,
    label: str,
) -> None:
    """Helper: load satu artefak ke MODEL_STORE, log hasilnya."""
    if path.exists():
        try:
            MODEL_STORE[key] = loader(str(path))
            logger.info("  ✔  %s dimuat dari %s", label, path)
        except Exception as exc:
            logger.warning("  ⚠  Gagal memuat %s dari %s: %s", label, path, exc)
            MODEL_STORE[key] = None
    else:
        logger.warning("  ⚠  %s tidak ditemukan di %s – dilewati", label, path)
        MODEL_STORE[key] = None


# ---------------------------------------------------------------------------
# Translation helper
# ---------------------------------------------------------------------------
def _translate_to_english(text: str) -> str:
    """
    Terjemahkan teks ke bahasa Inggris menggunakan deep-translator.
    Fallback ke kamus lokal jika terjemahan online gagal atau tidak mengubah teks.
    """
    translated: str | None = None
    try:
        from deep_translator import GoogleTranslator  # type: ignore
        translated = GoogleTranslator(source="auto", target="en").translate(text)
        if (
            translated
            and translated.strip()
            and translated.strip().lower() != text.strip().lower()
        ):
            return translated.strip()
    except Exception as exc:
        logger.debug("Translasi online gagal: %s", exc)

    local_translation = _local_translate(text)
    if (
        local_translation
        and local_translation.strip()
        and local_translation.strip().lower() != text.strip().lower()
    ):
        logger.debug(
            "Translasi lokal diterapkan: '%s' → '%s'",
            text,
            local_translation,
        )
        return local_translation.strip()

    return text


def _local_translate(text: str) -> str:
    """Terjemahkan teks dengan kamus lokal bila terjemahan online tidak tersedia."""
    if not text or not isinstance(text, str):
        return text

    tokens: list[str] = []
    for raw_token in text.split():
        prefix = ""
        suffix = ""
        token = raw_token

        while token and token[0] in '"\'([{<':
            prefix += token[0]
            token = token[1:]
        while token and token[-1] in "\"'.,;:!?)[]}" :
            suffix = token[-1] + suffix
            token = token[:-1]

        mapped = _LOCAL_TRANSLATION_MAP.get(token.lower(), token)
        tokens.append(f"{prefix}{mapped}{suffix}")

    return " ".join(tokens)


# Kata-kata umum bahasa Indonesia yang sering tercampur dengan Inggris
_ID_MARKERS = frozenset([
    "apa", "bagaimana", "cara", "konek", "koneksi", "mengapa", "kenapa",
    "buat", "bisa", "tidak", "dengan", "dari", "untuk", "pada", "dalam",
    "sebuah", "yang", "ini", "itu", "dan", "atau", "jika", "maka",
    "saya", "kita", "dia", "mereka", "kamu", "kami", "ada", "sudah",
    "belum", "perlu", "harus", "ingin", "mau", "bisa", "boleh",
    "pakai", "gunakan", "simpan", "ambil", "buka", "tutup", "ubah",
    "hapus", "tambah", "cari", "tampil", "kirim", "terima", "masuk",
])

_LOCAL_TRANSLATION_MAP = {
    "koneksi": "connection",
    "konek": "connect",
    "cara": "how to",
    "apa": "what",
    "bagaimana": "how",
    "mengapa": "why",
    "kenapa": "why",
    "database": "database",
    "server": "server",
    "client": "client",
    "klien": "client",
    "sistem": "system",
    "file": "file",
    "folder": "folder",
    "direktori": "directory",
    "instal": "install",
    "install": "install",
    "kode": "code",
    "fungsi": "function",
    "kelas": "class",
    "method": "method",
    "metode": "method",
    "query": "query",
    "hasil": "result",
    "cari": "search",
    "token": "token",
    "login": "login",
    "logout": "logout",
    "sandi": "password",
    "kunci": "key",
    "terhubung": "connected",
    "memperbarui": "update",
}


def _is_english(text: str) -> bool:
    """
    Deteksi apakah teks berbahasa Inggris.
    Menggunakan langdetect + word-level check kata penanda bahasa Indonesia.
    Sengaja dibuat lebih konservatif: lebih baik translate yang tidak perlu
    daripada tidak translate query bahasa Indonesia → TF-IDF score = 0.
    """
    if not text or len(text.strip()) < 3:
        return True

    # Cek apakah ada kata penanda bahasa Indonesia di query
    tokens = set(text.lower().split())
    if tokens & _ID_MARKERS:
        logger.debug("[lang] Terdeteksi kata Indonesia di query '%s' → akan ditranslasi", text)
        return False

    try:
        from langdetect import detect, DetectorFactory  # type: ignore
        DetectorFactory.seed = 0  # hasil deterministik
        lang = detect(text)
        return lang == "en"
    except Exception:
        pass

    # Fallback: heuristik ASCII (kurang akurat untuk bahasa Latin)
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    return (ascii_chars / len(text)) >= 0.85


# ---------------------------------------------------------------------------
# Hybrid Search
# ---------------------------------------------------------------------------
def hybrid_search(
    query: str,
    tag: str | None = None,
    top_n: int = 5,
    min_score: float = 0.0,
) -> list[dict[str, Any]]:
    """
    Jalankan hybrid search TF-IDF + SBERT + FAISS.

    Args:
        query:     Teks pertanyaan dari user.
        tag:       Filter tag (misal 'kotlin'). None = semua tag.
        top_n:     Jumlah hasil yang dikembalikan.
        min_score: Ambang batas skor fusion minimum (0.0–1.0).

    Returns:
        List of dict dengan key:
          id, question, score_fusion, score_tfidf, score_sbert, tag, answer_preview

    Raises:
        RuntimeError: Jika model belum dimuat (MODEL_STORE kosong).
    """
    if not MODEL_STORE:
        raise RuntimeError(
            "MODEL_STORE kosong. Panggil load_all_models() terlebih dahulu."
        )

    cfg: dict     = MODEL_STORE.get("config") or _DEFAULT_CONFIG
    alpha: float  = float(cfg.get("alpha", 0.4))   # bobot TF-IDF
    beta: float   = float(cfg.get("beta",  0.5))   # bobot SBERT
    gamma: float  = float(cfg.get("gamma", 0.1))   # bobot answer_score
    k_mult: int   = int(cfg.get("faiss_candidates_multiplier", 3))

    # ── 1. Translate query ke Inggris jika bukan bahasa Inggris ─────────────
    translated_query = query
    if not _is_english(query):
        translated_query = _translate_to_english(query)
        logger.info("[translate] '%s' → '%s'", query, translated_query)

    dataset: pd.DataFrame | None = MODEL_STORE.get("dataset")
    if dataset is None or len(dataset) == 0:
        logger.warning("Dataset kosong atau belum dimuat – return []")
        return []

    # ── 2. Pilih FAISS index berdasarkan tag ─────────────────────────────────
    use_kotlin_index = (
        tag is not None
        and tag.lower() == "kotlin"
        and MODEL_STORE.get("faiss_kotlin") is not None
        and MODEL_STORE.get("faiss_kotlin_indices") is not None
    )

    if use_kotlin_index:
        active_index     = MODEL_STORE["faiss_kotlin"]
        kotlin_global_ix = np.asarray(MODEL_STORE["faiss_kotlin_indices"]).flatten()
        active_dataset   = dataset.iloc[kotlin_global_ix].reset_index(drop=True)
        # Untuk kotlin, gunakan FAISS index khusus
        tag_filtered_indices = None
    else:
        active_index   = MODEL_STORE.get("faiss_index")
        # Pre-filter dataset by tag sebelum SBERT scoring
        # agar SBERT+FAISS bekerja di ruang dokumen yang relevan
        if tag is not None:
            tag_col = _detect_tag_column(dataset)
            if tag_col:
                mask = dataset[tag_col].astype(str).str.strip().str.lower() == tag.strip().lower()
                tag_filtered_indices = np.where(mask.to_numpy())[0]
                active_dataset = dataset.iloc[tag_filtered_indices].reset_index(drop=True)
            else:
                tag_filtered_indices = None
                active_dataset = dataset
        else:
            tag_filtered_indices = None
            active_dataset = dataset

    n_docs = len(active_dataset)
    if tag_filtered_indices is not None and not use_kotlin_index:
        candidates = min(top_n * k_mult * 10, len(dataset))
    else:
        candidates = min(top_n * k_mult, n_docs)  # jumlah kandidat FAISS

    global_to_local = None
    if tag_filtered_indices is not None and not use_kotlin_index:
        global_to_local = {
            int(global_idx): local_idx
            for local_idx, global_idx in enumerate(tag_filtered_indices)
        }

    # ── 3. TF-IDF scoring ────────────────────────────────────────────────────
    tfidf_scores = np.zeros(n_docs, dtype=np.float32)

    vectorizer  = MODEL_STORE.get("vectorizer")
    tfidf_matrix = MODEL_STORE.get("tfidf_matrix")

    if vectorizer is not None and tfidf_matrix is not None:
        try:
            query_vec = vectorizer.transform([translated_query])
            # Slice tfidf_matrix agar sesuai dengan active_dataset
            if use_kotlin_index:
                sub_matrix = tfidf_matrix[kotlin_global_ix]
            elif tag_filtered_indices is not None:
                sub_matrix = tfidf_matrix[tag_filtered_indices]
            else:
                sub_matrix = tfidf_matrix
            raw_scores = cosine_similarity(query_vec, sub_matrix).flatten()
            max_v = raw_scores.max()

            # ── Fallback: jika semua skor TF-IDF = 0 dan belum ditranslasi,
            #    coba translasi ulang (handle query mixed-lang / deteksi gagal)
            if max_v == 0 and translated_query == query:
                fallback_q = _translate_to_english(query)
                if fallback_q.strip().lower() != query.strip().lower():
                    logger.info(
                        "[tfidf-fallback] TF-IDF = 0, retry dengan translasi: '%s' → '%s'",
                        query, fallback_q,
                    )
                    query_vec  = vectorizer.transform([fallback_q])
                    raw_scores = cosine_similarity(query_vec, sub_matrix).flatten()
                    max_v      = raw_scores.max()

            # Normalisasi ke [0, 1]
            tfidf_scores = raw_scores / max_v if max_v > 0 else raw_scores
            logger.debug(
                "[tfidf] query='%s' → max_score=%.4f", translated_query, float(max_v)
            )
        except Exception as exc:
            logger.warning("TF-IDF scoring gagal: %s", exc)

    # ── 4. SBERT + FAISS scoring ─────────────────────────────────────────────
    sbert_scores = np.zeros(n_docs, dtype=np.float32)
    faiss_indices_returned: list[int] = []

    sbert = MODEL_STORE.get("sbert")
    if sbert is not None and active_index is not None:
        try:
            query_emb = sbert.encode(
                [translated_query],
                normalize_embeddings=True,
                show_progress_bar=False,
            ).astype(np.float32)

            distances, indices = active_index.search(query_emb, candidates)
            distances = distances.flatten()
            indices = indices.flatten()

            # Inner product / cosine distance → similarity (klamp ke [0,1])
            sim_scores = np.clip(distances, 0.0, 1.0)

            # Normalisasi FAISS scores
            max_s = sim_scores.max()
            if max_s > 0:
                sim_scores = sim_scores / max_s

            for global_idx, score in zip(indices, sim_scores):
                if global_to_local is not None:
                    local_idx = global_to_local.get(int(global_idx))
                    if local_idx is None:
                        continue
                else:
                    local_idx = int(global_idx)

                if 0 <= local_idx < n_docs:
                    sbert_scores[local_idx] = float(score)
                    faiss_indices_returned.append(int(local_idx))
        except Exception as exc:
            logger.warning("SBERT+FAISS scoring gagal: %s", exc)

    # ── 5. Answer score (dari dataset) ───────────────────────────────────────
    answer_scores = np.zeros(n_docs, dtype=np.float32)
    ans_score_col = None
    for _col in ("answer_score", "AnswerScore", "score", "Score"):
        if _col in active_dataset.columns:
            ans_score_col = _col
            break
    if ans_score_col:
        raw_ans = active_dataset[ans_score_col].fillna(0).to_numpy(dtype=np.float32)
        max_ans = raw_ans.max()
        answer_scores = raw_ans / max_ans if max_ans > 0 else raw_ans

    # ── 6. Fusion score ───────────────────────────────────────────────────────
    fusion_scores = (
        alpha * tfidf_scores
        + beta  * sbert_scores
        + gamma * answer_scores
    )

    # ── 7. Ranking & filter min_score ────────────────────────────────────────
    ranked_indices = np.argsort(fusion_scores)[::-1]

    results: list[dict[str, Any]] = []
    for idx in ranked_indices:
        if len(results) >= top_n:
            break
        score_f = float(fusion_scores[idx])
        if score_f < min_score:
            break  # sudah terurut descending; tidak perlu lanjut
        row = active_dataset.iloc[int(idx)]
        results.append(_build_result(row, score_f, tfidf_scores[idx], sbert_scores[idx]))

    # Urutkan secara eksplisit dari yang tertinggi ke terendah
    results.sort(key=lambda x: x["score"], reverse=True)
    return results


# ---------------------------------------------------------------------------
# Helper: bangun satu item hasil
# ---------------------------------------------------------------------------
def _build_result(
    row: pd.Series,
    score_fusion: float,
    score_tfidf: float,
    score_sbert: float,
) -> dict[str, Any]:
    """Konversi satu baris DataFrame ke dict hasil yang dikembalikan ke klien."""
    # Cari nilai dari beberapa kemungkinan nama kolom (case-insensitive fallback)
    def _get(*keys: str, default: Any = None) -> Any:
        for k in keys:
            val = row.get(k, None)
            if val is not None and not (isinstance(val, float) and np.isnan(val)):
                return val
        return default

    # Nama kolom aktual dataset: Title, Tags, AnswerBody, AnswerScore
    question = _get("Title", "title", "question", "question_title", default="")
    tag_val  = _get("Tags", "tag", "tags", "Tag", default="")
    q_id     = _get("id", "Id", "question_id", default="")

    # Answer preview: ambil 300 karakter pertama dari kolom teks jawaban
    body = _get("AnswerBody", "answer_body", "Body", "body", default="")
    body_str = str(body) if body else ""
    answer_preview = body_str[:300].strip()

    return {
        "id":             str(q_id),
        "question":       str(question),
        "score":          round(score_fusion, 4),  # Nilai score secara keseluruhan
        "score_fusion":   round(score_fusion, 4),
        "score_tfidf":    round(float(score_tfidf), 4),
        "score_sbert":    round(float(score_sbert), 4),
        "tag":            str(tag_val),
        "answer_preview": answer_preview,
        "answer_full":    body_str,
    }


# ---------------------------------------------------------------------------
# Helper: deteksi nama kolom tag di DataFrame
# ---------------------------------------------------------------------------
def _detect_tag_column(df: pd.DataFrame) -> str | None:
    """Cari nama kolom yang mewakili tag di DataFrame."""
    for candidate in ("tag", "tags", "Tag", "Tags"):
        if candidate in df.columns:
            return candidate
    return None

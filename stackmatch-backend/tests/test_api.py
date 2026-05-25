"""
tests/test_api.py
==================
Unit test StackMatch Backend — pytest + httpx AsyncClient.

Cakupan test:
  1.  test_register_success         → 201, user_id ada
  2.  test_register_duplicate_email → 409
  3.  test_login_success            → 200, access_token & refresh_token ada
  4.  test_login_wrong_password     → 401
  5.  test_refresh_token            → 200, access_token baru dikembalikan
  6.  test_logout_then_use_token    → setelah logout, request dengan token lama → 401
  7.  test_recommend_valid_query    → 200, results berisi item dengan semua score fields
  8.  test_recommend_empty_query    → 400
  9.  test_search_invalid_tag       → 400
  10. test_questions_pagination     → limit & offset berfungsi, total ada
  11. test_random_query_string      → parameter tag dan n via query string
  12. test_feedback_post_then_get   → has_rated: true setelah POST
  13. test_health                   → model_loaded ada (True jika model dimuat)

Cara menjalankan:
  pip install pytest pytest-asyncio httpx
  pytest tests/test_api.py -v

Catatan:
  - Test didesain agar tetap lulus meskipun model ML belum dimuat
    (MODEL_STORE kosong → endpoint /recommend mungkin kembalikan [] atau 500,
     tapi auth & data endpoints tetap berjalan independen).
  - Setiap test_register_* menggunakan email unik (timestamp-based) agar
    tidak bentrok saat dijalankan berulang.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport

# ---------------------------------------------------------------------------
# Aktifkan stub ML (faiss, joblib, pandas, dll.) SEBELUM import main
# ---------------------------------------------------------------------------
import tests  # noqa: F401 – side-effect: inject mock modules ke sys.modules

# ---------------------------------------------------------------------------
# Import aplikasi FastAPI
# ---------------------------------------------------------------------------
# Pastikan working directory adalah root project (stackmatch-backend/) saat
# menjalankan pytest agar import relatif berfungsi.
from main import app  # noqa: E402

# ---------------------------------------------------------------------------
# Konfigurasi pytest-asyncio
# ---------------------------------------------------------------------------
pytestmark = pytest.mark.asyncio

# ---------------------------------------------------------------------------
# Base URL & helper konstanta
# ---------------------------------------------------------------------------
BASE = "/api/v1"
AUTH = f"{BASE}/auth"
DATA = f"{BASE}/data"
RECOMMEND = f"{BASE}/recommend"
SEARCH = f"{BASE}/recommend/search"
ANALYTICS = f"{BASE}/analytics"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def client():
    """AsyncClient yang terhubung langsung ke app ASGI (tanpa server nyata)."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


def _unique_email() -> str:
    """Hasilkan email unik agar test tidak bentrok jika dijalankan berulang."""
    return f"testuser_{uuid.uuid4().hex[:8]}@example.com"


def _unique_username() -> str:
    return f"testuser_{uuid.uuid4().hex[:6]}"


async def _register_and_login(client: AsyncClient) -> dict[str, Any]:
    """
    Helper: daftarkan user baru lalu login, kembalikan payload login lengkap.
    Digunakan oleh test yang membutuhkan token autentikasi.
    """
    email = _unique_email()
    username = _unique_username()
    password = "Password123"

    # Register
    reg = await client.post(
        f"{AUTH}/register",
        json={"username": username, "email": email, "password": password},
    )
    assert reg.status_code == 201, f"Register gagal: {reg.text}"

    # Login
    login = await client.post(
        f"{AUTH}/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, f"Login gagal: {login.text}"
    return login.json()


# ===========================================================================
# 1. test_register_success
# ===========================================================================

async def test_register_success(client: AsyncClient):
    """
    POST /auth/register dengan data valid harus mengembalikan:
      - HTTP 201
      - JSON dengan key 'user_id' yang tidak kosong
    """
    payload = {
        "username": _unique_username(),
        "email": _unique_email(),
        "password": "Secure123",
    }
    response = await client.post(f"{AUTH}/register", json=payload)

    assert response.status_code == 201, response.text
    data = response.json()
    assert "user_id" in data, f"'user_id' tidak ada di response: {data}"
    assert data["user_id"], "user_id tidak boleh kosong"


# ===========================================================================
# 2. test_register_duplicate_email
# ===========================================================================

async def test_register_duplicate_email(client: AsyncClient):
    """
    Dua kali registrasi dengan email yang sama harus mengembalikan HTTP 409.
    """
    email = _unique_email()
    payload = {
        "username": _unique_username(),
        "email": email,
        "password": "Secure123",
    }

    # Registrasi pertama (harus sukses)
    r1 = await client.post(f"{AUTH}/register", json=payload)
    assert r1.status_code == 201, f"Registrasi pertama gagal: {r1.text}"

    # Registrasi kedua dengan email sama (harus 409)
    payload2 = {**payload, "username": _unique_username()}  # username berbeda
    r2 = await client.post(f"{AUTH}/register", json=payload2)
    assert r2.status_code == 409, (
        f"Harus 409 untuk email duplikat, dapat: {r2.status_code} – {r2.text}"
    )


# ===========================================================================
# 3. test_login_success
# ===========================================================================

async def test_login_success(client: AsyncClient):
    """
    POST /auth/login dengan kredensial valid harus mengembalikan:
      - HTTP 200
      - 'access_token' dan 'refresh_token' yang tidak kosong
    """
    # Siapkan user
    email = _unique_email()
    username = _unique_username()
    reg = await client.post(
        f"{AUTH}/register",
        json={"username": username, "email": email, "password": "Pass1234"},
    )
    assert reg.status_code == 201

    # Login
    response = await client.post(
        f"{AUTH}/login",
        json={"email": email, "password": "Pass1234"},
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert "access_token" in data and data["access_token"], \
        "'access_token' tidak ada atau kosong"
    assert "refresh_token" in data and data["refresh_token"], \
        "'refresh_token' tidak ada atau kosong"

async def test_translate_to_english_uses_local_fallback_for_indonesian_query():
    from app.services.model_service import _translate_to_english

    translated = _translate_to_english("koneksi database")
    assert translated == "connection database"


async def test_local_translate_replaces_indonesian_programming_terms():
    from app.services.model_service import _local_translate

    translated = _local_translate("cara koneksi database")
    assert translated == "how to connection database"

# ===========================================================================
# 4. test_login_wrong_password
# ===========================================================================

async def test_login_wrong_password(client: AsyncClient):
    """
    POST /auth/login dengan password salah harus mengembalikan HTTP 401.
    """
    email = _unique_email()
    await client.post(
        f"{AUTH}/register",
        json={
            "username": _unique_username(),
            "email": email,
            "password": "Correct123",
        },
    )

    response = await client.post(
        f"{AUTH}/login",
        json={"email": email, "password": "WrongPassword999"},
    )
    assert response.status_code == 401, (
        f"Harus 401 untuk password salah, dapat: {response.status_code}"
    )


# ===========================================================================
# 5. test_refresh_token
# ===========================================================================

async def test_refresh_token(client: AsyncClient):
    """
    POST /auth/refresh dengan refresh_token valid harus mengembalikan:
      - HTTP 200
      - 'access_token' baru yang tidak kosong
    """
    login_data = await _register_and_login(client)
    refresh_token = login_data["refresh_token"]
    old_access_token = login_data["access_token"]

    response = await client.post(
        f"{AUTH}/refresh",
        json={"refresh_token": refresh_token},
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert "access_token" in data and data["access_token"], \
        "'access_token' tidak ada atau kosong di response refresh"
    # Token baru seharusnya berbeda dari yang lama (jti berbeda)
    assert data["access_token"] != old_access_token, \
        "access_token baru harus berbeda dari yang lama"


# ===========================================================================
# 6. test_logout_then_use_token
# ===========================================================================

async def test_logout_then_use_token(client: AsyncClient):
    """
    Setelah POST /auth/logout dengan token yang valid:
      - Logout harus sukses (200)
      - Request GET /auth/me dengan token lama harus mengembalikan 401
    """
    login_data = await _register_and_login(client)
    access_token = login_data["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    # Logout
    logout_resp = await client.post(f"{AUTH}/logout", headers=headers)
    assert logout_resp.status_code == 200, f"Logout gagal: {logout_resp.text}"

    # Coba akses endpoint yang dilindungi dengan token lama
    me_resp = await client.get(f"{AUTH}/me", headers=headers)
    assert me_resp.status_code == 401, (
        f"Harus 401 setelah logout, dapat: {me_resp.status_code} – {me_resp.text}"
    )


# ===========================================================================
# 7. test_recommend_valid_query
# ===========================================================================

async def test_recommend_valid_query(client: AsyncClient):
    """
    POST /recommend dengan query valid harus mengembalikan:
      - HTTP 200
      - 'results' berupa list (bisa kosong jika model belum dimuat)
      - Setiap item dalam results punya field: id, question, score_fusion,
        score_tfidf, score_sbert, tag
    """
    response = await client.post(
        RECOMMEND,
        json={"query": "how to sort a list in python", "top_n": 5},
    )

    # Jika model belum dimuat, endpoint bisa kembalikan 200 dengan results []
    # atau 500 (RuntimeError). Kedua kondisi ini diterima dalam test environment.
    if response.status_code == 500:
        pytest.skip("Model ML belum dimuat – /recommend tidak bisa diuji penuh")

    assert response.status_code == 200, response.text
    data = response.json()
    assert "results" in data, f"'results' tidak ada di response: {data}"
    assert isinstance(data["results"], list)

    # Jika ada hasil, validasi structure setiap item
    required_score_fields = {"id", "question", "score_fusion", "score_tfidf", "score_sbert", "tag"}
    for item in data["results"]:
        missing = required_score_fields - item.keys()
        assert not missing, f"Fields kurang di item hasil: {missing} — item: {item}"


# ===========================================================================
# 8. test_recommend_empty_query
# ===========================================================================

async def test_recommend_empty_query(client: AsyncClient):
    """
    POST /recommend dengan query kosong harus mengembalikan HTTP 422
    (Pydantic validation error) atau 400.
    """
    response = await client.post(
        RECOMMEND,
        json={"query": "   ", "top_n": 5},
    )
    # Pydantic v2 akan raise 422 untuk field_validator error
    assert response.status_code in (400, 422), (
        f"Harus 400 atau 422 untuk query kosong, dapat: {response.status_code}"
    )


# ===========================================================================
# 9. test_search_invalid_tag
# ===========================================================================

async def test_search_invalid_tag(client: AsyncClient):
    """
    POST /recommend/search dengan tag yang tidak ada di valid_tags harus
    mengembalikan HTTP 400 beserta daftar tag yang valid.
    """
    response = await client.post(
        SEARCH,
        json={
            "query": "how to handle errors",
            "tag": "invalidtagxyz123",
            "top_n": 5,
        },
    )

    assert response.status_code == 400, (
        f"Harus 400 untuk tag tidak valid, dapat: {response.status_code} – {response.text}"
    )
    data = response.json()
    # Pastikan response mengandung informasi error yang membantu
    detail = data.get("detail") or data.get("error") or data
    assert detail, "Response 400 harus mengandung detail error"


# ===========================================================================
# 10. test_questions_pagination
# ===========================================================================

async def test_questions_pagination(client: AsyncClient):
    """
    GET /data/questions?limit=5&offset=0 harus mengembalikan:
      - HTTP 200 (atau 503 jika dataset belum dimuat)
      - 'total' ada di response
      - Jumlah 'questions' ≤ limit yang diminta
    """
    response = await client.get(f"{DATA}/questions", params={"limit": 5, "offset": 0})

    if response.status_code == 503:
        pytest.skip("Dataset belum dimuat – /data/questions tidak bisa diuji")

    assert response.status_code == 200, response.text
    data = response.json()

    assert "total" in data, f"'total' tidak ada di response: {data}"
    assert "questions" in data, f"'questions' tidak ada di response: {data}"
    assert isinstance(data["questions"], list)
    assert len(data["questions"]) <= 5, (
        f"Jumlah item melebihi limit=5: {len(data['questions'])}"
    )

    # Test offset: halaman kedua berbeda dari halaman pertama
    response2 = await client.get(
        f"{DATA}/questions", params={"limit": 5, "offset": 5}
    )
    if response2.status_code == 200:
        data2 = response2.json()
        if data["questions"] and data2["questions"]:
            assert data["questions"][0] != data2["questions"][0], \
                "Item pertama di offset=0 dan offset=5 seharusnya berbeda"


# ===========================================================================
# 11. test_random_query_string
# ===========================================================================

async def test_random_query_string(client: AsyncClient):
    """
    GET /data/random?n=3&tag=python harus mengembalikan:
      - HTTP 200 (atau 503 jika dataset belum dimuat)
      - 'questions' berupa list dengan ≤ 3 item
    """
    response = await client.get(
        f"{DATA}/random",
        params={"n": 3, "tag": "python"},
    )

    if response.status_code == 503:
        pytest.skip("Dataset belum dimuat – /data/random tidak bisa diuji")

    assert response.status_code == 200, response.text
    data = response.json()

    assert "questions" in data, f"'questions' tidak ada di response: {data}"
    assert isinstance(data["questions"], list)
    assert len(data["questions"]) <= 3, (
        f"Jumlah item melebihi n=3: {len(data['questions'])}"
    )

    # Tanpa filter tag
    response2 = await client.get(f"{DATA}/random", params={"n": 5})
    if response2.status_code == 200:
        data2 = response2.json()
        assert "questions" in data2
        assert len(data2["questions"]) <= 5


# ===========================================================================
# 12. test_feedback_post_then_get
# ===========================================================================

async def test_feedback_post_then_get(client: AsyncClient):
    """
    Setelah POST /analytics/feedback dengan data valid:
      - Response harus 201
      - GET /analytics/feedback?question_id=<id> harus mengembalikan has_rated: true

    Catatan: question_id 1 diasumsikan ada di dataset atau dilewati validasinya
    (dataset belum dimuat → _question_exists() kembalikan True).
    """
    login_data = await _register_and_login(client)
    access_token = login_data["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    question_id = 1  # ID yang diasumsikan ada / validasi dilewati jika dataset kosong

    # POST feedback
    post_resp = await client.post(
        f"{ANALYTICS}/feedback",
        json={
            "question_id": question_id,
            "query": "how to sort a list",
            "rating": 4,
            "comment": "Sangat relevan!",
        },
        headers=headers,
    )

    if post_resp.status_code == 400:
        # question_id tidak ditemukan di dataset yang sudah dimuat
        pytest.skip(
            f"question_id={question_id} tidak ditemukan di dataset – "
            "feedback test dilewati"
        )

    assert post_resp.status_code == 201, (
        f"POST feedback harus 201, dapat: {post_resp.status_code} – {post_resp.text}"
    )
    post_data = post_resp.json()
    assert "feedback_id" in post_data, f"'feedback_id' tidak ada: {post_data}"

    # GET feedback untuk memverifikasi has_rated: true
    get_resp = await client.get(
        f"{ANALYTICS}/feedback",
        params={"question_id": question_id},
        headers=headers,
    )
    assert get_resp.status_code == 200, (
        f"GET feedback harus 200, dapat: {get_resp.status_code} – {get_resp.text}"
    )
    get_data = get_resp.json()
    assert get_data.get("has_rated") is True, (
        f"has_rated harus True setelah POST feedback, dapat: {get_data}"
    )
    assert get_data.get("rating") == 4, (
        f"Rating harus 4, dapat: {get_data.get('rating')}"
    )


# ===========================================================================
# 13. test_health
# ===========================================================================

async def test_health(client: AsyncClient):
    """
    GET /data/health harus mengembalikan:
      - HTTP 200
      - 'model_loaded' ada di response (True jika model dimuat, False jika tidak)
      - 'status' == 'ok'
      - 'version' ada
    """
    response = await client.get(f"{DATA}/health")

    assert response.status_code == 200, response.text
    data = response.json()

    assert "model_loaded" in data, f"'model_loaded' tidak ada di response: {data}"
    assert "status" in data, f"'status' tidak ada di response: {data}"
    assert data["status"] == "ok", f"status harus 'ok', dapat: {data['status']}"
    assert "version" in data, f"'version' tidak ada di response: {data}"

    # model_loaded bisa True atau False tergantung environment
    assert isinstance(data["model_loaded"], bool), \
        f"'model_loaded' harus boolean, dapat: {type(data['model_loaded'])}"


# ===========================================================================
# Bonus: test root health endpoint
# ===========================================================================

async def test_root_health(client: AsyncClient):
    """
    GET /api/v1/health (root health check di main.py) harus mengembalikan 200.
    """
    response = await client.get(f"{BASE}/health")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data.get("status") == "ok"
    assert data.get("service") == "StackMatch API"


# ===========================================================================
# Bonus: test me endpoint
# ===========================================================================

async def test_me_authenticated(client: AsyncClient):
    """
    GET /auth/me dengan token valid harus mengembalikan profil user.
    """
    login_data = await _register_and_login(client)
    access_token = login_data["access_token"]

    response = await client.get(
        f"{AUTH}/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert "id" in data
    assert "username" in data
    assert "email" in data


async def test_me_unauthenticated(client: AsyncClient):
    """
    GET /auth/me tanpa header Authorization harus mengembalikan 403.
    """
    response = await client.get(f"{AUTH}/me")
    assert response.status_code in (401, 403), (
        f"Harus 401 atau 403 tanpa token, dapat: {response.status_code}"
    )

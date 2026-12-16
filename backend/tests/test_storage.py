"""Photo storage: the local and S3-compatible backends, signed links, and the API on top of them.

The S3 backend is exercised through FakeS3Client, so no bucket, network or credentials are
needed. One test signs a link with the real boto3 (offline) and skips itself if boto3 is absent.
All people, domains, endpoints and keys below are synthetic.
"""
import os
import time
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import storage
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.models import College, Item, User
from app.security import hash_join_code
from app.storage import LocalStorage, ObjectNotFound, S3Storage, StorageError

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"
KEY = "0123456789abcdef0123456789abcdef.jpg"
BUCKET = "campus-photos"
FAKE_SECRET = "test-only-secret-access-key"


class FakeClientError(Exception):
    """Shaped like botocore's ClientError: the error code is in .response."""

    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3Client:
    def __init__(self):
        self.objects: dict[tuple[str, str], dict] = {}
        self.fail_with: Exception | None = None

    def _maybe_fail(self):
        if self.fail_with is not None:
            raise self.fail_with

    def put_object(self, *, Bucket, Key, Body, ContentType, CacheControl):
        self._maybe_fail()
        self.objects[(Bucket, Key)] = {"body": Body, "content_type": ContentType, "cache_control": CacheControl}

    def get_object(self, *, Bucket, Key):
        self._maybe_fail()
        if (Bucket, Key) not in self.objects:
            raise FakeClientError("NoSuchKey")
        return {"Body": BytesIO(self.objects[(Bucket, Key)]["body"])}

    def delete_object(self, *, Bucket, Key):
        self._maybe_fail()
        self.objects.pop((Bucket, Key), None)

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        self._maybe_fail()
        assert operation == "get_object"
        return f"https://r2.example/{Params['Bucket']}/{Params['Key']}?X-Amz-Expires={ExpiresIn}&X-Amz-Signature=fake"


def s3(fake=None, **overrides):
    options = {"bucket": BUCKET, "access_key_id": "", "secret_access_key": "", "client": fake or FakeS3Client()}
    return S3Storage(**{**options, **overrides})


def _override_db():
    db = Session()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def two_colleges():
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_db
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session() as db:
        db.add_all([
            College(id=1, slug="alpha", name="Alpha College", membership_policy="email_domain",
                    allowed_email_domains=["alpha.example"], center_latitude=10.0, center_longitude=20.0),
            College(id=2, slug="beta", name="Beta College", membership_policy="join_code",
                    allowed_email_domains=[], join_code_hash=hash_join_code(BETA_CODE),
                    center_latitude=-30.0, center_longitude=140.0),
        ])
        db.commit()
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


@pytest.fixture
def s3_backend():
    """The API on an S3 backend whose client is the in-memory fake."""
    fake = FakeS3Client()
    previous = storage.set_storage(s3(fake))
    yield fake
    storage.set_storage(previous)


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def member(name, college, verified=True):
    body = {"name": name, "password": PASSWORD}
    if college == "alpha":
        body.update(email=f"{name.lower()}@alpha.example", college_id=1)
    else:
        body.update(email=f"{name.lower()}@mail.example", college_id=2, join_code=BETA_CODE)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 201, response.text
    with Session() as db:
        user = db.get(User, response.json()["user"]["id"])
        user.email_verified_at = datetime.now(timezone.utc) if verified else None
        db.commit()
    return response.json()["access_token"]


def report(token):
    response = client.post("/api/items", headers=auth(token), json={
        "status": "found", "title": "Steel bottle", "description": "left near the stairs", "category": "Bottle",
        "location_name": "Library", "latitude": 10.0, "longitude": 20.0,
        "occurred_at": datetime.now(timezone.utc).isoformat()})
    assert response.status_code == 201, response.text
    return response.json()


def png(color="red"):
    stream = BytesIO()
    Image.new("RGB", (24, 24), color).save(stream, format="PNG")
    return stream.getvalue()


def upload(token, item_id):
    return client.post(f"/api/items/{item_id}/image", headers=auth(token),
                       files={"image": ("photo.png", png(), "image/png")})


def name_of(image_path):
    return image_path.rsplit("/", 1)[1]


# --- names and paths -------------------------------------------------------------------------

def test_only_api_generated_names_are_storage_keys():
    assert storage.valid_key(KEY) and storage.valid_key(KEY.replace(".jpg", ".png"))
    for bad in ("", None, "a.jpg", "../" + KEY, KEY.upper(), KEY.replace(".jpg", ".webp"), KEY + "/x", "sub/" + KEY):
        assert not storage.valid_key(bad)


def test_image_path_round_trips_and_rejects_anything_else():
    assert storage.image_path_for(KEY) == f"/uploads/{KEY}"
    assert storage.key_from_image_path(f"/uploads/{KEY}") == KEY
    for bad in (None, "", KEY, f"/uploads/../{KEY}", "/uploads/a.jpg", f"https://elsewhere.example/uploads/{KEY}"):
        assert storage.key_from_image_path(bad) is None
    with pytest.raises(ValueError):
        storage.image_path_for("../secrets.env")


# --- local backend ---------------------------------------------------------------------------

def test_local_storage_writes_reads_and_deletes(tmp_path):
    store = LocalStorage(str(tmp_path / "photos"))
    store.put(KEY, b"photo-bytes", "image/jpeg")
    assert (tmp_path / "photos" / KEY).read_bytes() == b"photo-bytes"
    assert store.get(KEY) == b"photo-bytes"
    store.delete(KEY)
    store.delete(KEY)  # deleting a missing object is not an error
    with pytest.raises(ObjectNotFound):
        store.get(KEY)


def test_local_storage_refuses_names_it_did_not_generate(tmp_path):
    store = LocalStorage(str(tmp_path))
    for method, args in ((store.put, ("../escape.jpg", b"x", "image/jpeg")), (store.get, ("../escape.jpg",)),
                         (store.delete, ("../escape.jpg",)), (store.url, ("../escape.jpg",))):
        with pytest.raises(ValueError):
            method(*args)
    assert not (tmp_path.parent / "escape.jpg").exists()


def test_local_signed_links_expire_and_cannot_be_altered(tmp_path):
    link = urlsplit(LocalStorage(str(tmp_path)).url(KEY, expires_in=120))
    query = parse_qs(link.query)
    expires, signature = int(query["expires"][0]), query["signature"][0]
    assert link.path == f"/uploads/{KEY}" and 0 < expires - time.time() <= 120
    assert storage.verify_link(KEY, expires, signature)
    other = KEY.replace("0", "f", 1)
    assert not storage.verify_link(other, expires, signature)        # another photo
    assert not storage.verify_link(KEY, expires + 3600, signature)   # extended lifetime
    assert not storage.verify_link(KEY, expires, "0" * 64)
    past = int(time.time()) - 1
    assert not storage.verify_link(KEY, past, storage._link_signature(KEY, past))  # genuine but expired


# --- S3-compatible backend ---------------------------------------------------------------------

def test_s3_storage_writes_reads_and_deletes_in_its_bucket():
    fake = FakeS3Client()
    store = s3(fake)
    store.put(KEY, b"photo-bytes", "image/jpeg")
    stored = fake.objects[(BUCKET, KEY)]
    assert stored["body"] == b"photo-bytes" and stored["content_type"] == "image/jpeg"
    assert stored["cache_control"].startswith("private")  # never cacheable by shared caches
    assert store.get(KEY) == b"photo-bytes"
    store.delete(KEY)
    assert fake.objects == {}
    with pytest.raises(ObjectNotFound):
        store.get(KEY)


def test_s3_storage_refuses_names_it_did_not_generate():
    fake = FakeS3Client()
    store = s3(fake)
    for method, args in ((store.put, ("other/tenant.jpg", b"x", "image/jpeg")), (store.get, ("other/tenant.jpg",)),
                         (store.delete, ("other/tenant.jpg",)), (store.url, ("other/tenant.jpg",))):
        with pytest.raises(ValueError):
            method(*args)
    assert fake.objects == {}


def test_s3_failures_are_storage_errors_not_missing_objects():
    fake = FakeS3Client()
    store = s3(fake)
    fake.fail_with = FakeClientError("AccessDenied")
    for method, args in ((store.put, (KEY, b"x", "image/jpeg")), (store.get, (KEY,)), (store.delete, (KEY,)),
                         (store.url, (KEY,))):
        with pytest.raises(StorageError) as caught:
            method(*args)
        assert not isinstance(caught.value, ObjectNotFound)
    fake.fail_with = ConnectionError("endpoint unreachable")
    with pytest.raises(StorageError):
        store.get(KEY)


def test_s3_links_are_signed_and_short_lived_unless_a_public_base_is_configured():
    private = s3(signed_url_seconds=300)
    assert private.signed_links
    assert "X-Amz-Expires=300" in private.url(KEY) and "X-Amz-Signature=" in private.url(KEY)
    assert "X-Amz-Expires=60" in private.url(KEY, expires_in=60)
    public = s3(public_base_url="https://photos.example/")
    assert not public.signed_links and public.url(KEY) == f"https://photos.example/{KEY}"


def test_s3_storage_requires_a_bucket_and_keys_and_never_prints_them():
    with pytest.raises(ValueError, match="S3_BUCKET"):
        S3Storage(bucket="", access_key_id="id", secret_access_key=FAKE_SECRET)
    with pytest.raises(ValueError, match="S3_ACCESS_KEY_ID"):
        S3Storage(bucket=BUCKET, access_key_id="", secret_access_key="")
    assert FAKE_SECRET not in repr(s3(secret_access_key=FAKE_SECRET))


def test_real_boto3_presigns_an_r2_style_link_offline():
    pytest.importorskip("boto3")
    store = S3Storage(bucket=BUCKET, access_key_id="test-only-access-key-id", secret_access_key=FAKE_SECRET,
                      endpoint_url="https://account-id.r2.example", region="auto", signed_url_seconds=120)
    link = urlsplit(store.url(KEY))
    query = parse_qs(link.query)
    assert link.netloc == "account-id.r2.example" and link.path == f"/{BUCKET}/{KEY}"  # path-style addressing
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"] and query["X-Amz-Expires"] == ["120"]
    assert query["X-Amz-Signature"][0] and FAKE_SECRET not in link.query


# --- choosing the backend ----------------------------------------------------------------------

def test_backend_is_chosen_by_configuration(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "local")
    assert isinstance(storage.build_storage(), LocalStorage)

    monkeypatch.setattr(settings, "storage_backend", "s3")
    with pytest.raises(ValueError, match="S3_BUCKET"):  # incomplete s3 settings stop the API at startup
        storage.build_storage()

    built_with = {}
    monkeypatch.setattr(S3Storage, "_build_client",
                        lambda self, key_id, secret: built_with.update(key_id=key_id, secret=secret) or FakeS3Client())
    for name, value in (("s3_bucket", BUCKET), ("s3_access_key_id", "test-only-access-key-id"),
                        ("s3_secret_access_key", FAKE_SECRET), ("s3_endpoint_url", "https://account-id.r2.example"),
                        ("s3_region", "auto"), ("s3_public_base_url", ""), ("storage_signed_url_seconds", 90)):
        monkeypatch.setattr(settings, name, value)
    store = storage.build_storage()
    assert isinstance(store, S3Storage) and store.bucket == BUCKET and store.signed_url_seconds == 90
    assert store.endpoint_url == "https://account-id.r2.example" and store.signed_links
    assert built_with == {"key_id": "test-only-access-key-id", "secret": FAKE_SECRET}


def test_local_is_the_default_and_needs_no_credentials():
    assert settings.storage_backend == "local" and not settings.s3_access_key_id and not settings.s3_secret_access_key
    assert settings.legacy_upload_links is False
    assert isinstance(storage.get_storage(), LocalStorage)


# --- the API on the S3 backend -------------------------------------------------------------------

def test_upload_on_s3_stores_in_the_bucket_not_on_disk_and_analysis_still_runs(s3_backend):
    owner = member("Asha", "alpha")
    item = report(owner)
    response = upload(owner, item["id"])
    assert response.status_code == 200, response.text
    image_path = response.json()["image_path"]
    name = name_of(image_path)
    assert image_path == f"/uploads/{name}" and storage.valid_key(name)  # same stored path as local storage
    assert s3_backend.objects[(BUCKET, name)]["content_type"] == "image/jpeg"
    assert not Path(settings.upload_dir, name).exists()
    # The background analysis read the cleaned photo back from the bucket.
    analysis = client.get(f"/api/items/{item['id']}/image-analysis", headers=auth(owner)).json()
    assert analysis["status"] == "done" and analysis["colors"]


def test_stored_path_on_s3_redirects_to_a_short_lived_signed_link(s3_backend):
    owner = member("Asha", "alpha")
    item = report(owner)
    image_path = upload(owner, item["id"]).json()["image_path"]
    response = client.get(image_path, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith(f"https://r2.example/{BUCKET}/{name_of(image_path)}?")
    assert f"X-Amz-Expires={settings.storage_signed_url_seconds}" in response.headers["location"]
    reuse = int(response.headers["cache-control"].removeprefix("private, max-age="))
    assert reuse < settings.storage_signed_url_seconds  # the redirect is never reused past the link's lifetime
    assert client.get(f"/uploads/{KEY}/../x", follow_redirects=False).status_code == 404
    assert client.get("/uploads/not-a-photo.txt", follow_redirects=False).status_code == 404


def test_image_url_is_for_verified_members_of_the_items_college_only(s3_backend):
    owner, classmate = member("Asha", "alpha"), member("Bala", "alpha")
    outsider, unverified = member("Chen", "beta"), member("Dev", "alpha", verified=False)
    item = report(owner)
    assert client.get(f"/api/items/{item['id']}/image-url", headers=auth(owner)).status_code == 404  # no photo yet
    name = name_of(upload(owner, item["id"]).json()["image_path"])

    for token in (owner, classmate):
        response = client.get(f"/api/items/{item['id']}/image-url", headers=auth(token))
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json()["expires_in"] == settings.storage_signed_url_seconds
        assert response.json()["url"].startswith(f"https://r2.example/{BUCKET}/{name}?")
    assert client.get(f"/api/items/{item['id']}/image-url").status_code == 401
    assert client.get(f"/api/items/{item['id']}/image-url", headers=auth(unverified)).status_code == 403
    assert client.get(f"/api/items/{item['id']}/image-url", headers=auth(outsider)).status_code == 404

    with Session() as db:  # a hidden listing's photo is not handed to other members
        db.get(Item, item["id"]).moderation_status = "hidden"
        db.commit()
    assert client.get(f"/api/items/{item['id']}/image-url", headers=auth(classmate)).status_code == 404
    assert client.get(f"/api/items/{item['id']}/image-url", headers=auth(owner)).status_code == 200


def test_storage_outage_fails_the_upload_cleanly(s3_backend):
    owner = member("Asha", "alpha")
    item = report(owner)
    s3_backend.fail_with = ConnectionError("endpoint unreachable")
    response = upload(owner, item["id"])
    assert response.status_code == 503 and "endpoint" not in response.text
    s3_backend.fail_with = None
    assert client.get(f"/api/items/{item['id']}", headers=auth(owner)).json()["image_path"] is None
    assert s3_backend.objects == {}


def test_public_base_url_is_an_explicit_opt_in():
    fake = FakeS3Client()
    previous = storage.set_storage(s3(fake, public_base_url="https://photos.example"))
    try:
        owner = member("Asha", "alpha")
        item = report(owner)
        name = name_of(upload(owner, item["id"]).json()["image_path"])
        body = client.get(f"/api/items/{item['id']}/image-url", headers=auth(owner)).json()
        assert body == {"url": f"https://photos.example/{name}", "expires_in": None}
    finally:
        storage.set_storage(previous)


# --- the API on local storage ----------------------------------------------------------------

def test_local_photos_require_signed_url_by_default():
    owner = member("Asha", "alpha")
    item = report(owner)
    image_path = upload(owner, item["id"]).json()["image_path"]
    assert Path(settings.upload_dir, name_of(image_path)).is_file()
    assert client.get(image_path).status_code == 404

    link = client.get(f"/api/items/{item['id']}/image-url", headers=auth(owner))
    assert link.status_code == 200 and link.json()["expires_in"] == settings.storage_signed_url_seconds
    photo = client.get(link.json()["url"])
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg" and "etag" in photo.headers
    assert client.get(link.json()["url"], headers={"If-None-Match": photo.headers["etag"]}).status_code == 304
    assert client.head(link.json()["url"]).status_code == 200
    assert client.get(f"/uploads/{KEY}").status_code == 404  # valid name, nothing stored


def test_legacy_upload_links_are_an_explicit_compatibility_opt_in(monkeypatch):
    owner = member("Asha", "alpha")
    item = report(owner)
    image_path = upload(owner, item["id"]).json()["image_path"]
    monkeypatch.setattr(settings, "legacy_upload_links", True)
    assert client.get(image_path).status_code == 200


def test_without_legacy_links_local_photos_need_a_signed_link(monkeypatch):
    owner = member("Asha", "alpha")
    item = report(owner)
    image_path = upload(owner, item["id"]).json()["image_path"]
    monkeypatch.setattr(settings, "legacy_upload_links", False)
    assert client.get(image_path).status_code == 404

    body = client.get(f"/api/items/{item['id']}/image-url", headers=auth(owner)).json()
    assert body["url"].startswith(image_path + "?") and body["expires_in"] == settings.storage_signed_url_seconds
    assert client.get(body["url"]).status_code == 200
    assert client.get(body["url"][:-1] + ("0" if body["url"][-1] != "0" else "1")).status_code == 404  # altered
    past = int(time.time()) - 1
    expired = f"{image_path}?expires={past}&signature={storage._link_signature(name_of(image_path), past)}"
    assert client.get(expired).status_code == 404

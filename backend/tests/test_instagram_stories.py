"""
Stories no Instagram: publicar agora, agendar e o agendador publicam como STORIES,
sem legenda e sem automação de comentário. PNG e WebP viram JPEG no upload.
"""
import io
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from app.models.meta_connection import MetaConnection, PROVIDER_INSTAGRAM, STATUS_ACTIVE
from app.models.schedule import PostSchedule
from app.services import instagram_service, post_media, scheduler
from app.services.meta_token_service import encrypt_token
from tests.conftest import TestSession
from tests.test_post_limits import _ig_account


async def _ig_user(make_user, db_session):
    tid, headers = await make_user()
    db_session.add(MetaConnection(account_id=tid, provider=PROVIDER_INSTAGRAM, status=STATUS_ACTIVE,
                                  access_token_encrypted=encrypt_token("T"), ig_business_account_id="IG1"))
    await db_session.flush()
    return tid, headers


@pytest.mark.asyncio
async def test_story_container_has_no_caption():
    calls = []

    async def fake_request(method, url, **kw):
        calls.append(kw.get("json"))
        return {"id": "C1"} if url.endswith("/media") else {"id": "STORY1"}

    with patch.object(instagram_service, "_request", side_effect=fake_request), \
         patch.object(instagram_service, "_wait_for_container", new_callable=AsyncMock):
        r = await instagram_service.publish_to_instagram("T", "IG1", "https://cdn/a.jpg", "IMAGE", "legenda",
                                                         post_type="STORY")
        assert r["id"] == "STORY1"
        assert calls[0] == {"media_type": "STORIES", "image_url": "https://cdn/a.jpg"}
        calls.clear()
        await instagram_service.publish_to_instagram("T", "IG1", "https://cdn/v.mp4", "VIDEO", post_type="STORY")
        assert calls[0] == {"media_type": "STORIES", "video_url": "https://cdn/v.mp4"}


@pytest.mark.asyncio
async def test_publish_now_as_story(client, make_user, db_session):
    _, headers = await _ig_user(make_user, db_session)
    with patch("app.services.instagram_service.publish_story", new_callable=AsyncMock,
               return_value={"id": "S1"}) as story, \
         patch("app.services.instagram_service.publish_image_post", new_callable=AsyncMock) as feed:
        r = await client.post("/api/v1/instagram/publish", headers=headers, json={
            "ig_user_id": "IG1", "media_url": "https://cdn/a.jpg", "media_type": "IMAGE", "post_type": "STORY"})
    assert r.status_code == 200, r.text
    assert r.json()["media_id"] == "S1"
    story.assert_awaited_once()
    assert story.call_args.kwargs["video"] is False
    feed.assert_not_awaited()


@pytest.mark.asyncio
async def test_story_rejects_comment_automation_and_unknown_type(client, make_user, db_session):
    _, headers = await _ig_user(make_user, db_session)
    body = {"ig_user_id": "IG1", "media_url": "https://cdn/a.jpg", "post_type": "STORY", "automation_keyword": "QUERO"}
    with patch("app.services.instagram_service.publish_story", new_callable=AsyncMock) as story:
        r = await client.post("/api/v1/instagram/publish", headers=headers, json=body)
        assert r.status_code == 422 and "comentário" in r.json()["detail"]
        r = await client.post("/api/v1/instagram/schedule", headers=headers,
                              json={**body, "scheduled_for": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
        assert r.status_code == 422
        r = await client.post("/api/v1/instagram/publish", headers=headers,
                              json={**body, "post_type": "REELZ", "automation_keyword": None})
        assert r.status_code == 422
        story.assert_not_awaited()


@pytest.mark.asyncio
async def test_scheduled_story_is_saved_and_published_as_story(client, make_user, db_session):
    _, headers = await _ig_user(make_user, db_session)
    r = await client.post("/api/v1/instagram/schedule", headers=headers, json={
        "ig_user_id": "IG1", "media_url": "https://cdn/v.mp4", "media_type": "VIDEO", "post_type": "STORY",
        "scheduled_for": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
    assert r.status_code == 201, r.text
    assert r.json()["post_type"] == "STORY"

    async with TestSession() as db:
        acc = await _ig_account(db)
        post = PostSchedule(account_id=acc.id, ig_user_id="IG1", media_type="VIDEO", post_type="STORY",
                            media_url=f"{post_media.local_prefix()}{uuid.uuid4().hex}.mp4",
                            scheduled_for=datetime.now(timezone.utc) - timedelta(minutes=1), status="scheduled")
        db.add(post)
        await db.commit()
        post_id = post.id
    with patch("app.services.instagram_service.publish_story", new_callable=AsyncMock,
               return_value={"id": "S2"}) as story, \
         patch("app.services.instagram_service.publish_video_post", new_callable=AsyncMock) as reels:
        await scheduler.run_due_posts(TestSession)
    assert story.await_count == 1 and story.call_args.kwargs["video"] is True
    reels.assert_not_awaited()
    async with TestSession() as db:
        assert (await db.get(PostSchedule, post_id)).status == "published"


def _png(mode="RGBA") -> bytes:
    img = Image.new(mode, (40, 60), (200, 30, 90, 0) if mode == "RGBA" else (200, 30, 90))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


@pytest.mark.asyncio
async def test_png_upload_becomes_jpeg(client, make_user, monkeypatch, tmp_path):
    monkeypatch.setattr("app.routes.instagram_api.UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(post_media, "UPLOAD_DIR", tmp_path)
    _, headers = await make_user()
    r = await client.post("/api/v1/instagram/upload-media", headers=headers,
                          files={"file": ("arte.png", _png(), "image/png")})
    assert r.status_code == 200, r.text
    url = r.json()["media_url"]
    assert url.endswith(".jpg")
    saved = (tmp_path / url.rsplit("/", 1)[-1]).read_bytes()
    with Image.open(io.BytesIO(saved)) as img:
        assert img.format == "JPEG" and img.size == (40, 60)
        assert img.getpixel((0, 0)) == (255, 255, 255)  # transparente vira branco

    r = await client.post("/api/v1/instagram/upload-media", headers=headers,
                          files={"file": ("quebrada.png", b"nao e imagem", "image/png")})
    assert r.status_code == 415

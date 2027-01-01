"""Tests for T5.5: KB article authorship, version history, comments, and ratings.

Covers the four gaps called out in the feature review:

* **Authorship** — ``created_by`` is recorded on create and surfaced as ``author_id``.
* **Version history** — every content-bearing change to an article snapshots a
  ``KnowledgeBaseArticleRevision`` (monotonic ``version_number``); a no-op update
  does not create one; revisions can be listed, fetched, and restored.
* **Comments** — authenticated users add comments; admins see all (incl. unapproved),
  non-admins see approved comments only.
* **Ratings** — a user's helpful/unhelpful rating upserts (one per user/article) and
  the helpful count is reflected in article dicts.

All persistence uses the fresh-schema PostgreSQL ``db_session`` fixture. The API
functions are exercised directly with real ``User`` objects (they take ``db`` and
``current_user`` as plain parameters), so no network or full-app auth wiring is needed.
"""
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, func as _func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import knowledge_base as kb_api
from app.models.auth import User
from app.models.services import (
    KnowledgeBaseArticle,
    KnowledgeBaseArticleRevision,
    KnowledgeBaseArticleComment,
    KnowledgeBaseArticleRating,
)


@pytest_asyncio.fixture
async def session(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


async def _make_user(session, uid, role="user", tenant_id=None):
    user = User(
        id=uid,
        username=f"user{uid}",
        email=f"user{uid}@test.local",
        password_hash="x",
        role=role,
        tenant_id=tenant_id,
    )
    session.add(user)
    await session.flush()
    return user


async def _create_article(session, title="How to reset password", author=None, is_published=True):
    """Create an article via the API function; return the persisted article id.

    ``create_kb_article`` always creates published articles, so drafts are produced
    by flipping ``is_published`` directly on the persisted row (as an admin would).
    """
    result = await kb_api.create_kb_article(
        title=title,
        content="body-v1",
        slug=None,
        sort_order=0,
        is_featured=False,
        display_order=0,
        allowed_group_ids=None,
        current_user=author,
        admin=author,
        db=session,
    )
    article_id = result["id"]
    await session.commit()

    if not is_published:
        article = (await session.execute(
            select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.id == article_id)
        )).scalar_one()
        article.is_published = False
        await session.commit()

    return article_id


# --------------------------------------------------------------------------- #
# Authorship
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_create_records_created_by_author(session):
    author = await _make_user(session, 101, role="admin")
    article_id = await _create_article(session, author=author)

    article = (await session.execute(
        select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.id == article_id)
    )).scalar_one()
    assert article.created_by == 101

    d = await kb_api.get_kb_article(article_id, current_user=author, db=session)
    assert d["author_id"] == 101


@pytest.mark.asyncio
async def test_create_without_author_has_null_author(session):
    author = await _make_user(session, 102, role="admin")
    article_id = await _create_article(session, author=author)
    # Simulate an import/legacy path that leaves created_by unset.
    article = (await session.execute(
        select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.id == article_id)
    )).scalar_one()
    article.created_by = None
    await session.commit()

    d = await kb_api.get_kb_article(article_id, current_user=author, db=session)
    assert d["author_id"] is None


# --------------------------------------------------------------------------- #
# Version history
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_update_captures_revision_on_content_change(session):
    author = await _make_user(session, 201, role="admin")
    article_id = await _create_article(session, author=author)

    await kb_api.update_kb_article(
        article_id, {"content": "body-v2", "change_note": "fixed typo"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()

    revs = (await session.execute(select(KnowledgeBaseArticleRevision).where(
        KnowledgeBaseArticleRevision.article_id == article_id
    ))).scalars().all()
    # revision #1 is the initial snapshot; revision #2 captures the post-change state.
    assert [r.version_number for r in revs] == [1, 2]
    assert revs[0].content == "body-v1"
    assert revs[0].change_note == "Initial version"
    assert revs[1].content == "body-v2"
    assert revs[1].change_note == "fixed typo"
    assert revs[1].created_by == 201


@pytest.mark.asyncio
async def test_update_increments_version_numbers(session):
    author = await _make_user(session, 202, role="admin")
    article_id = await _create_article(session, author=author)

    for i in (2, 3, 4):
        await kb_api.update_kb_article(
            article_id, {"content": f"body-v{i}"},
            current_user=author, admin=author, db=session,
        )
        await session.commit()

    revs = (await session.execute(select(KnowledgeBaseArticleRevision).where(
        KnowledgeBaseArticleRevision.article_id == article_id
    ))).scalars().all()
    assert [r.version_number for r in revs] == [1, 2, 3, 4]


@pytest.mark.asyncio
async def test_no_op_update_does_not_create_revision(session):
    author = await _make_user(session, 203, role="admin")
    article_id = await _create_article(session, author=author)

    # Update a field to the same value it already has -> no real change.
    await kb_api.update_kb_article(
        article_id, {"content": "body-v1"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()

    revs = (await session.execute(select(KnowledgeBaseArticleRevision).where(
        KnowledgeBaseArticleRevision.article_id == article_id
    ))).scalars().all()
    # The initial revision from create remains; the no-op update adds none.
    assert len(revs) == 1
    assert revs[0].version_number == 1
    assert revs[0].content == "body-v1"


@pytest.mark.asyncio
async def test_title_change_also_triggers_revision(session):
    author = await _make_user(session, 204, role="admin")
    article_id = await _create_article(session, author=author)

    await kb_api.update_kb_article(
        article_id, {"title": "New Title"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()

    revs = (await session.execute(select(KnowledgeBaseArticleRevision).where(
        KnowledgeBaseArticleRevision.article_id == article_id
    ))).scalars().all()
    assert len(revs) == 2
    assert revs[0].title == "How to reset password"
    assert revs[1].title == "New Title"


@pytest.mark.asyncio
async def test_list_revisions_newest_last(session):
    author = await _make_user(session, 205, role="admin")
    article_id = await _create_article(session, author=author)

    await kb_api.update_kb_article(
        article_id, {"content": "body-v2"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()

    revs = await kb_api.list_kb_article_revisions(article_id, current_user=author, db=session)
    assert [r["version_number"] for r in revs["items"]] == [1, 2]
    assert revs["items"][0]["content"] == "body-v1"
    assert revs["items"][1]["content"] == "body-v2"
    assert revs["items"][1]["author_id"] == 205


@pytest.mark.asyncio
async def test_get_revision_404_when_missing(session):
    author = await _make_user(session, 206, role="admin")
    article_id = await _create_article(session, author=author)
    await kb_api.update_kb_article(
        article_id, {"content": "body-v2"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()

    with pytest.raises(HTTPException) as exc:
        await kb_api.get_kb_article_revision(99999, current_user=author, db=session)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_restore_reverts_article_to_prior_version(session):
    author = await _make_user(session, 207, role="admin")
    article_id = await _create_article(session, author=author, title="Original Title")

    await kb_api.update_kb_article(
        article_id, {"content": "body-v2", "title": "Changed Title"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()

    revs = await kb_api.list_kb_article_revisions(article_id, current_user=author, db=session)
    assert len(revs["items"]) == 2
    # Restore to the initial snapshot (revision #1): original content + title.
    rev_id = revs["items"][0]["id"]

    res = await kb_api.restore_kb_article_revision(
        article_id, rev_id, current_user=author, admin=author, db=session,
    )
    assert res["content"] == "body-v1"
    assert res["title"] == "Original Title"

    article = (await session.execute(
        select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.id == article_id)
    )).scalar_one()
    assert article.content == "body-v1"
    assert article.title == "Original Title"


@pytest.mark.asyncio
async def test_restore_404_when_revision_not_for_article(session):
    author = await _make_user(session, 208, role="admin")
    a1 = await _create_article(session, author=author)
    a2 = await _create_article(session, author=author, title="Other")
    await kb_api.update_kb_article(
        a2, {"content": "other-v2"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()
    rev_a2 = (await session.execute(select(KnowledgeBaseArticleRevision).where(
        KnowledgeBaseArticleRevision.article_id == a2
    ))).scalars().all()[0]

    with pytest.raises(HTTPException) as exc:
        await kb_api.restore_kb_article_revision(a1, rev_a2.id, current_user=author, admin=author, db=session)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_non_admin_cannot_list_revisions_of_draft(session):
    author = await _make_user(session, 209, role="admin")
    reader = await _make_user(session, 210, role="user")
    article_id = await _create_article(session, author=author, is_published=False)
    await kb_api.update_kb_article(
        article_id, {"content": "body-v2"},
        current_user=author, admin=author, db=session,
    )
    await session.commit()

    with pytest.raises(HTTPException) as exc:
        await kb_api.list_kb_article_revisions(article_id, current_user=reader, db=session)
    assert exc.value.status_code == 404


# --------------------------------------------------------------------------- #
# Comments
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_add_and_list_comments(session):
    author = await _make_user(session, 301, role="admin")
    reader = await _make_user(session, 302, role="user")
    article_id = await _create_article(session, author=author)

    res = await kb_api.add_kb_article_comment(
        article_id, "Nice article", current_user=reader, db=session,
    )
    await session.commit()
    assert res["body"] == "Nice article"
    assert res["author_id"] == 302
    assert res["is_approved"] is True

    comments = await kb_api.list_kb_article_comments(article_id, current_user=author, db=session)
    assert len(comments["items"]) == 1
    assert comments["items"][0]["body"] == "Nice article"


@pytest.mark.asyncio
async def test_add_comment_requires_body(session):
    author = await _make_user(session, 303, role="admin")
    article_id = await _create_article(session, author=author)

    with pytest.raises(HTTPException) as exc:
        await kb_api.add_kb_article_comment(article_id, "   ", current_user=author, db=session)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_non_admin_sees_only_approved_comments(session):
    author = await _make_user(session, 304, role="admin")
    reader = await _make_user(session, 305, role="user")
    article_id = await _create_article(session, author=author)

    c1 = await kb_api.add_kb_article_comment(article_id, "approved-1", current_user=reader, db=session)
    c2 = await kb_api.add_kb_article_comment(article_id, "approved-2", current_user=reader, db=session)
    # Force the second comment to be unapproved directly.
    row = (await session.execute(
        select(KnowledgeBaseArticleComment).where(KnowledgeBaseArticleComment.id == c2["id"])
    )).scalar_one()
    row.is_approved = False
    await session.commit()

    admin_comments = await kb_api.list_kb_article_comments(article_id, current_user=author, db=session)
    reader_comments = await kb_api.list_kb_article_comments(article_id, current_user=reader, db=session)

    assert len(admin_comments["items"]) == 2
    assert len(reader_comments["items"]) == 1
    assert reader_comments["items"][0]["body"] == "approved-1"


@pytest.mark.asyncio
async def test_comment_404_for_missing_article(session):
    author = await _make_user(session, 306, role="admin")
    with pytest.raises(HTTPException) as exc:
        await kb_api.add_kb_article_comment(99999, "hi", current_user=author, db=session)
    assert exc.value.status_code == 404


# --------------------------------------------------------------------------- #
# Ratings
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_rating_upserts_per_user(session):
    author = await _make_user(session, 401, role="admin")
    reader = await _make_user(session, 402, role="user")
    article_id = await _create_article(session, author=author)

    r1 = await kb_api.set_kb_article_rating(article_id, True, current_user=reader, db=session)
    assert r1["helpful"] is True
    assert r1["helpful_count"] == 1

    # Same user flips to unhelpful -> still one rating, count drops to 0.
    r2 = await kb_api.set_kb_article_rating(article_id, False, current_user=reader, db=session)
    assert r2["helpful"] is False
    assert r2["helpful_count"] == 0

    # Exactly one rating row persists for this user/article (upsert, not append).
    n = (await session.execute(
        select(_func.count()).where(
            KnowledgeBaseArticleRating.article_id == article_id,
            KnowledgeBaseArticleRating.user_id == reader.id,
        )
    )).scalar_one()
    assert n == 1


@pytest.mark.asyncio
async def test_rating_counts_only_helpful(session):
    author = await _make_user(session, 403, role="admin")
    r1 = await _make_user(session, 404, role="user")
    r2 = await _make_user(session, 405, role="user")
    article_id = await _create_article(session, author=author)

    await kb_api.set_kb_article_rating(article_id, True, current_user=r1, db=session)
    await kb_api.set_kb_article_rating(article_id, False, current_user=r2, db=session)
    await session.commit()

    res = await kb_api.set_kb_article_rating(article_id, True, current_user=r2, db=session)
    assert res["helpful_count"] == 2


@pytest.mark.asyncio
async def test_helpful_count_reflected_in_list(session):
    author = await _make_user(session, 406, role="admin")
    r1 = await _make_user(session, 407, role="user")
    article_id = await _create_article(session, author=author)

    await kb_api.set_kb_article_rating(article_id, True, current_user=r1, db=session)
    await session.commit()

    articles = await kb_api.list_kb_articles(
        service_id=None, search=None, current_user=author, db=session,
    )
    match = [a for a in articles["items"] if a["id"] == article_id]
    assert len(match) == 1
    assert match[0]["helpful_count"] == 1


@pytest.mark.asyncio
async def test_rating_404_for_unpublished_article_to_non_admin(session):
    author = await _make_user(session, 408, role="admin")
    reader = await _make_user(session, 409, role="user")
    article_id = await _create_article(session, author=author, is_published=False)

    with pytest.raises(HTTPException) as exc:
        await kb_api.set_kb_article_rating(article_id, True, current_user=reader, db=session)
    assert exc.value.status_code == 404

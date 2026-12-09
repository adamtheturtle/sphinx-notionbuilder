"""Tests for the _publish_to_notion event callback."""

import json
import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
import responses
import respx
from click.testing import CliRunner
from sphinx.errors import ExtensionError
from sphinx.testing.util import SphinxTestApp
from ultimate_notion import Session
from ultimate_notion.blocks import BulletedItem
from ultimate_notion.rich_text import text
from ultimate_notion.utils import serialize_block_with_children

from sphinx_notion import publish_to_notion
from sphinx_notion._upload import PageHasSubpagesError
from tests._wiremock import (
    JSONValue,
    count_mock_requests,
    count_page_metadata_clear_requests,
    json_array,
    json_object,
)
from tests.conftest import open_mock_session


def test_publish_skips_on_exception(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """_publish_to_notion returns immediately when a build exception is
    given.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    app = make_app(
        srcdir=srcdir,
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    warnings_before = app.warning.getvalue()
    _ = app.emit("build-finished", RuntimeError("build failed"))
    assert app.warning.getvalue() == warnings_before


def test_publish_skips_when_disabled(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """_publish_to_notion returns immediately when notion_publish is False."""
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(
        data="Test\n====\n", encoding="utf-8"
    )
    app = make_app(
        buildername="notion",
        srcdir=srcdir,
        confoverrides={
            "extensions": ["sphinx_notion"],
            "notion_publish": False,
        },
    )
    app.build()
    assert app.statuscode == 0
    assert app.config["notion_notification_mode"] == "default"


def test_publish_rejects_unsupported_notification_mode(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Publishing requires a supported notification mode."""
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()

    with pytest.raises(
        expected_exception=ExtensionError,
        match="notion_notification_mode must be one of default",
    ):
        _ = make_app(
            srcdir=srcdir,
            confoverrides={
                "extensions": ["sphinx_notion"],
                "notion_publish": True,
                "notion_page_id": "abc123",
                "notion_page_title": "Test Page",
                "notion_notification_mode": "silent",
            },
        )


def test_publish_skips_when_not_notion_builder(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """_publish_to_notion returns when the active builder is not
    notion.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(
        data="Test\n====\n", encoding="utf-8"
    )
    app = make_app(
        srcdir=srcdir,
        confoverrides={
            "extensions": ["sphinx_notion"],
            "notion_publish": True,
            "notion_parent_page_id": "abc123",
            "notion_page_title": "Test",
        },
    )
    app.build()
    assert app.statuscode == 0


def test_publish_skips_when_no_output_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """_publish_to_notion warns and returns when ``index.json`` does not
    exist.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    app = make_app(
        buildername="notion",
        srcdir=srcdir,
        confoverrides={
            "extensions": ["sphinx_notion"],
            "notion_publish": True,
            "notion_parent_page_id": "abc123",
            "notion_page_title": "Test",
        },
    )
    _ = app.emit("build-finished", None)
    assert "index.json found" in app.warning.getvalue()


def _configure_mock_session(
    *, app: SphinxTestApp, token: str, directory: Path
) -> None:
    """Use the test API session when the Sphinx build publishes."""

    def session_factory(_app: SphinxTestApp, base_url: str, /) -> Session:
        """Open a Notion session for the test API selected by Sphinx."""
        return open_mock_session(
            base_url=base_url, token=token, directory=directory
        )

    _ = app.connect(event="notion-publish-session", callback=session_factory)


def test_publish_success(
    *,
    make_app: Callable[..., SphinxTestApp],
    mock_api_base_url: str,
    respx_mock: respx.MockRouter,
    notion_token: str,
    parent_page_id: str,
    tmp_path: Path,
) -> None:
    """A Notion build with notion_publish=True uploads to the mock Notion
    API.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(
        data="Hello from publish test.\n",
        encoding="utf-8",
    )
    app = make_app(
        buildername="notion",
        srcdir=srcdir,
        confoverrides={
            "extensions": ["sphinx_notion"],
            "notion_publish": True,
            "notion_parent_page_id": parent_page_id,
            "notion_page_id": parent_page_id,
            "notion_page_title": "Upload Title",
            "notion_api_base_url": mock_api_base_url,
            "notion_notification_mode": "default",
        },
    )
    append_url_path = f"/v1/blocks/{parent_page_id}/children"
    before_count = count_mock_requests(
        mock=respx_mock,
        method="PATCH",
        url_path=append_url_path,
    )
    metadata_clears_before = count_page_metadata_clear_requests(
        mock=respx_mock,
        page_id=parent_page_id,
    )
    with CliRunner().isolation(
        env={
            "NOTION_TOKEN": notion_token,
            "ULTIMATE_NOTION_CONFIG": str(object=tmp_path / "notion.toml"),
        },
    ):
        app.build()
    assert app.statuscode == 0
    assert (
        count_mock_requests(
            mock=respx_mock,
            method="PATCH",
            url_path=append_url_path,
        )
        == before_count + 1
    )
    assert (
        count_page_metadata_clear_requests(
            mock=respx_mock,
            page_id=parent_page_id,
        )
        == metadata_clears_before
    )


@pytest.fixture(name="html_publish_page_id")
def fixture_html_publish_page_id(
    *,
    mock_api_base_url: str,
    parent_page_id: str,
    respx_mock: respx.MockRouter,
) -> str:
    """Reuse the page metadata stubs with a separate page ID for HTML."""
    pages_url = f"{mock_api_base_url}/v1/pages"
    decoded: object = httpx.get(url=f"{pages_url}/{parent_page_id}").json()
    page = json_object(value=decoded)
    page_id = "11440000-0000-0000-0000-000000000001"
    page["id"] = page_id
    _ = respx_mock.get(url=f"{pages_url}/{page_id}").respond(json=page)
    _ = respx_mock.patch(
        url=f"{pages_url}/{page_id.replace('-', '')}"
    ).respond(json=page)
    return page_id


def _block_list(*blocks: dict[str, JSONValue]) -> dict[str, JSONValue]:
    """Build a Notion block list response."""
    return {
        "object": "list",
        "type": "block",
        "block": {},
        "results": list(blocks),
        "has_more": False,
        "next_cursor": None,
    }


def _embed_block(*, block_id: str, url: str) -> dict[str, JSONValue]:
    """Build the Notion response for an embed block."""
    return {
        "object": "block",
        "type": "embed",
        "id": block_id,
        "embed": {"url": url},
    }


def _appended_blocks(*, route: respx.Route) -> list[dict[str, JSONValue]]:
    """Read the blocks sent in the latest append request."""
    decoded: object = json.loads(s=route.calls.last.request.content)
    body = json_object(value=decoded)
    return [
        json_object(value=block)
        for block in json_array(value=body["children"])
    ]


def test_publish_nested_html_and_reuse_unchanged_upload(
    *,
    make_app: Callable[..., SphinxTestApp],
    mock_api_base_url: str,
    html_publish_page_id: str,
    respx_mock: respx.MockRouter,
    notion_token: str,
    tmp_path: Path,
) -> None:
    """Upload nested HTML once and reuse it after its signed URL
    changes.
    """
    iframe_url = "https://example.com/frame"
    html = b"<p>Interactive artifact</p>"
    guide = tmp_path / "guide"
    guide.mkdir()
    (tmp_path / "conf.py").touch()
    _ = (guide / "index.rst").write_text(
        data=textwrap.dedent(
            text=f"""\
                * Item with HTML

                  .. notion-html:: chart file.htm

                .. iframe:: {iframe_url}
                """
        ),
        encoding="utf-8",
    )
    _ = (guide / "chart file.htm").write_bytes(data=html)

    item_id = "11440000-0000-0000-0000-000000000002"
    item = json_object(
        value=serialize_block_with_children(
            block=BulletedItem(text=text(text="Item with HTML"))
        )
    )
    item.update(id=item_id, has_children=True)
    iframe = _embed_block(
        block_id="11440000-0000-0000-0000-000000000003", url=iframe_url
    )
    signed_url = (
        "https://prod-files-secure.s3.us-west-2.amazonaws.com/chart%20file.htm"
        "?X-Amz-Signature="
    )
    html_block_id = "11440000-0000-0000-0000-000000000004"
    uploaded_html = _embed_block(
        block_id=html_block_id, url=f"{signed_url}original"
    )
    blocks_url = f"{mock_api_base_url}/v1/blocks"
    page_children = f"{blocks_url}/{html_publish_page_id}/children"
    item_children = f"{blocks_url}/{item_id}/children"
    root_listing = respx_mock.get(url=page_children).respond(
        json=_block_list()
    )
    root_append = respx_mock.patch(url=page_children).respond(
        json=_block_list(item, iframe)
    )
    nested_append = respx_mock.patch(url=item_children).respond(
        json=_block_list(uploaded_html)
    )
    uploads_before = count_mock_requests(
        mock=respx_mock, method="POST", url_path="/v1/file_uploads"
    )
    app = make_app(
        srcdir=tmp_path,
        buildername="notion",
        confoverrides={
            "extensions": ["sphinx_notion", "sphinx_iframes"],
            "root_doc": "guide/index",
            "notion_publish": True,
            "notion_page_id": html_publish_page_id,
            "notion_page_title": "Upload Title",
            "notion_api_base_url": mock_api_base_url,
        },
    )
    _configure_mock_session(app=app, token=notion_token, directory=tmp_path)

    app.build()

    assert app.statuscode == 0
    appended_item, appended_iframe = _appended_blocks(route=root_append)
    assert appended_item["type"] == "bulleted_list_item"
    assert appended_iframe["embed"] == {"url": iframe_url, "caption": []}
    (appended_html,) = _appended_blocks(route=nested_append)
    assert appended_html["embed"] == {
        "type": "file_upload",
        "file_upload": {"id": "ff000000-0000-0000-0000-000000000001"},
        "caption": [],
    }

    refreshed_url = f"{signed_url}refreshed"
    _ = root_listing.respond(json=_block_list(item, iframe))
    _ = respx_mock.get(url=item_children).respond(
        json=_block_list(
            _embed_block(block_id=html_block_id, url=refreshed_url)
        )
    )
    with responses.RequestsMock() as downloads:
        _ = downloads.get(url=refreshed_url, body=html)
        app.build(force_all=True)

        assert len(downloads.calls) == 1
    assert app.statuscode == 0
    assert root_append.call_count == 1
    assert nested_append.call_count == 1
    assert (
        count_mock_requests(
            mock=respx_mock, method="POST", url_path="/v1/file_uploads"
        )
        == uploads_before + 1
    )


@dataclass(frozen=True, kw_only=True)
class _TestPublishedPage:
    """A page returned by the test upload callback."""

    id: str
    url: str


@dataclass(frozen=True, kw_only=True)
class _UploadCall:
    """Page destinations selected by publication."""

    page_id: str | None
    parent_page_id: str | None
    title: str
    allow_subpages: bool


def test_publish_toctree_as_page_hierarchy(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    notion_token: str,
    mock_api_base_url: str,
) -> None:
    """Each reachable document is published under its parent."""
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(
        data="Root\n====\n\n.. toctree::\n\n   detail\n   guide\n",
        encoding="utf-8",
    )
    _ = (srcdir / "guide.rst").write_text(
        data="Guide\n=====\n\n.. toctree::\n\n   detail\n",
        encoding="utf-8",
    )
    _ = (srcdir / "detail.rst").write_text(
        data="Detail\n======\n",
        encoding="utf-8",
    )
    app = make_app(
        buildername="notion",
        srcdir=srcdir,
        confoverrides={
            "extensions": ["sphinx_notion"],
            "notion_publish": False,
            "notion_api_base_url": mock_api_base_url,
            "notion_page_id": "root-page-id",
            "notion_page_title": "Documentation",
        },
    )
    _configure_mock_session(app=app, token=notion_token, directory=tmp_path)
    app.build()
    assert app.statuscode == 0
    app.config.notion_publish = True

    pages = [
        _TestPublishedPage(id="root-id", url="https://notion.test/root"),
        _TestPublishedPage(id="guide-id", url="https://notion.test/guide"),
        _TestPublishedPage(id="detail-id", url="https://notion.test/detail"),
    ]
    responses_by_call = iter([*pages, pages[0], pages[2], pages[1], pages[0]])
    calls: list[_UploadCall] = []

    def upload(
        *,
        page_id: str | None,
        parent_page_id: str | None,
        title: str,
        allow_subpages: bool,
        **_kwargs: object,
    ) -> _TestPublishedPage:
        """Record the document hierarchy passed to the upload callback."""
        calls.append(
            _UploadCall(
                page_id=page_id,
                parent_page_id=parent_page_id,
                title=title,
                allow_subpages=allow_subpages,
            )
        )
        return next(responses_by_call)

    publish_to_notion(app=app, exception=None, upload=upload)
    assert calls == [
        _UploadCall(
            page_id="root-page-id",
            parent_page_id=None,
            title="Documentation",
            allow_subpages=True,
        ),
        _UploadCall(
            page_id=None,
            parent_page_id="root-id",
            title="Guide",
            allow_subpages=True,
        ),
        _UploadCall(
            page_id=None,
            parent_page_id="guide-id",
            title="Detail",
            allow_subpages=False,
        ),
    ]

    calls.clear()
    app.env.toctree_includes["detail"] = ["guide", "index"]
    publish_to_notion(app=app, exception=None, upload=upload)
    assert [call.title for call in calls] == [
        "Documentation",
        "Detail",
        "Guide",
    ]
    assert [call.parent_page_id for call in calls] == [
        None,
        "root-id",
        "detail-id",
    ]

    calls.clear()
    app.env.toctree_includes["detail"] = list[str]()
    app.env.toctree_includes["index"].append("guide")
    (Path(app.outdir) / "guide.json").unlink()
    publish_to_notion(app=app, exception=None, upload=upload)
    assert len(calls) == 1
    assert "No guide.json found" in app.warning.getvalue()


def test_publish_replace_strategy(
    *,
    make_app: Callable[..., SphinxTestApp],
    mock_api_base_url: str,
    respx_mock: respx.MockRouter,
    notion_token: str,
    parent_page_id: str,
    tmp_path: Path,
) -> None:
    """Automatic publishing passes its configured replace strategy."""
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(
        data="Hello from WireMock upload test\n",
        encoding="utf-8",
    )
    app = make_app(
        buildername="notion",
        srcdir=srcdir,
        confoverrides={
            "extensions": ["sphinx_notion"],
            "notion_publish": True,
            "notion_parent_page_id": parent_page_id,
            "notion_page_title": "Upload Title",
            "notion_api_base_url": mock_api_base_url,
            "notion_upload_strategy": "replace",
        },
    )
    _configure_mock_session(app=app, token=notion_token, directory=tmp_path)
    append_url_path = f"/v1/blocks/{parent_page_id}/children"
    delete_url_path = "/v1/blocks/c02fc1d3-db8b-45c5-a222-27595b15aea7"
    before_append_count = count_mock_requests(
        mock=respx_mock,
        method="PATCH",
        url_path=append_url_path,
    )
    before_delete_count = count_mock_requests(
        mock=respx_mock,
        method="DELETE",
        url_path=delete_url_path,
    )

    app.build()

    assert app.statuscode == 0
    assert app.config["notion_upload_strategy"] == "replace"
    assert (
        count_mock_requests(
            mock=respx_mock,
            method="PATCH",
            url_path=append_url_path,
        )
        == before_append_count + 1
    )
    assert (
        count_mock_requests(
            mock=respx_mock,
            method="DELETE",
            url_path=delete_url_path,
        )
        == before_delete_count + 1
    )


def test_publish_propagates_error(
    *,
    make_app: Callable[..., SphinxTestApp],
    mock_api_base_url: str,
    notion_token: str,
    tmp_path: Path,
) -> None:
    """A Notion build with a failing upload propagates the error."""
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(data="", encoding="utf-8")
    app = make_app(
        buildername="notion",
        srcdir=srcdir,
        confoverrides={
            "extensions": ["sphinx_notion"],
            "notion_publish": True,
            "notion_parent_page_id": "aaaa0000-0000-0000-0000-000000000001",
            "notion_page_title": "Upload Title",
            "notion_api_base_url": mock_api_base_url,
        },
    )
    _configure_mock_session(app=app, token=notion_token, directory=tmp_path)
    with pytest.raises(expected_exception=ExtensionError) as exc_info:
        app.build()
    assert isinstance(exc_info.value.__cause__, PageHasSubpagesError)

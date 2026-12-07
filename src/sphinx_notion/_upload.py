# Pyright reports ``urllib.request.url2pathname`` as deprecated only on Windows
# before Python 3.14. An inline suppression is therefore unnecessary on other
# platforms and versions, where ``reportUnnecessaryTypeIgnoreComment`` rejects
# it. Remove this file-level suppression after Pyright bundles the fix from
# https://github.com/python/typeshed/pull/16427.
# pyright: reportDeprecated=false
"""Upload documentation to Notion.

Inspired by https://github.com/ftnext/sphinx-notion/blob/main/upload.py.
"""

import hashlib
import logging
import urllib.request
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from functools import cache
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, TypeGuard
from urllib.parse import urlparse

import requests
import ultimate_notion.blocks as uno_blocks
from beartype import beartype
from notion_client.errors import HTTPResponseError
from ultimate_notion import Emoji, ExternalFile, NotionFile, Session
from ultimate_notion.blocks import Audio as UnoAudio
from ultimate_notion.blocks import Block, ChildDatabase, ChildPage, ParentBlock
from ultimate_notion.blocks import Embed as UnoEmbed
from ultimate_notion.blocks import File as UnoFile
from ultimate_notion.blocks import Image as UnoImage
from ultimate_notion.blocks import Video as UnoVideo
from ultimate_notion.errors import UnknownPageError
from ultimate_notion.file import UploadedFile
from ultimate_notion.obj_api.blocks import Block as UnoObjAPIBlock
from ultimate_notion.page import Page
from ultimate_notion.utils import serialize_block_with_children

if TYPE_CHECKING:
    from ultimate_notion.database import DataSource

_LOGGER = logging.getLogger(name=__name__)

LOCAL_HTML_URI_PREFIX = "notion-html:"

_FILE_BLOCK_TYPES = (UnoImage, UnoVideo, UnoAudio, uno_blocks.PDF, UnoFile)
# How much of the response body to surface in logs. WAF block pages are
# large HTML documents, so we cap the output to keep logs readable while
# still including the diagnostic content (e.g. the Cloudflare Ray ID).
_MAX_LOGGED_BODY_CHARS = 2000


@beartype
def _file_uri_to_path(*, uri: str) -> Path:
    """Convert a ``file://`` URI to a :class:`Path`."""
    parsed_uri = urlparse(url=uri)
    # Python 3.12 names this parameter ``pathname`` while newer versions name
    # it ``url``, so no keyword works across the supported Python versions.
    return Path(urllib.request.url2pathname(parsed_uri.path))


@beartype
@dataclass(frozen=True, kw_only=True, slots=True)
class _MatchLengths:
    """Matching prefix/suffix lengths for block diffing."""

    prefix: int
    suffix: int


class NotificationMode(Enum):
    """Notification mode used when publishing to Notion."""

    DEFAULT = "default"


class UploadStrategy(Enum):
    """Strategy used to synchronize local blocks with a Notion page.

    ``DIFF`` preserves matching block IDs and their discussions while
    minimizing API calls. ``REPLACE`` appends the complete new document before
    deleting every old block, which is simpler and protects the old document
    if appending fails, but replaces block IDs and their discussions.
    """

    DIFF = "diff"
    REPLACE = "replace"


class _BlockSyncStage(Enum):
    """Identify the operation reached by a block synchronization."""

    PREPARE = "prepare files"
    APPEND = "append blocks"
    DELETE = "delete blocks"


@beartype
@dataclass(frozen=True, kw_only=True, slots=True)
class _BlockSyncPlan:
    """Blocks and ordering required for one synchronization."""

    blocks_to_delete: Sequence[Block]
    blocks_to_upload: Sequence[Block]
    after: Block | None
    append_first: bool


class PageHasSubpagesError(Exception):
    """Raised when a page has subpages, which is not supported."""


class PageHasDatabasesError(Exception):
    """Raised when a page has databases, which is not supported."""


class DiscussionsExistError(Exception):
    """Raised when blocks to delete have discussions and
    cancel_on_discussion
    is True.
    """


class PageNotFoundError(Exception):
    """Raised when no page with the given ID exists."""


class PageTitleAmbiguousError(Exception):
    """Raised when multiple sibling pages match a requested title."""


@beartype
class CloudflareWAFBlockError(Exception):
    """Raised when a request is blocked by the Cloudflare WAF before
    reaching Notion.

    To reproduce: include ``/etc/hosts`` in a document and upload it.
    """

    def __init__(self) -> None:
        """Initialize with a diagnostic message."""
        super().__init__(
            "Request blocked by Cloudflare WAF before reaching Notion API. "
            "Common triggers: path traversal, SQL keywords, XSS patterns, "
            "JNDI strings. The Notion API did not receive this request."
        )


@beartype
def _is_waf_block(*, exc: HTTPResponseError) -> bool:
    """Whether an HTTP error is a Cloudflare WAF block rather than a
    genuine Notion API error.

    Notion's API (including the file-upload endpoint) sits behind
    Cloudflare. When the WAF rejects a request it returns a 403 whose body
    is an HTML block page, not the JSON error Notion would return. We sniff
    the content type to tell the two apart: a non-JSON 403 means the
    request never reached Notion. Without this check a future maintainer
    cannot tell why a 403 is special-cased, and may remove it.
    """
    content_type: object = exc.headers.get(key="content-type", default="")
    return (
        exc.status == HTTPStatus.FORBIDDEN
        and isinstance(content_type, str)
        and content_type.startswith("text/html")
    )


@beartype
def _upload_file(
    *,
    session: Session,
    file_stream: BinaryIO,
    file_name: str,
) -> UploadedFile:
    """Upload a file to Notion, surfacing the response body on failure.

    A failed upload raises an ``HTTPResponseError`` whose ``body`` is
    normally dropped from the traceback, leaving only an opaque
    ``status: 403``. The real cause lives in that body, so we log it (along
    with the filename) before re-raising.

    The WAF case is called out explicitly: a non-JSON 403 is a Cloudflare
    block page, not a Notion API error, and is typically triggered by
    literal SQL or script text in the uploaded bytes -- for example an SVG
    whose ``<text>`` contains ``CREATE TABLE ...``. Rasterizing such a
    diagram to PNG avoids the signature.
    """
    try:
        uploaded_file = session.upload(file=file_stream, file_name=file_name)
        _ = uploaded_file.wait_until_uploaded()
    except HTTPResponseError as exc:
        body = exc.body[:_MAX_LOGGED_BODY_CHARS]
        if _is_waf_block(exc=exc):
            cf_ray: object = exc.headers.get(key="cf-ray", default="unknown")
            _LOGGER.exception(
                "Notion upload of '%s' was blocked by the Cloudflare WAF "
                "(HTTP %s, Cloudflare Ray ID: %s). The file never reached "
                "Notion. This is typically triggered by literal SQL or "
                "script text in the uploaded bytes -- for example an SVG "
                "whose <text> contains 'CREATE TABLE ...'. Rasterize such "
                "diagrams to PNG to avoid the signature. Response body:\n%s",
                file_name,
                exc.status,
                cf_ray,
                body,
            )
            raise CloudflareWAFBlockError from exc
        _LOGGER.exception(
            "Notion upload of '%s' failed: HTTP %s. Response body:\n%s",
            file_name,
            exc.status,
            body,
        )
        raise
    return uploaded_file


def is_json_array(value: object, /) -> TypeGuard[list[object]]:
    """Check that a decoded JSON value is an array."""
    return isinstance(value, list)


@beartype
def _block_without_children(
    *,
    block: ParentBlock,
) -> ParentBlock:
    """Return a copy of a block without children."""
    serialized_block = block.obj_ref.serialize_for_api()
    if block.has_children:
        block_type = serialized_block["type"]
        assert isinstance(block_type, str)
        block_fields = serialized_block[block_type]
        assert isinstance(block_fields, dict)
        _ = block_fields.pop("children", None)

    # Delete the ID, else the block will have the children from Notion.
    if "id" in serialized_block:
        del serialized_block["id"]

    block_without_children = Block.wrap_obj_ref(
        UnoObjAPIBlock.model_validate(obj=serialized_block)
    )
    assert isinstance(block_without_children, ParentBlock)
    assert len(block_without_children.blocks) == 0
    return block_without_children


@beartype
def _block_with_replaced_children(
    *,
    block: ParentBlock,
    children: Sequence[Block],
) -> ParentBlock:
    """Return a copy of a block with its children replaced.

    Rebuilding via serialization (rather than ``append``) supports blocks
    whose ``append`` is restricted, such as Tabs, Columns and Table.
    """
    serialized_block = block.obj_ref.serialize_for_api()
    block_type = block.obj_ref.type
    assert block_type is not None
    block_fields = serialized_block[block_type]
    assert isinstance(block_fields, dict)
    block_fields["children"] = [
        serialize_block_with_children(block=child) for child in children
    ]

    rebuilt_block = Block.wrap_obj_ref(
        UnoObjAPIBlock.model_validate(obj=serialized_block)
    )
    assert isinstance(rebuilt_block, ParentBlock)
    return rebuilt_block


@beartype
def _calculate_file_sha(
    *,
    file_path: Path,
) -> str:
    """Calculate SHA-256 hash of a file."""
    sha256_hash = hashlib.sha256()
    with file_path.open(mode="rb") as f:
        for chunk in iter(lambda: f.read(4096), b""):
            sha256_hash.update(chunk)
    return sha256_hash.hexdigest()


@beartype
@cache
def _calculate_file_sha_from_url(
    *,
    file_url: str,
) -> str:
    """Calculate SHA-256 hash of a file from a URL."""
    sha256_hash = hashlib.sha256()
    with requests.get(url=file_url, stream=True, timeout=10) as response:
        response.raise_for_status()
        chunks: Iterable[object] = response.iter_content(chunk_size=4096)
        for chunk in chunks:
            assert isinstance(chunk, bytes)
            if bool(chunk):
                sha256_hash.update(chunk)
    return sha256_hash.hexdigest()


@beartype
def _files_match(
    *,
    existing_file_url: str,
    local_file_path: Path,
) -> bool:
    """
    Check if an existing file matches a local file by comparing SHA-256
    hashes.
    """
    existing_file_sha = _calculate_file_sha_from_url(
        file_url=existing_file_url
    )
    local_file_sha = _calculate_file_sha(file_path=local_file_path)
    return existing_file_sha == local_file_sha


@beartype
def _local_html_path(*, block: UnoEmbed) -> Path | None:
    """Read the local artifact reference stored in builder JSON."""
    url = block.url
    if url is not None and url.startswith(LOCAL_HTML_URI_PREFIX):
        return _file_uri_to_path(uri=url)
    return None


@beartype
def _uploaded_html_matches(*, block: UnoEmbed, path: Path) -> bool:
    """Compare a Notion-hosted embed with the source artifact."""
    url = block.url
    return (
        url is not None
        and url.startswith(
            "https://prod-files-secure.s3.us-west-2.amazonaws.com/"
        )
        and _files_match(existing_file_url=url, local_file_path=path)
    )


@beartype
def _find_matching_prefix_and_suffix_lengths(
    *,
    existing_blocks: Sequence[Block],
    local_blocks: Sequence[Block],
) -> _MatchLengths:
    """Find the lengths of matching prefix and suffix between block lists.

    Returns matching lengths where:
    - `prefix`: number of matching blocks from the start
    - `suffix`: number of matching blocks from the end (not overlapping
      with prefix)
    """
    min_len = min(len(existing_blocks), len(local_blocks))

    prefix_len = 0
    for i in range(min_len):
        if _is_existing_equivalent(
            existing_page_block=existing_blocks[i],
            local_block=local_blocks[i],
        ):
            prefix_len += 1
        else:
            break

    suffix_len = 0
    for i in range(1, min_len - prefix_len + 1):
        if _is_existing_equivalent(
            existing_page_block=existing_blocks[-i],
            local_block=local_blocks[-i],
        ):
            suffix_len += 1
        else:
            break

    return _MatchLengths(prefix=prefix_len, suffix=suffix_len)


@beartype
def _is_existing_equivalent(
    *,
    existing_page_block: Block,
    local_block: Block,
) -> bool:
    """Check if a local block is equivalent to an existing page block."""
    if type(existing_page_block) is not type(local_block):
        return False

    if isinstance(local_block, UnoEmbed):
        path = _local_html_path(block=local_block)
        if path is not None:
            assert isinstance(existing_page_block, UnoEmbed)
            return _uploaded_html_matches(block=existing_page_block, path=path)

    if isinstance(local_block, _FILE_BLOCK_TYPES):
        parsed = urlparse(url=local_block.url)
        if parsed.scheme == "file":
            assert isinstance(existing_page_block, _FILE_BLOCK_TYPES)
            local_file_path = _file_uri_to_path(uri=local_block.url)
            local_name: str | None
            if isinstance(local_block, UnoFile):
                local_name = (
                    local_block.name
                    if local_block.name != ""
                    else local_file_path.name
                )
            else:
                local_name = local_block.file_info.name

            return (
                isinstance(existing_page_block.file_info, NotionFile)
                and existing_page_block.file_info.name == local_name
                and existing_page_block.file_info.caption
                == local_block.file_info.caption
                and _files_match(
                    existing_file_url=existing_page_block.file_info.url,
                    local_file_path=local_file_path,
                )
            )
    elif isinstance(existing_page_block, ParentBlock):
        assert isinstance(local_block, ParentBlock)
        existing_page_block_without_children = _block_without_children(
            block=existing_page_block,
        )

        local_block_without_children = _block_without_children(
            block=local_block,
        )

        if (
            existing_page_block_without_children
            != local_block_without_children
        ) or (len(existing_page_block.blocks) != len(local_block.blocks)):
            return False

        return all(
            _is_existing_equivalent(
                existing_page_block=existing_child_block,
                local_block=local_child_block,
            )
            for (existing_child_block, local_child_block) in zip(
                existing_page_block.blocks,
                local_block.blocks,
                strict=False,
            )
        )

    return existing_page_block == local_block


@beartype
def _get_uploaded_cover(
    *,
    page: Page,
    cover: Path,
    session: Session,
) -> UploadedFile | None:
    """
    Get uploaded cover file, or None if it matches the existing
    cover.
    """
    if (
        page.cover is not None
        and isinstance(page.cover, NotionFile)
        and _files_match(
            existing_file_url=page.cover.url, local_file_path=cover
        )
    ):
        _LOGGER.info("Cover image unchanged, skipping upload")
        return None

    _LOGGER.info("Uploading cover image '%s'", cover.name)
    with cover.open(mode="rb") as file_stream:
        uploaded_cover = _upload_file(
            session=session,
            file_stream=file_stream,
            file_name=cover.name,
        )

    _LOGGER.info("Cover image uploaded")
    return uploaded_cover


@beartype
def _upload_block_file(*, path: Path, session: Session) -> UploadedFile:
    """Upload the source file of a block."""
    _LOGGER.info("Uploading file '%s'", path.name)
    with path.open(mode="rb") as file_stream:
        uploaded_file = _upload_file(
            session=session, file_stream=file_stream, file_name=path.name
        )
    _LOGGER.info("File '%s' uploaded", path.name)
    return uploaded_file


@beartype
def _block_with_uploaded_file(*, block: Block, session: Session) -> Block:
    """Replace a file block with an uploaded file block."""
    if isinstance(block, _FILE_BLOCK_TYPES):
        parsed = urlparse(url=block.url)
        if parsed.scheme == "file":
            file_path = _file_uri_to_path(uri=block.url)
            uploaded_file = _upload_block_file(path=file_path, session=session)

            if isinstance(block, UnoFile):
                block = UnoFile(
                    file=uploaded_file,
                    name=(block.name if block.name != "" else file_path.name),
                    caption=block.caption,
                )
            else:
                block = block.__class__(
                    file=uploaded_file,
                    caption=block.caption,
                )

    elif isinstance(block, UnoEmbed):
        path = _local_html_path(block=block)
        if path is not None:
            return UnoEmbed(url=_upload_block_file(path=path, session=session))

    elif isinstance(block, ParentBlock) and block.has_children:
        new_child_blocks = [
            _block_with_uploaded_file(block=child_block, session=session)
            for child_block in block.blocks
        ]
        block = _block_with_replaced_children(
            block=block, children=new_child_blocks
        )

    return block


@beartype
def _diff_sync_plan(
    *,
    existing_blocks: Sequence[Block],
    local_blocks: Sequence[Block],
) -> _BlockSyncPlan:
    """Plan an incremental synchronization of changed blocks."""
    _LOGGER.info(
        "Comparing %d existing blocks with %d local blocks",
        len(existing_blocks),
        len(local_blocks),
    )
    match_lengths = _find_matching_prefix_and_suffix_lengths(
        existing_blocks=existing_blocks,
        local_blocks=local_blocks,
    )
    prefix_len = match_lengths.prefix
    suffix_len = match_lengths.suffix

    # Can't use suffix matching without a prefix because the Notion API
    # has no way to insert before the first block.
    if prefix_len == 0:
        suffix_len = 0

    existing_end = len(existing_blocks) - suffix_len
    local_end = len(local_blocks) - suffix_len
    blocks_to_delete = existing_blocks[prefix_len:existing_end]
    blocks_to_upload = local_blocks[prefix_len:local_end]
    _LOGGER.info(
        "%d prefix and %d suffix blocks match, %d to delete, %d to upload",
        prefix_len,
        suffix_len,
        len(blocks_to_delete),
        len(blocks_to_upload),
    )
    return _BlockSyncPlan(
        blocks_to_delete=blocks_to_delete,
        blocks_to_upload=blocks_to_upload,
        after=existing_blocks[prefix_len - 1] if prefix_len > 0 else None,
        append_first=False,
    )


@beartype
def _replace_sync_plan(
    *,
    existing_blocks: Sequence[Block],
    local_blocks: Sequence[Block],
) -> _BlockSyncPlan:
    """Plan a complete append-then-delete replacement."""
    _LOGGER.info(
        "Replacing %d existing blocks with %d local blocks",
        len(existing_blocks),
        len(local_blocks),
    )
    return _BlockSyncPlan(
        blocks_to_delete=existing_blocks,
        blocks_to_upload=local_blocks,
        after=None,
        append_first=True,
    )


@beartype
def _delete_blocks(*, blocks: Sequence[Block]) -> None:
    """Delete blocks from Notion."""
    for block_index, existing_page_block in enumerate(iterable=blocks):
        _LOGGER.info(
            "Deleting block %d/%d",
            block_index + 1,
            len(blocks),
        )
        _ = existing_page_block.delete()


@beartype
def _append_blocks(
    *,
    page: Page,
    blocks: Sequence[Block],
    after: Block | None,
) -> None:
    """Append blocks to a page, optionally after an existing block."""
    if len(blocks) == 0:
        return

    _LOGGER.info("Appending %d blocks to page", len(blocks))
    try:
        _ = page.append(blocks=blocks, after=after)
    except HTTPResponseError as exc:
        if not _is_waf_block(exc=exc):
            raise
        raise CloudflareWAFBlockError from exc


@beartype
def _check_discussions(
    *,
    blocks_to_delete: Sequence[Block],
    title: str,
    cancel_on_discussion: bool,
) -> None:
    """Cancel when deletions would discard discussions, if requested."""
    blocks_with_discussions = [
        block for block in blocks_to_delete if len(block.discussions) > 0
    ]
    if not cancel_on_discussion or len(blocks_with_discussions) == 0:
        return

    total_discussions = sum(
        len(block.discussions) for block in blocks_with_discussions
    )
    error_message = (
        f"Page '{title}' has {len(blocks_with_discussions)} "
        f"block(s) to delete with {total_discussions} discussion "
        "thread(s). Upload cancelled."
    )
    raise DiscussionsExistError(error_message)


@beartype
def _sync_blocks(
    *,
    session: Session,
    page: Page,
    existing_blocks: Sequence[Block],
    local_blocks: Sequence[Block],
    title: str,
    cancel_on_discussion: bool,
    strategy: UploadStrategy,
) -> None:
    """Synchronize local blocks to a page using the selected strategy."""
    plan = (
        _diff_sync_plan(
            existing_blocks=existing_blocks,
            local_blocks=local_blocks,
        )
        if strategy is UploadStrategy.DIFF
        else _replace_sync_plan(
            existing_blocks=existing_blocks,
            local_blocks=local_blocks,
        )
    )
    _check_discussions(
        blocks_to_delete=plan.blocks_to_delete,
        title=title,
        cancel_on_discussion=cancel_on_discussion,
    )

    # Publishing is not atomic. Prepare every file before mutating the live
    # page so a failed upload leaves its old content untouched.
    stage = _BlockSyncStage.PREPARE
    try:
        _LOGGER.info(
            "Preparing %d blocks for upload", len(plan.blocks_to_upload)
        )
        prepared_blocks = [
            _block_with_uploaded_file(block=block, session=session)
            for block in plan.blocks_to_upload
        ]
        mutations = (
            (_BlockSyncStage.APPEND, _BlockSyncStage.DELETE)
            if plan.append_first
            else (_BlockSyncStage.DELETE, _BlockSyncStage.APPEND)
        )
        for stage in mutations:
            if stage is _BlockSyncStage.APPEND:
                _append_blocks(
                    page=page, blocks=prepared_blocks, after=plan.after
                )
            else:
                _delete_blocks(blocks=plan.blocks_to_delete)
    except Exception as exc:
        exc.add_note(
            f"Notion {strategy.value} sync failed during: {stage.value}"
        )
        raise


@beartype
def _set_page_appearance(
    *,
    session: Session,
    page: Page,
    page_id: str | None,
    title: str,
    icon: str | None,
    cover_path: Path | None,
    cover_url: str | None,
) -> None:
    """Set a page's title, icon and cover.

    Omitted icon and cover values and unchanged covers are left untouched
    rather than cleared.
    """
    prepared_cover: UploadedFile | ExternalFile | None
    if cover_path is not None:
        prepared_cover = _get_uploaded_cover(
            page=page, cover=cover_path, session=session
        )
    elif cover_url is not None and cover_url != "":
        prepared_cover = ExternalFile(url=cover_url)
    else:
        prepared_cover = None

    if page_id is not None:
        _LOGGER.info("Setting page title to '%s'", title)
        page.title = title
    if icon is not None and icon != "":
        _LOGGER.info("Setting page icon to '%s'", icon)
        page.icon = Emoji(emoji=icon)
    if prepared_cover is not None:
        _LOGGER.info("Setting page cover")
        page.cover = prepared_cover


@beartype
def upload_to_notion(
    *,
    session: Session,
    blocks: Sequence[Block],
    page_id: str | None,
    parent_page_id: str | None,
    parent_database_id: str | None,
    title: str,
    icon: str | None,
    cover_path: Path | None,
    cover_url: str | None,
    cancel_on_discussion: bool,
    strategy: UploadStrategy,
    allow_subpages: bool,
) -> Page:
    """Upload documentation to Notion.

    Args:
        session: The authenticated Notion session.
        blocks: The blocks to publish.
        page_id: The existing page to update directly.
        parent_page_id: The parent page to search or create under.
        parent_database_id: The parent data source when a parent page is
            not provided.
        title: The page title used for lookup or creation.
        icon: The page icon, if supplied.
        cover_path: A local cover image to upload.
        cover_url: A remote cover image URL.
        cancel_on_discussion: Whether discussions prevent deletion of
            affected blocks.
        strategy: The strategy for updating the page blocks.
        allow_subpages: Whether to update a page containing subpages or
            databases.

    Returns:
        The Notion page that was created or updated.

    Raises:
        PageNotFoundError: If page_id is given and no page with that ID
            exists or the page is not accessible.
        PageTitleAmbiguousError: If multiple sibling pages match title.
        PageHasSubpagesError: If the page has subpages.
        PageHasDatabasesError: If the page has databases.
        DiscussionsExistError: If blocks to delete have discussions and
            cancel_on_discussion is True.
        CloudflareWAFBlockError: If a file upload or the append request is
            blocked by the Cloudflare WAF before reaching Notion.
        HTTPResponseError: If a file upload or the append request fails
            with a non-WAF error response.
    """
    if page_id is not None:
        _LOGGER.info("Fetching page '%s'", page_id)
        try:
            page = session.get_page(page_ref=page_id)
        except UnknownPageError as exc:
            msg = (
                f"No page found with ID '{page_id}'. "
                "It may not exist, or it may not be shared with the "
                "integration."
            )
            raise PageNotFoundError(msg) from exc
    else:
        parent: Page | DataSource
        if parent_page_id is not None and parent_page_id != "":
            _LOGGER.info("Fetching parent page '%s'", parent_page_id)
            parent = session.get_page(page_ref=parent_page_id)
            subpages = parent.subpages
        else:
            assert parent_database_id is not None
            _LOGGER.info("Fetching parent database '%s'", parent_database_id)
            parent = session.get_ds(ds_ref=parent_database_id)
            subpages = parent.get_all_pages().to_pages()

        pages_matching_title = [
            child_page for child_page in subpages if child_page.title == title
        ]

        if len(pages_matching_title) > 1:
            msg = (
                f"Found {len(pages_matching_title)} pages matching title "
                f"'{title}'. Use --page-id to select the page to update."
            )
            raise PageTitleAmbiguousError(msg)

        if len(pages_matching_title) > 0:
            (page,) = pages_matching_title
            _LOGGER.info("Found existing page '%s'", title)
        else:
            _LOGGER.info("Creating new page '%s'", title)
            page = session.create_page(parent=parent, title=title)

    if not allow_subpages:
        if len(page.subpages) > 0:
            raise PageHasSubpagesError

        if len(page.sub_dss) > 0:
            raise PageHasDatabasesError

    _LOGGER.info("Syncing page blocks using the '%s' strategy", strategy.value)
    _sync_blocks(
        session=session,
        page=page,
        existing_blocks=(
            [
                block
                for block in page.blocks
                if not isinstance(block, (ChildPage, ChildDatabase))
            ]
            if allow_subpages
            else page.blocks
        ),
        local_blocks=blocks,
        title=title,
        cancel_on_discussion=cancel_on_discussion,
        strategy=strategy,
    )
    _set_page_appearance(
        session=session,
        page=page,
        page_id=page_id,
        title=title,
        icon=icon,
        cover_path=cover_path,
        cover_url=cover_url,
    )
    return page

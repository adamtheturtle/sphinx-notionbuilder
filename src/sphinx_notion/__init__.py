"""Sphinx Notion Builder."""

import datetime as dt
import json
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import singledispatch
from importlib.metadata import version
from pathlib import Path
from typing import (
    ClassVar,
    Literal,
    Protocol,
    Self,
    TypeGuard,
    override,
    runtime_checkable,
)
from uuid import UUID

import bs4
import ultimate_notion.blocks as uno_blocks
from atsphinx.audioplayer.nodes import audio as audio_node
from beartype import beartype
from beartype.door import TypeHint
from docutils import nodes
from docutils.nodes import NodeVisitor
from docutils.parsers.rst import directives as rst_directives
from docutils.parsers.rst.states import Inliner
from sphinx import addnodes
from sphinx.application import Sphinx
from sphinx.builders.text import TextBuilder
from sphinx.config import Config
from sphinx.environment import BuildEnvironment
from sphinx.errors import SphinxError
from sphinx.ext.autosummary import autosummary_table
from sphinx.util import docutils as sphinx_docutils
from sphinx.util import logging as sphinx_logging
from sphinx.util.typing import ExtensionMetadata
from sphinx.writers.html5 import HTML5Translator
from sphinx_iframes import iframe_node
from sphinx_immaterial.task_lists import checkbox_label

# This dependency does not publish typing metadata:
# https://github.com/useblocks/sphinx-simplepdf/issues/158
from sphinx_simplepdf.directives.pdfinclude import (  # pyright: ignore[reportMissingTypeStubs]
    PdfIncludeDirective,
)
from sphinx_toolbox.collapse import CollapseNode, CollapseSummaryNode
from sphinx_toolbox.rest_example import reSTExample

# This dependency does not publish typing metadata:
# https://github.com/mgaitan/sphinxcontrib-mermaid/issues/266
from sphinxcontrib.mermaid import (  # pyright: ignore[reportMissingTypeStubs]
    mermaid as mermaid_node,
)
from sphinxcontrib.video import video_node
from sphinxnotes.strike import strike_node
from ultimate_notion import Emoji, Session
from ultimate_notion.blocks import Audio as UnoAudio
from ultimate_notion.blocks import Block
from ultimate_notion.blocks import BulletedItem as UnoBulletedItem
from ultimate_notion.blocks import Callout as UnoCallout
from ultimate_notion.blocks import Code as UnoCode
from ultimate_notion.blocks import Divider as UnoDivider
from ultimate_notion.blocks import Embed as UnoEmbed
from ultimate_notion.blocks import Equation as UnoEquation
from ultimate_notion.blocks import File as UnoFile
from ultimate_notion.blocks import (
    Heading1 as UnoHeading1,
)
from ultimate_notion.blocks import (
    Heading2 as UnoHeading2,
)
from ultimate_notion.blocks import (
    Heading3 as UnoHeading3,
)
from ultimate_notion.blocks import (
    Heading4 as UnoHeading4,
)
from ultimate_notion.blocks import Image as UnoImage
from ultimate_notion.blocks import LinkToPage as UnoLinkToPage
from ultimate_notion.blocks import NumberedItem as UnoNumberedItem
from ultimate_notion.blocks import (
    Paragraph as UnoParagraph,
)
from ultimate_notion.blocks import (
    Quote as UnoQuote,
)
from ultimate_notion.blocks import Table as UnoTable
from ultimate_notion.blocks import (
    TableOfContents as UnoTableOfContents,
)
from ultimate_notion.blocks import Tabs as UnoTabs
from ultimate_notion.blocks import ToDoItem as UnoToDoItem
from ultimate_notion.blocks import (
    ToggleItem as UnoToggleItem,
)
from ultimate_notion.blocks import Video as UnoVideo
from ultimate_notion.file import ExternalFile
from ultimate_notion.obj_api.blocks import Block as UnoObjAPIBlock
from ultimate_notion.obj_api.blocks import LinkToPage as ObjLinkToPage
from ultimate_notion.obj_api.core import ObjectRef, UserRef
from ultimate_notion.obj_api.enums import BGColor, CodeLang, Color
from ultimate_notion.obj_api.objects import (
    Annotations,
    DateRange,
    MentionDatabase,
    MentionDate,
    MentionPage,
    MentionUser,
    PageRef,
)
from ultimate_notion.rich_text import Text, math, text
from ultimate_notion.utils import serialize_block_with_children

from sphinx_notion._upload import (
    LOCAL_HTML_URI_PREFIX,
    NotificationMode,
    UploadStrategy,
    is_json_array,
    upload_to_notion,
)

_LOGGER = sphinx_logging.getLogger(name=__name__)

_SPHINX_CONTROL_METADATA = frozenset(
    {"nocomments", "no-search", "nosearch", "orphan", "tocdepth"}
)


@beartype
def _get_text_color_mapping() -> dict[str, Color]:
    """Get the mapping from CSS classes to Notion colors."""
    return {
        "text-red": Color.RED,
        "text-blue": Color.BLUE,
        "text-green": Color.GREEN,
        "text-yellow": Color.YELLOW,
        "text-orange": Color.ORANGE,
        "text-purple": Color.PURPLE,
        "text-pink": Color.PINK,
        "text-brown": Color.BROWN,
        "text-gray": Color.GRAY,
        "text-grey": Color.GRAY,
    }


@beartype
def _get_background_color_classes() -> set[str]:
    """Get the set of supported background color classes."""
    return {
        "bg-red",
        "bg-blue",
        "bg-green",
        "bg-yellow",
        "bg-orange",
        "bg-purple",
        "bg-pink",
        "bg-brown",
        "bg-gray",
        "bg-grey",
    }


@beartype
def _color_from_css_classes(*, classes: Sequence[str]) -> Color | None:
    """Extract Notion color from CSS classes.

    Classes created by ``sphinxcontrib-text-styles``.
    """
    color_mapping = _get_text_color_mapping()

    for css_class in classes:
        if css_class in color_mapping:
            return color_mapping[css_class]

    return None


@beartype
def _background_color_from_css_classes(
    *, classes: Sequence[str]
) -> BGColor | None:
    """Extract Notion background color from CSS classes.

    Classes created by ``sphinxcontrib-text-styles``.
    """
    bg_color_mapping: dict[str, BGColor] = {
        "bg-red": BGColor.RED,
        "bg-blue": BGColor.BLUE,
        "bg-green": BGColor.GREEN,
        "bg-yellow": BGColor.YELLOW,
        "bg-orange": BGColor.ORANGE,
        "bg-purple": BGColor.PURPLE,
        "bg-pink": BGColor.PINK,
        "bg-brown": BGColor.BROWN,
        "bg-gray": BGColor.GRAY,
        "bg-grey": BGColor.GRAY,
    }

    for css_class in classes:
        if css_class in bg_color_mapping:
            return bg_color_mapping[css_class]

    return None


@beartype
class _PdfNode(nodes.raw):  # pylint: disable=too-many-ancestors
    """Custom PDF node for Notion PDF blocks."""


def _is_string_list(value: object, /) -> TypeGuard[list[str]]:
    """Check the style classes supplied by a document node."""
    return TypeHint(hint=list[str]).is_bearable(obj=value)


@beartype
def _string_attribute(*, node: nodes.Element, name: str) -> str:
    """Return a string-valued document node attribute."""
    value: object = node.attributes[name]
    assert isinstance(value, str)
    return value


@beartype
def _build_environment(*, node: nodes.Element) -> BuildEnvironment:
    """Return the Sphinx environment attached to a document node."""
    assert node.document is not None
    settings: Mapping[str, object] = vars(node.document.settings)
    environment = settings["env"]
    assert isinstance(environment, BuildEnvironment)
    return environment


@beartype
@dataclass(frozen=True, kw_only=True, slots=True)
class _VideoSource:
    """A source declared on a video extension node."""

    location: str
    media_type: str
    is_remote: bool

    @staticmethod
    def _has_expected_shape(
        value: object, /
    ) -> TypeGuard[list[tuple[str, str, bool]]]:
        """Return whether a value is a list of video source triples."""
        return TypeHint(hint=list[tuple[str, str, bool]]).is_bearable(
            obj=value
        )

    @classmethod
    def from_node(cls, *, node: video_node) -> Self:
        """Create a source from the primary source on the node."""
        sources: object = node.attributes["sources"]
        assert cls._has_expected_shape(sources)
        location, media_type, is_remote = sources[0]
        return cls(
            location=location,
            media_type=media_type,
            is_remote=is_remote,
        )


@beartype
class _NotionPdfIncludeDirective(PdfIncludeDirective):
    """PDF include directive that creates Notion PDF blocks."""

    @override
    def run(self) -> list[nodes.raw]:
        """Create a Notion PDF block."""
        (pdf_file,) = self.arguments
        node = _PdfNode()
        node.attributes["uri"] = pdf_file
        return [node]


@beartype
class _FileNode(nodes.Element):
    """Custom node for Notion File blocks."""


@beartype
class _HtmlEmbedNode(nodes.Element):
    """Local HTML artifact to embed in Notion."""


@beartype
class _LinkToPageNode(nodes.Element):
    """Custom node for Notion link-to-page blocks."""


@beartype
class _MentionUserNode(nodes.Inline, nodes.TextElement):
    """Custom node for Notion user mentions."""


@beartype
class _MentionPageNode(nodes.Inline, nodes.TextElement):
    """Custom node for Notion page mentions."""


@beartype
class _MentionDatabaseNode(nodes.Inline, nodes.TextElement):
    """Custom node for Notion database mentions."""


@beartype
class _MentionDateNode(nodes.Inline, nodes.TextElement):
    """Custom node for Notion date mentions."""


@beartype
class _NotionLinkToPageDirective(sphinx_docutils.SphinxDirective):
    """Link-to-page directive that creates Notion link-to-page blocks."""

    required_arguments = 1

    @override
    def run(self) -> list[nodes.Element]:
        """Create a Notion link-to-page block."""
        (page_id,) = self.arguments
        page_uuid = UUID(hex=page_id)

        if isinstance(self.env.app.builder, NotionBuilder):
            node = _LinkToPageNode()
            node.attributes["page_id"] = page_uuid
            return [node]

        notion_url = f"https://www.notion.so/{page_id}"
        reference = nodes.reference(refuri=notion_url, text=notion_url)
        paragraph = nodes.paragraph()
        paragraph += reference
        return [paragraph]


@beartype
class _NotionFileDirective(sphinx_docutils.SphinxDirective):
    """File directive that creates Notion File blocks."""

    required_arguments = 1
    option_spec: ClassVar = {
        "name": rst_directives.unchanged,
        "caption": rst_directives.unchanged,
    }

    @override
    def run(self) -> list[nodes.Element]:
        """Create a Notion File block."""
        (file_url,) = self.arguments

        if isinstance(self.env.app.builder, NotionBuilder):
            node = _FileNode()
            node.attributes["uri"] = file_url
            node.attributes["name"] = self.options.get("name")
            node.attributes["caption"] = self.options.get("caption")
            return [node]

        reference = nodes.reference(refuri=file_url, text=file_url)
        paragraph = nodes.paragraph()
        paragraph += reference
        return [paragraph]


@beartype
class _NotionHtmlDirective(sphinx_docutils.SphinxDirective):
    """Embed a local HTML file in Notion or link to a copy in HTML
    output.
    """

    required_arguments = 1
    final_argument_whitespace = True

    @override
    def run(self) -> list[nodes.Element]:
        """Resolve the source artifact and record it as a Sphinx
        dependency.
        """
        (filename,) = self.arguments
        if "://" in filename or Path(filename).suffix.lower() not in {
            ".html",
            ".htm",
        }:
            msg = (
                f"{self.get_location()} notion-html requires a local "
                f".html or .htm file, got {filename!r}"
            )
            raise SphinxError(msg)

        relative_path, absolute_path = self.env.relfn2path(filename=filename)
        path = Path(absolute_path)
        if not path.is_file():
            msg = f"{self.get_location()} notion-html file not found: {path}"
            raise SphinxError(msg)

        if isinstance(self.env.app.builder, NotionBuilder):
            self.env.note_dependency(filename=relative_path)
            node = _HtmlEmbedNode()
            node.attributes["uri"] = (
                LOCAL_HTML_URI_PREFIX + path.as_uri().removeprefix("file:")
            )
            return [node]

        reference = addnodes.download_reference(
            text=path.name, reftarget=filename
        )
        paragraph = nodes.paragraph()
        paragraph += reference
        return [paragraph]


type _RoleKeywordArgument = dict[str, object] | Sequence[str] | None
type _RoleArgument = str | int | Inliner | _RoleKeywordArgument


@beartype
def _role_text_content(role_args: tuple[_RoleArgument, ...]) -> str:
    """Extract text content from parser role callback arguments."""
    text_content = role_args[2]
    assert isinstance(text_content, str)
    return text_content


@beartype
def _notion_mention_user_role(  # noqa: NTR001
    *role_args: _RoleArgument,
    **role_kwargs: _RoleKeywordArgument,
) -> tuple[list[nodes.Node], list[nodes.system_message]]:
    """Create a Notion user mention role."""
    del role_kwargs
    text_content = _role_text_content(role_args=role_args)
    user_uuid = UUID(hex=text_content)
    node = _MentionUserNode()
    node.attributes["user_id"] = user_uuid
    node += nodes.Text(data=f"@{text_content}")
    return [node], []


@beartype
def _notion_mention_page_role(  # noqa: NTR001
    *role_args: _RoleArgument,
    **role_kwargs: _RoleKeywordArgument,
) -> tuple[list[nodes.Node], list[nodes.system_message]]:
    """Create a Notion page mention role."""
    del role_kwargs
    text_content = _role_text_content(role_args=role_args)
    page_uuid = UUID(hex=text_content)
    node = _MentionPageNode()
    node.attributes["page_id"] = page_uuid
    node += nodes.Text(data=text_content)
    return [node], []


@beartype
def _notion_mention_database_role(  # noqa: NTR001
    *role_args: _RoleArgument,
    **role_kwargs: _RoleKeywordArgument,
) -> tuple[list[nodes.Node], list[nodes.system_message]]:
    """Create a Notion database mention role."""
    del role_kwargs
    text_content = _role_text_content(role_args=role_args)
    database_uuid = UUID(hex=text_content)
    node = _MentionDatabaseNode()
    node.attributes["database_id"] = database_uuid
    node += nodes.Text(data=text_content)
    return [node], []


@beartype
def _notion_mention_date_role(  # noqa: NTR001
    *role_args: _RoleArgument,
    **role_kwargs: _RoleKeywordArgument,
) -> tuple[list[nodes.Node], list[nodes.system_message]]:
    """Create a Notion date mention role."""
    del role_kwargs
    text_content = _role_text_content(role_args=role_args)
    date_obj = dt.date.fromisoformat(text_content)
    node = _MentionDateNode()
    node.attributes["date"] = date_obj
    node += nodes.Text(data=text_content)
    return [node], []


@beartype
@dataclass(frozen=True, kw_only=True)
class _TableStructure:
    """Structure information extracted from a table node."""

    header_rows: list[nodes.row]
    body_rows: list[nodes.row]
    num_columns: int
    num_stub_columns: int


@singledispatch
@beartype
def _process_rich_text_node(node: nodes.Node) -> Text:
    """Create Notion rich text from a single ``docutils`` node.

    This is the base function for ``singledispatch``. Specific node types
    are handled by registered functions.
    """
    unsupported_child_type_msg = (
        f"Unsupported node type within text: {type(node).__name__} on line "
        f"{node.parent.line} in {node.parent.source}."
    )
    # We use ``TRY004`` here because we want to raise a
    # ``ValueError`` if the child type is unsupported, not a
    # ``TypeError`` as the user has not directly provided any type.
    raise ValueError(unsupported_child_type_msg)


@beartype
@_process_rich_text_node.register
def _(node: nodes.line) -> Text:
    """Process line nodes by creating rich text."""
    return _create_rich_text_from_children(node=node) + "\n"


@beartype
@_process_rich_text_node.register
def _(node: nodes.reference) -> Text:
    """Process reference nodes by creating linked text.

    External references have a ``refuri`` attribute and are rendered as
    links. Internal references (e.g., from ``autosummary`` to ``autodoc``
    targets) have a ``refid`` attribute instead and are rendered without
    links but preserving any child formatting (e.g., code from literal
    nodes), with a warning. Cross-references (e.g., from ``:doc:``) have
    ``internal=True`` and are rendered as plain text with a warning.
    """
    refid: object = node.attributes.get("refid")
    if isinstance(refid, str):
        assert node.document is not None
        target_node = node.document.ids.get(refid)
        if isinstance(target_node, nodes.citation):
            return text(text=node.astext())

    link_url: object = node.attributes.get("refuri")
    assert isinstance(link_url, (str, type(None)))
    if link_url is None:
        _LOGGER.warning(
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text.",
            type="ref",
            subtype="notion",
            location=node,
        )
        return _create_rich_text_from_children(node=node)

    if node.attributes.get("internal") is True:
        _LOGGER.warning(
            "Cross-references are not supported by the Notion builder. "
            "Rendering as plain text.",
            type="ref",
            subtype="notion",
            location=node,
        )
        return text(text=node.astext())

    link_text: object = node.attributes.get("name", link_url)
    assert isinstance(link_text, str)

    return text(
        text=link_text,
        href=link_url,
        bold=False,
        italic=False,
        code=False,
    )


@beartype
@_process_rich_text_node.register
def _(node: addnodes.download_reference) -> Text:
    """Process download reference nodes.

    External URLs are rendered as linked text.
    Local file references are rendered as plain text with a warning,
    since Notion does not support file:// URIs.
    """
    link_url: object = node.attributes.get("refuri")
    assert isinstance(link_url, (str, type(None)))
    if link_url is None:
        _LOGGER.warning(
            "Local file download references are not supported by the "
            "Notion builder. Rendering as plain text.",
            type="ref",
            subtype="notion",
            location=node,
        )
        return _create_rich_text_from_children(node=node)

    return text(
        text=node.astext(),
        href=link_url,
        bold=False,
        italic=False,
        code=False,
    )


@beartype
@_process_rich_text_node.register
def _(node: nodes.target) -> Text:
    """
    Process target nodes by returning empty text (targets are
    skipped).
    """
    del node  # Target nodes are skipped
    return Text.from_plain_text(text="")


@beartype
@_process_rich_text_node.register
def _(node: addnodes.index) -> Text:
    """Process index nodes within rich text by returning empty text.

    Index nodes appear as children of glossary term nodes but don't
    produce visible output.
    """
    del node
    return Text.from_plain_text(text="")


@beartype
@_process_rich_text_node.register
def _(node: nodes.title_reference) -> Text:
    """Process title reference nodes by creating italic text.

    We match the behavior of the HTML builder here.
    If you render ``A `B``` in HTML, it will render as ``A <i>B</i>``.
    """
    return text(text=node.astext(), italic=True)


@beartype
@_process_rich_text_node.register
def _(node: nodes.footnote_reference) -> Text:
    """Process footnote references as bracketed numbers."""
    return text(text=f"[{node.astext()}]")


@beartype
@_process_rich_text_node.register
def _(node: nodes.Text) -> Text:
    """Process Text nodes by creating plain text."""
    return text(text=node.astext())


@beartype
@_process_rich_text_node.register
def _(node: nodes.inline) -> Text:
    """Process inline nodes by creating styled text."""
    return _create_styled_text_from_node(node=node)


@beartype
@_process_rich_text_node.register
def _(node: nodes.subscript | nodes.superscript) -> Text:
    """Process vertically positioned text as plain rich text."""
    _LOGGER.warning(
        "%s text cannot be vertically positioned by the Notion builder. "
        "Rendering as plain text.",
        type(node).__name__.capitalize(),
        type="notion",
        subtype="unsupported_inline",
        location=node,
    )
    return _create_rich_text_from_children(node=node)


@beartype
@_process_rich_text_node.register
def _(node: nodes.strong) -> Text:
    """Process strong nodes by creating bold text."""
    return _create_styled_text_from_node(node=node)


@beartype
@_process_rich_text_node.register
def _(node: nodes.emphasis) -> Text:
    """Process emphasis nodes by creating italic text."""
    return _create_styled_text_from_node(node=node)


@beartype
@_process_rich_text_node.register
def _(node: nodes.literal) -> Text:
    """Process literal nodes by creating code text."""
    return _create_styled_text_from_node(node=node)


@beartype
@_process_rich_text_node.register
def _(node: strike_node) -> Text:
    """Process strike nodes by creating strikethrough text."""
    return _create_styled_text_from_node(node=node)


@beartype
@_process_rich_text_node.register
def _(node: nodes.paragraph) -> Text:
    """Process paragraph nodes by creating styled text."""
    return _create_styled_text_from_node(node=node)


@beartype
@_process_rich_text_node.register
def _(node: nodes.math) -> Text:
    """Process math nodes by creating math rich text."""
    return math(expression=node.astext())


@beartype
@_process_rich_text_node.register
def _(node: _MentionUserNode) -> Text:
    """Process mention user nodes by creating user mention rich text."""
    user_id: object = node.attributes["user_id"]
    assert isinstance(user_id, UUID)
    user_ref = UserRef(id=user_id)
    mention_obj = MentionUser.build_mention_from(
        user=user_ref,
        style=Annotations(),
    )
    return Text.wrap_obj_ref(obj_refs=[mention_obj])


@beartype
@_process_rich_text_node.register
def _(node: _MentionPageNode) -> Text:
    """Process mention page nodes by creating page mention rich text."""
    page_id: object = node.attributes["page_id"]
    assert isinstance(page_id, UUID)
    page_obj_ref = ObjectRef(id=page_id)
    mention_obj = MentionPage.build_mention_from(
        page=page_obj_ref,
        style=Annotations(),
    )
    return Text.wrap_obj_ref(obj_refs=[mention_obj])


@beartype
@_process_rich_text_node.register
def _(node: _MentionDatabaseNode) -> Text:
    """
    Process mention database nodes by creating database mention rich
    text.
    """
    database_id: object = node.attributes["database_id"]
    assert isinstance(database_id, UUID)
    database_obj_ref = ObjectRef(id=database_id)
    mention_obj = MentionDatabase.build_mention_from(
        db=database_obj_ref,
        style=Annotations(),
    )
    return Text.wrap_obj_ref(obj_refs=[mention_obj])


@beartype
@_process_rich_text_node.register
def _(node: _MentionDateNode) -> Text:
    """Process mention date nodes by creating date mention rich text."""
    parsed_date: object = node.attributes["date"]
    assert isinstance(parsed_date, dt.date)
    date_range = DateRange.build(dt_spec=parsed_date)

    mention_obj = MentionDate.build_mention_from(
        date_range=date_range,
        style=Annotations(),
    )
    return Text.wrap_obj_ref(obj_refs=[mention_obj])


@beartype
def _create_styled_text_from_node(*, node: nodes.Element) -> Text:
    """Create styled text from a node with CSS class support.

    This helper function handles the complex styling logic that was
    previously inline in the main function.
    """
    classes: object = node.attributes.get("classes", [])
    assert _is_string_list(classes)
    bg_color = _background_color_from_css_classes(classes=classes)
    text_color = _color_from_css_classes(classes=classes)

    color_mapping = _get_text_color_mapping()
    bg_color_classes = _get_background_color_classes()

    is_bold = isinstance(node, nodes.strong) or "text-bold" in classes
    is_italic = isinstance(node, nodes.emphasis) or "text-italic" in classes
    is_code = (
        isinstance(node, nodes.literal)
        or "text-mono" in classes
        or "kbd" in classes
        or "file" in classes
    )
    is_strikethrough = (
        isinstance(node, strike_node) or "text-strike" in classes
    )
    is_underline: bool = "text-underline" in classes

    supported_style_classes = {
        "text-bold",
        "text-italic",
        "text-mono",
        "text-strike",
        "text-underline",
        "kbd",
        "file",
        *color_mapping.keys(),
        *bg_color_classes,
    }
    # Semantic classes that don't affect Notion styling. Cross-reference
    # styling comes from literal nodes, while version status is already
    # represented by generated text and the containing callout.
    ignored_style_classes = {
        "added",
        "changed",
        "deprecated",
        "xref",
        "py",
        "py-obj",
        "download",
        "std",
        "std-confval",
        "std-envvar",
        "std-keyword",
        "std-numref",
        "std-option",
        "std-term",
        "std-token",
        "versionmodified",
    }
    unsupported_styles = [
        css_class
        for css_class in classes
        if css_class not in supported_style_classes
        and css_class not in ignored_style_classes
    ]

    if len(unsupported_styles) > 0:
        unsupported_style_msg = (
            "Unsupported text style classes: "
            f"{', '.join(unsupported_styles)}. "
            f"Text on line {node.parent.line} in {node.parent.source} will "
            "be rendered without styling."
        )
        _LOGGER.warning(unsupported_style_msg)

    color: BGColor | Color | None = (
        bg_color if bg_color is not None else text_color
    )
    return text(
        text=node.astext(),
        bold=is_bold,
        italic=is_italic,
        code=is_code,
        strikethrough=is_strikethrough,
        underline=is_underline,
        color=color,
    )


@beartype
def _create_rich_text_from_children(*, node: nodes.Element) -> Text:
    """Create Notion rich text from ``docutils`` node children.

    This uses ``ultimate-notion``'s rich text capabilities to
    avoid some size limits.

    See: https://developers.notion.com/reference/request-limits#size-limits.
    """
    rich_text = Text.from_plain_text(text="")

    for child in node.children:
        new_text = _process_rich_text_node(child)
        rich_text += new_text

    return rich_text


@beartype
def _create_docinfo_blocks(
    *, metadata: Mapping[str, str | int | list[str]]
) -> list[Block]:
    """Create labeled bullets from Sphinx document metadata."""
    blocks: list[Block] = []
    for metadata_name, metadata_value in metadata.items():
        if metadata_name in _SPHINX_CONTROL_METADATA:
            continue

        if isinstance(metadata_value, list):
            value_text = ", ".join(str(object=item) for item in metadata_value)
        else:
            value_text = str(object=metadata_value)

        label = metadata_name.replace("_", " ").title()
        bulleted_item = UnoBulletedItem(text=text(text=label, bold=True))
        _ = bulleted_item.append(
            blocks=[UnoParagraph(text=text(text=value_text))]
        )
        blocks.append(bulleted_item)
    return blocks


@beartype
def _extract_table_structure(
    *,
    node: nodes.table,
) -> _TableStructure:
    """Return table structure information for a table node."""
    header_rows: list[nodes.row] = []
    body_rows: list[nodes.row] = []
    stub_columns = 0

    # In Notion, all rows must have the same number of columns.
    # Therefore there is only one ``tgroup``.
    tgroups = [
        child for child in node.children if isinstance(child, nodes.tgroup)
    ]
    (tgroup,) = tgroups

    for tgroup_child in tgroup.children:
        match tgroup_child:
            case nodes.colspec():
                stub_value: object = tgroup_child.attributes.get("stub")
                if isinstance(stub_value, int) and stub_value != 0:
                    stub_columns += 1
            case nodes.thead():
                for row in tgroup_child.children:
                    assert isinstance(row, nodes.row)
                    header_rows.append(row)
            case nodes.tbody():
                for row in tgroup_child.children:
                    assert isinstance(row, nodes.row)
                    body_rows.append(row)
            case _:
                raise AssertionError

    number_of_columns: object = tgroup.attributes["cols"]
    assert isinstance(number_of_columns, (str, int))
    return _TableStructure(
        header_rows=header_rows,
        body_rows=body_rows,
        num_columns=int(number_of_columns),
        num_stub_columns=stub_columns,
    )


@beartype
def _cell_source_node(*, entry: nodes.Node) -> nodes.paragraph:
    """Return the paragraph child of an entry if present, else the entry.

    This isolates the small branch used when converting a table cell so
    the main table function becomes simpler.

    Notion table cells can only contain paragraph content, so we
    validate that all children are paragraphs.
    """
    paragraph_children = [
        c for c in entry.children if isinstance(c, nodes.paragraph)
    ]
    if len(paragraph_children) == 1:
        return paragraph_children[0]

    # Check for non-paragraph content and raise an error
    non_paragraph_children = [
        c for c in entry.children if not isinstance(c, nodes.paragraph)
    ]
    if len(non_paragraph_children) > 0:
        first_child = non_paragraph_children[0]
        msg = (
            f"Notion table cells can only contain paragraph content. "
            f"Found non-paragraph node: {type(first_child).__name__} on line "
            f"{first_child.line} in {first_child.source}."
        )
        raise ValueError(msg)

    # If there are multiple paragraph children, create a combined node
    # that preserves all content and rich text formatting.
    combined = nodes.paragraph()

    for child_index, child in enumerate(iterable=entry.children):
        if child_index > 0:
            # Add double newline between paragraphs to maintain separation
            combined += nodes.Text(data="\n\n")

        # Add the paragraph's children directly to preserve formatting
        for grandchild in child.children:
            combined += grandchild

    return combined


@beartype
def _get_code_language(*, node: nodes.literal_block) -> CodeLang:
    """Get the Notion CodeLang for a literal block node.

    If the language is not recognized, falls back to plain text and
    emits a warning with type='misc' and subtype='highlighting_failure'
    to match Sphinx's HTML builder behavior.
    """
    pygments_lang: str = node.get(key="language", failobj="")
    language_mapping: dict[str, CodeLang] = {
        "abap": CodeLang.ABAP,
        "arduino": CodeLang.ARDUINO,
        "bash": CodeLang.BASH,
        "basic": CodeLang.BASIC,
        "c": CodeLang.C,
        "clojure": CodeLang.CLOJURE,
        "coffeescript": CodeLang.COFFEESCRIPT,
        "console": CodeLang.SHELL,
        "cpp": CodeLang.CPP,
        "c++": CodeLang.CPP,
        "csharp": CodeLang.CSHARP,
        "c#": CodeLang.CSHARP,
        "css": CodeLang.CSS,
        "dart": CodeLang.DART,
        "default": CodeLang.PLAIN_TEXT,
        "diff": CodeLang.DIFF,
        "docker": CodeLang.DOCKER,
        "dockerfile": CodeLang.DOCKER,
        "elixir": CodeLang.ELIXIR,
        "elm": CodeLang.ELM,
        "erlang": CodeLang.ERLANG,
        "flow": CodeLang.FLOW,
        "fortran": CodeLang.FORTRAN,
        "fsharp": CodeLang.FSHARP,
        "f#": CodeLang.FSHARP,
        "gherkin": CodeLang.GHERKIN,
        "glsl": CodeLang.GLSL,
        "go": CodeLang.GO,
        "graphql": CodeLang.GRAPHQL,
        "groovy": CodeLang.GROOVY,
        "haskell": CodeLang.HASKELL,
        # This is not a perfect match, but at least JSON within the
        # HTTP definition will be highlighted.
        "http": CodeLang.JSON,
        "html": CodeLang.HTML,
        "java": CodeLang.JAVA,
        "javascript": CodeLang.JAVASCRIPT,
        "js": CodeLang.JAVASCRIPT,
        "json": CodeLang.JSON,
        "julia": CodeLang.JULIA,
        "kotlin": CodeLang.KOTLIN,
        "latex": CodeLang.LATEX,
        "tex": CodeLang.LATEX,
        "less": CodeLang.LESS,
        "lisp": CodeLang.LISP,
        "livescript": CodeLang.LIVESCRIPT,
        "lua": CodeLang.LUA,
        "makefile": CodeLang.MAKEFILE,
        "make": CodeLang.MAKEFILE,
        "markdown": CodeLang.MARKDOWN,
        "md": CodeLang.MARKDOWN,
        "markup": CodeLang.MARKUP,
        "matlab": CodeLang.MATLAB,
        "mermaid": CodeLang.MERMAID,
        "nix": CodeLang.NIX,
        "objective-c": CodeLang.OBJECTIVE_C,
        "objc": CodeLang.OBJECTIVE_C,
        "ocaml": CodeLang.OCAML,
        "pascal": CodeLang.PASCAL,
        "perl": CodeLang.PERL,
        "php": CodeLang.PHP,
        "powershell": CodeLang.POWERSHELL,
        "ps1": CodeLang.POWERSHELL,
        "prolog": CodeLang.PROLOG,
        "protobuf": CodeLang.PROTOBUF,
        "python": CodeLang.PYTHON,
        "py": CodeLang.PYTHON,
        "r": CodeLang.R,
        "reason": CodeLang.REASON,
        "ruby": CodeLang.RUBY,
        "rb": CodeLang.RUBY,
        # This is not a perfect match, but at least rest-example will
        # be rendered.
        "rest": CodeLang.PLAIN_TEXT,
        "rust": CodeLang.RUST,
        "rs": CodeLang.RUST,
        "sass": CodeLang.SASS,
        "scala": CodeLang.SCALA,
        "scheme": CodeLang.SCHEME,
        "scss": CodeLang.SCSS,
        "shell": CodeLang.SHELL,
        "sh": CodeLang.SHELL,
        "sql": CodeLang.SQL,
        "swift": CodeLang.SWIFT,
        "text": CodeLang.PLAIN_TEXT,
        "toml": CodeLang.TOML,
        "typescript": CodeLang.TYPESCRIPT,
        "ts": CodeLang.TYPESCRIPT,
        # This is not a perfect match, but it's the best we can do.
        "tsx": CodeLang.TYPESCRIPT,
        "udiff": CodeLang.DIFF,
        "vb.net": CodeLang.VB_NET,
        "vbnet": CodeLang.VB_NET,
        "verilog": CodeLang.VERILOG,
        "vhdl": CodeLang.VHDL,
        "visual basic": CodeLang.VISUAL_BASIC,
        "vb": CodeLang.VISUAL_BASIC,
        "webassembly": CodeLang.WEBASSEMBLY,
        "wasm": CodeLang.WEBASSEMBLY,
        "xml": CodeLang.XML,
        "yaml": CodeLang.YAML,
        "yml": CodeLang.YAML,
    }

    lang_lower = pygments_lang.lower()
    if lang_lower in language_mapping:
        return language_mapping[lang_lower]

    _LOGGER.warning(
        "Unknown Notion code block language '%s'. Falling back to plain text.",
        pygments_lang,
        type="misc",
        subtype="highlighting_failure",
        location=node,
    )
    return CodeLang.PLAIN_TEXT


@singledispatch
@beartype
def _process_node_to_blocks(
    node: nodes.Node,
    *,
    section_level: int,
) -> list[Block]:
    """Required function for ``singledispatch``."""
    del section_level
    if not isinstance(node, nodes.Element):
        unsupported_node_type_msg = (
            f"Unsupported node type: {type(node).__name__}."
        )
        raise NotImplementedError(unsupported_node_type_msg)

    line_number = (
        node.line
        if node.line is not None and node.line != 0
        else node.parent.line
    )
    source = (
        node.source
        if node.source is not None and node.source != ""
        else node.parent.source
    )

    if line_number is not None and source is not None:
        unsupported_node_type_msg = (
            f"Unsupported node type: {node.tagname} on line "
            f"{line_number} in {source}."
        )
    else:
        unsupported_node_type_msg = f"Unsupported node type: {node.tagname}."
    raise NotImplementedError(unsupported_node_type_msg)


@beartype
def _populate_table_cells(
    *,
    table: UnoTable,
    rows: list[nodes.row],
) -> bool:
    """Fill Notion table cells, duplicating content across spans.

    Returns whether any cell used a row span or column span.
    """
    occupied_cells: set[tuple[int, int]] = set()
    table_has_spans = False
    for row_index, row in enumerate(iterable=rows):
        column_index = 0
        for entry in row.children:
            assert isinstance(entry, nodes.entry)
            while (row_index, column_index) in occupied_cells:
                column_index += 1

            source = _cell_source_node(entry=entry)
            rich_text = _create_rich_text_from_children(node=source)
            extra_rows: object = entry.attributes.get("morerows", 0)
            assert isinstance(extra_rows, (str, int))
            extra_columns: object = entry.attributes.get("morecols", 0)
            assert isinstance(extra_columns, (str, int))
            row_span = int(extra_rows) + 1
            column_span = int(extra_columns) + 1
            if row_span > 1 or column_span > 1:
                table_has_spans = True
            for target_row in range(row_index, row_index + row_span):
                for target_column in range(
                    column_index,
                    column_index + column_span,
                ):
                    table[target_row, target_column] = rich_text
                    occupied_cells.add((target_row, target_column))
            column_index += column_span
    return table_has_spans


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.table,
    *,
    section_level: int,
) -> list[Block]:
    """Process rST table nodes by creating Notion Table blocks.

    This implementation delegates small branches to helpers which keeps
    the function body linear and easier to reason about.
    """
    del section_level

    for child in node.children:
        if isinstance(child, nodes.title):
            table_no_titles_msg = (
                f"Table has a title '{child.astext()}' on line "
                f"{child.line} in {child.source}, but Notion tables "
                "do not have titles."
            )
            _LOGGER.warning(msg=table_no_titles_msg)

    table_structure = _extract_table_structure(node=node)

    if len(table_structure.header_rows) > 1:
        first_header_row = table_structure.header_rows[0]
        first_header_row_entry = first_header_row.children[0]
        first_header_row_paragraph = first_header_row_entry.children[0]
        first_header_row_line = first_header_row_paragraph.line
        last_header_row = table_structure.header_rows[-1]
        last_header_row_entry = last_header_row.children[0]
        last_header_row_paragraph = last_header_row_entry.children[0]
        last_header_row_line = last_header_row_paragraph.line
        table_multiple_header_rows_msg = (
            "Tables with multiple header rows are not supported. "
            f"First header row is on line {first_header_row_line} in "
            f"{first_header_row_paragraph.source}, last header row is on "
            f"line {last_header_row_line}"
        )
        _LOGGER.warning(msg=table_multiple_header_rows_msg)

    if table_structure.num_stub_columns > 1:
        first_body_row = table_structure.body_rows[0]
        first_body_row_entry = first_body_row.children[0]
        first_body_row_paragraph = first_body_row_entry.children[0]
        table_more_than_one_stub_column_msg = (
            f"Tables with more than 1 stub column are not supported. "
            f"Found {table_structure.num_stub_columns} stub columns "
            f"on table with first body row on line "
            f"{first_body_row_paragraph.line} in "
            f"{first_body_row_paragraph.source}."
        )
        _LOGGER.warning(msg=table_more_than_one_stub_column_msg)

    rows = [*table_structure.header_rows, *table_structure.body_rows]
    table = UnoTable(
        n_rows=len(rows),
        # In Notion, all rows must have the same number of columns.
        n_cols=table_structure.num_columns,
        header_row=bool(table_structure.header_rows),
        header_col=bool(table_structure.num_stub_columns),
    )

    if _populate_table_cells(table=table, rows=rows):
        _LOGGER.warning(
            "Table cell spans cannot be represented by the Notion builder. "
            "Duplicating merged cell content across the covered cells.",
            type="notion",
            subtype="unsupported_table",
            location=node,
        )

    return [table]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.paragraph,
    *,
    section_level: int,
) -> list[Block]:
    """Process paragraph nodes by creating Notion Paragraph blocks."""
    del section_level
    rich_text = _create_rich_text_from_children(node=node)
    return [UnoParagraph(text=rich_text)]


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.centered,
    *,
    section_level: int,
) -> list[Block]:
    """Process centered text as a normal Notion paragraph."""
    del section_level
    _LOGGER.warning(
        "Centered alignment cannot be represented by the Notion builder. "
        "Rendering as a normal paragraph.",
        type="notion",
        subtype="unsupported_layout",
        location=node,
    )
    rich_text = _create_rich_text_from_children(node=node)
    return [UnoParagraph(text=rich_text)]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.block_quote,
    *,
    section_level: int,
) -> list[Block]:
    """Process block quote nodes by creating Notion Quote blocks."""
    first_child = node.children[0]
    rich_text = _process_rich_text_node(first_child)
    quote = UnoQuote(text=rich_text)
    for child in node.children[1:]:
        blocks = _process_node_to_blocks(child, section_level=section_level)
        _ = quote.append(blocks=blocks)

    return [quote]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.attribution,
    *,
    section_level: int,
) -> list[Block]:
    """Process quote attributions as nested paragraphs."""
    del section_level
    rich_text = text(text="— ") + _create_rich_text_from_children(node=node)
    return [UnoParagraph(text=rich_text)]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.literal_block,
    *,
    section_level: int,
) -> list[Block]:
    """Process literal block nodes by creating Notion Code blocks."""
    del section_level
    code_text = _create_rich_text_from_children(node=node)
    language = _get_code_language(node=node)
    return [UnoCode(text=code_text, language=language)]


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.productionlist,
    *,
    section_level: int,
) -> list[Block]:
    """Process grammar productions as a plain-text code block."""
    del section_level
    production_text = "\n".join(
        production.astext().rstrip() for production in node.children
    )
    return [
        UnoCode(
            text=text(text=production_text),
            language=CodeLang.PLAIN_TEXT,
        )
    ]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.bullet_list,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process bullet list nodes by creating Notion BulletedItem
    blocks.
    """
    result: list[Block] = []
    for list_item in node.children:
        assert isinstance(list_item, nodes.list_item)
        first_child = list_item.children[0]
        if isinstance(first_child, nodes.paragraph):
            paragraph = first_child
            rich_text = _create_rich_text_from_children(node=paragraph)
            bulleted_item_block = UnoBulletedItem(text=rich_text)

            for child in list_item.children[1:]:
                child_blocks = _process_node_to_blocks(
                    child,
                    section_level=section_level,
                )
                _ = bulleted_item_block.append(blocks=child_blocks)
            result.append(bulleted_item_block)
        else:
            assert isinstance(first_child, checkbox_label), (
                first_child.line,
                first_child.source,
            )
            label_text_node = list_item.children[1]
            # Get the checked state from the checkbox_label node
            checked: object = first_child.attributes.get("checked", False)
            assert isinstance(checked, bool)
            assert isinstance(label_text_node, nodes.paragraph)
            rich_text = _create_rich_text_from_children(
                node=label_text_node,
            )
            todo_item_block = UnoToDoItem(text=rich_text, checked=checked)

            for child in list_item.children[2:]:
                child_blocks = _process_node_to_blocks(
                    child,
                    section_level=section_level,
                )
                _todo_item_block = todo_item_block.append(blocks=child_blocks)
            result.append(todo_item_block)
    return result


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.footnote,
    *,
    section_level: int,
) -> list[Block]:
    """Process footnote bodies as numbered bulleted items."""
    label_node = node.children[0]
    assert isinstance(label_node, nodes.label)
    footnote_item = UnoBulletedItem(
        text=text(text=f"[{label_node.astext()}]", bold=True)
    )
    for child in node.children[1:]:
        child_blocks = _process_node_to_blocks(
            child,
            section_level=section_level,
        )
        _ = footnote_item.append(blocks=child_blocks)
    return [footnote_item]


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.hlist,
    *,
    section_level: int,
) -> list[Block]:
    """Process horizontal lists as flat bulleted item blocks."""
    _LOGGER.warning(
        "Horizontal list columns cannot be represented by the Notion "
        "builder. Flattening into a single bulleted list.",
        type="notion",
        subtype="unsupported_layout",
        location=node,
    )
    result: list[Block] = []
    for column in node.children:
        assert isinstance(column, addnodes.hlistcol)
        for child in column.children:
            result.extend(
                _process_node_to_blocks(
                    child,
                    section_level=section_level,
                )
            )
    return result


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.enumerated_list,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process enumerated list nodes by creating Notion NumberedItem or
    ToDoItem
    blocks.
    """
    result: list[Block] = []
    for list_item in node.children:
        assert isinstance(list_item, nodes.list_item)
        first_child = list_item.children[0]
        if isinstance(first_child, nodes.paragraph):
            paragraph = first_child
            rich_text = _create_rich_text_from_children(node=paragraph)
            block = UnoNumberedItem(text=rich_text)

            for child in list_item.children[1:]:
                child_blocks = _process_node_to_blocks(
                    child,
                    section_level=section_level,
                )
                _ = block.append(blocks=child_blocks)
            result.append(block)
        else:
            assert isinstance(first_child, checkbox_label), (
                first_child.line,
                first_child.source,
            )
            label_text_node = list_item.children[1]
            # Get the checked state from the checkbox_label node
            checked: object = first_child.attributes.get("checked", False)
            assert isinstance(checked, bool)
            assert isinstance(label_text_node, nodes.paragraph)
            rich_text = _create_rich_text_from_children(
                node=label_text_node,
            )
            todo_item_block = UnoToDoItem(text=rich_text, checked=checked)

            for child in list_item.children[2:]:
                child_blocks = _process_node_to_blocks(
                    child,
                    section_level=section_level,
                )
                _todo_item_block = todo_item_block.append(blocks=child_blocks)
            result.append(todo_item_block)
    return result


@beartype
def _create_italic_rich_text_from_children(*, node: nodes.Element) -> Text:
    """Create italic Notion rich text from node children.

    This preserves inline formatting while applying italic styling to
    all text elements.
    """
    rich_text = _create_rich_text_from_children(node=node)
    for rt in rich_text.rich_texts:
        annotations = rt.obj_ref.annotations
        assert isinstance(annotations, Annotations)
        annotations.italic = True
    return rich_text


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.definition_list,
    *,
    section_level: int,
) -> list[Block]:
    """Process definition list nodes by creating Notion BulletedItem
    blocks.

    Each definition list item becomes a bulleted item with the term and
    definition content as nested blocks. Classifiers (if present) are
    appended to the term with colons and rendered in italic.
    """
    result: list[Block] = []
    for list_item in node.children:
        assert isinstance(list_item, nodes.definition_list_item)

        term_node = list_item.children[0]
        assert isinstance(term_node, nodes.term)

        classifier_nodes = [
            child
            for child in list_item.children
            if isinstance(child, nodes.classifier)
        ]
        definition_node = list_item.children[-1]
        assert isinstance(definition_node, nodes.definition)

        rich_text = _create_rich_text_from_children(node=term_node)
        for classifier_node in classifier_nodes:
            classifier_text = _create_italic_rich_text_from_children(
                node=classifier_node
            )
            rich_text += text(text=" : ") + classifier_text

        bulleted_item = UnoBulletedItem(text=rich_text)

        for child in definition_node.children:
            child_blocks = _process_node_to_blocks(
                child,
                section_level=section_level,
            )
            _ = bulleted_item.append(blocks=child_blocks)
        result.append(bulleted_item)
    return result


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.citation,
    *,
    section_level: int,
) -> list[Block]:
    """Process bibliography entries as labeled bulleted items."""
    label_node = node.children[0]
    assert isinstance(label_node, nodes.label)
    citation_item = UnoBulletedItem(
        text=text(text=f"[{label_node.astext()}]", bold=True)
    )
    for child in node.children[1:]:
        child_blocks = _process_node_to_blocks(
            child,
            section_level=section_level,
        )
        _ = citation_item.append(blocks=child_blocks)
    return [citation_item]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.option_list,
    *,
    section_level: int,
) -> list[Block]:
    """Process command options as bullets with nested descriptions."""
    result: list[Block] = []
    for list_item in node.children:
        assert isinstance(list_item, nodes.option_list_item)
        option_group = list_item.children[0]
        description = list_item.children[1]
        assert isinstance(option_group, nodes.option_group)
        assert isinstance(description, nodes.description)

        bulleted_item = UnoBulletedItem(
            text=text(text=option_group.astext(), code=True)
        )
        for child in description.children:
            child_blocks = _process_node_to_blocks(
                child,
                section_level=section_level,
            )
            _ = bulleted_item.append(blocks=child_blocks)
        result.append(bulleted_item)
    return result


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.field_list,
    *,
    section_level: int,
) -> list[Block]:
    """Process custom fields as labeled bullets with nested bodies."""
    result: list[Block] = []
    for field in node.children:
        assert isinstance(field, nodes.field)
        field_name = field.children[0]
        field_body = field.children[1]
        assert isinstance(field_name, nodes.field_name)
        assert isinstance(field_body, nodes.field_body)

        bulleted_item = UnoBulletedItem(
            text=text(text=field_name.astext(), bold=True)
        )
        for child in field_body.children:
            child_blocks = _process_node_to_blocks(
                child,
                section_level=section_level,
            )
            _ = bulleted_item.append(blocks=child_blocks)
        result.append(bulleted_item)
    return result


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.topic,
    *,
    section_level: int,
) -> list[Block]:
    """Process contents topics and user-authored topic directives."""
    if "contents" in node["classes"]:
        return [UnoTableOfContents()]

    title_node = node.children[0]
    assert isinstance(title_node, nodes.title)
    callout = UnoCallout(
        text=_create_rich_text_from_children(node=title_node),
    )
    for child in node.children[1:]:
        _ = callout.append(
            blocks=_process_node_to_blocks(
                child,
                section_level=section_level,
            )
        )
    return [callout]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.compound,
    *,
    section_level: int,
) -> list[Block]:
    """Process compound content, except Sphinx navigation wrappers."""
    if "toctree-wrapper" in node["classes"]:
        return []

    blocks: list[Block] = []
    for child in node.children:
        blocks.extend(
            _process_node_to_blocks(
                child,
                section_level=section_level,
            )
        )
    return blocks


@beartype
def _create_rich_text_from_line_block(
    *,
    node: nodes.line_block,
    indentation_level: int,
) -> Text:
    """Flatten a nested line block with deterministic indentation."""
    rich_text = Text.from_plain_text(text="")
    for child in node.children:
        if isinstance(child, nodes.line):
            rich_text += text(text="  " * indentation_level)
            rich_text += _process_rich_text_node(child)
        else:
            assert isinstance(child, nodes.line_block)
            rich_text += _create_rich_text_from_line_block(
                node=child,
                indentation_level=indentation_level + 1,
            )
    return rich_text


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.title,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process title nodes by creating appropriate Notion heading
    blocks.
    """
    rich_text = _create_rich_text_from_children(node=node)

    max_heading_level = 4
    if not 1 <= section_level <= max_heading_level:
        error_msg = (
            f"Notion only supports heading levels 1-{max_heading_level}, "
            f"but found heading level {section_level} on line {node.line} "
            f"in {node.source}."
        )
        raise ValueError(error_msg)

    match section_level:
        case 1:
            return [UnoHeading1(text=rich_text)]
        case 2:
            return [UnoHeading2(text=rich_text)]
        case 3:
            return [UnoHeading3(text=rich_text)]
        case _:
            return [UnoHeading4(text=rich_text)]


@beartype
def _create_admonition_callout(
    *,
    node: nodes.Element,
    emoji: str,
    background_color: BGColor,
) -> list[Block]:
    """Create a Notion Callout block for admonition nodes.

    The first child (typically a paragraph) becomes the callout text,
    and any remaining children become nested blocks within the callout.
    """
    # Use the first child as the callout text
    first_child = node.children[0]
    if isinstance(first_child, nodes.paragraph):
        rich_text = _create_rich_text_from_children(node=first_child)
        # Process remaining children as nested blocks
        children_to_process = node.children[1:]
    else:
        # If first child is not a paragraph, use empty text
        rich_text = Text.from_plain_text(text="")
        # Process all children as nested blocks (including the first)
        children_to_process = node.children

    block = UnoCallout(
        text=rich_text,
        icon=Emoji(emoji=emoji),
        color=background_color,
    )

    for child in children_to_process:
        _ = block.append(
            blocks=_process_node_to_blocks(
                child,
                section_level=1,
            )
        )
    return [block]


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.versionmodified,
    *,
    section_level: int,
) -> list[Block]:
    """Process version change directives as Notion callout blocks."""
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="🏷️",
        background_color=BGColor.GRAY,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.note,
    *,
    section_level: int,
) -> list[Block]:
    """Process note admonition nodes by creating Notion Callout blocks."""
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="📝",
        background_color=BGColor.BLUE,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.warning,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process warning admonition nodes by creating Notion Callout
    blocks.
    """
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="⚠️",
        background_color=BGColor.YELLOW,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.tip,
    *,
    section_level: int,
) -> list[Block]:
    """Process tip admonition nodes by creating Notion Callout blocks."""
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="💡",
        background_color=BGColor.GREEN,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.attention,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process attention admonition nodes by creating Notion Callout
    blocks.
    """
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="👀",
        background_color=BGColor.YELLOW,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.caution,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process caution admonition nodes by creating Notion Callout
    blocks.
    """
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="⚠️",
        background_color=BGColor.YELLOW,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.danger,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process danger admonition nodes by creating Notion Callout
    blocks.
    """
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="🚨",
        background_color=BGColor.RED,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.error,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process error admonition nodes by creating Notion Callout
    blocks.
    """
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="❌",
        background_color=BGColor.RED,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.hint,
    *,
    section_level: int,
) -> list[Block]:
    """Process hint admonition nodes by creating Notion Callout blocks."""
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="💡",
        background_color=BGColor.GREEN,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.important,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process important admonition nodes by creating Notion Callout
    blocks.
    """
    del section_level
    return _create_admonition_callout(
        node=node,
        emoji="❗",
        background_color=BGColor.RED,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.admonition,
    *,
    section_level: int,
) -> list[Block]:
    """Process generic admonition nodes by creating Notion Callout blocks.

    Generic admonitions have a title as the first child, followed by
    content. The title becomes the callout text, and all content becomes
    nested blocks.
    """
    del section_level

    # Extract the title from the first child (admonitions always have title
    # as first child)
    title_node = node.children[0]
    assert isinstance(title_node, nodes.title)
    title_text = title_node.astext()
    # All remaining children become nested blocks
    content_children = node.children[1:]

    block = UnoCallout(
        text=text(text=title_text),
        icon=Emoji(emoji="💬"),
        color=BGColor.GRAY,
    )

    for child in content_children:
        _ = block.append(
            blocks=_process_node_to_blocks(
                child,
                section_level=1,
            )
        )

    return [block]


@beartype
@_process_node_to_blocks.register
def _(
    node: CollapseNode,
    *,
    section_level: int,
) -> list[Block]:
    """Process collapse nodes by creating Notion ToggleItem blocks."""
    del section_level

    summary_node = node.children[0]
    assert isinstance(summary_node, CollapseSummaryNode)
    toggle_text = _create_rich_text_from_children(node=summary_node)
    toggle_block = UnoToggleItem(text=toggle_text)

    for child in node.children[1:]:
        _ = toggle_block.append(
            blocks=_process_node_to_blocks(
                child,
                section_level=1,
            )
        )

    return [toggle_block]


@beartype
@_process_node_to_blocks.register
def _(
    node: mermaid_node,
    *,
    section_level: int,
) -> list[Block]:
    """Process mermaid diagram nodes by creating Notion Code blocks."""
    del section_level
    code = _string_attribute(node=node, name="code")
    return [UnoCode(text=text(text=code), language=CodeLang.MERMAID)]


@beartype
def _create_image_block(
    *,
    node: nodes.image,
    caption: Text | None,
) -> UnoImage:
    """Create a Notion image block from a Sphinx image node."""
    image_url = _string_attribute(node=node, name="uri")

    assert node.document is not None
    if "://" not in image_url:
        env = _build_environment(node=node)
        abs_path = Path(env.srcdir) / image_url
        image_url = abs_path.as_uri()

    return UnoImage(file=ExternalFile(url=image_url), caption=caption)


@beartype
def _caption_with_image_target(
    *,
    caption: Text | None,
    target_url: str,
    location: nodes.Element,
) -> Text:
    """Append a linked image target to an optional caption."""
    _LOGGER.warning(
        "Image targets cannot be represented as clickable Notion images. "
        "Preserving the target URL in the image caption.",
        type="notion",
        subtype="unsupported_image",
        location=location,
    )
    target_caption = text(text="Target: ") + text(
        text=target_url,
        href=target_url,
    )
    if caption is None:
        return target_caption
    return caption + text(text="\n") + target_caption


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.figure,
    *,
    section_level: int,
) -> list[Block]:
    """Process figure nodes.

    Handles mermaid diagrams wrapped in figures (when :caption: is used).
    """
    num_children_for_captioned_mermaid = 2
    if (
        len(node.children) == num_children_for_captioned_mermaid
        and isinstance(node.children[0], mermaid_node)
        and isinstance(node.children[1], nodes.caption)
    ):
        mermaid_child = node.children[0]
        caption_node = node.children[1]
        code = _string_attribute(node=mermaid_child, name="code")
        return [
            UnoCode(
                text=text(text=code),
                language=CodeLang.MERMAID,
                caption=_create_rich_text_from_children(node=caption_node),
            )
        ]

    caption_children = [
        child for child in node.children if isinstance(child, nodes.caption)
    ]
    caption_rich_text: Text | None = (
        _create_rich_text_from_children(node=caption_children[0])
        if len(caption_children) > 0
        else None
    )

    blocks: list[Block] = []
    for child in node.children:
        if isinstance(child, nodes.caption):
            continue
        if isinstance(child, nodes.legend):
            for legend_child in child.children:
                blocks.extend(
                    _process_node_to_blocks(
                        legend_child,
                        section_level=section_level,
                    )
                )
            continue
        if isinstance(child, nodes.image) and caption_rich_text is not None:
            blocks.append(
                _create_image_block(node=child, caption=caption_rich_text)
            )
            continue
        if isinstance(child, nodes.reference):
            image_node = child.children[0]
            assert isinstance(image_node, nodes.image)
            target_url = _string_attribute(node=child, name="refuri")
            blocks.append(
                _create_image_block(
                    node=image_node,
                    caption=_caption_with_image_target(
                        caption=caption_rich_text,
                        target_url=target_url,
                        location=child,
                    ),
                )
            )
            continue
        child_blocks = _process_node_to_blocks(
            child, section_level=section_level
        )
        blocks.extend(child_blocks)
    return blocks


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.image,
    *,
    section_level: int,
) -> list[Block]:
    """Process image nodes by creating Notion Image blocks."""
    del section_level
    return [_create_image_block(node=node, caption=None)]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.reference,
    *,
    section_level: int,
) -> list[Block]:
    """Process a block-level linked image as a captioned image block."""
    del section_level
    image_node = node.children[0]
    assert isinstance(image_node, nodes.image)
    target_url = _string_attribute(node=node, name="refuri")
    caption = _caption_with_image_target(
        caption=None,
        target_url=target_url,
        location=node,
    )
    return [_create_image_block(node=image_node, caption=caption)]


@beartype
@_process_node_to_blocks.register
def _(
    node: video_node,
    *,
    section_level: int,
) -> list[Block]:
    """Process video nodes by creating Notion Video blocks."""
    del section_level

    source = _VideoSource.from_node(node=node)

    if source.is_remote:
        video_url = source.location
    else:
        assert node.document is not None
        env = _build_environment(node=node)
        abs_path = Path(env.srcdir) / source.location
        video_url = abs_path.as_uri()

    caption_text = _string_attribute(node=node, name="caption")
    caption = text(text=caption_text) if caption_text != "" else None

    return [
        UnoVideo(
            file=ExternalFile(url=video_url),
            caption=caption,
        )
    ]


@beartype
@_process_node_to_blocks.register
def _(
    node: audio_node,
    *,
    section_level: int,
) -> list[Block]:
    """Process audio nodes by creating Notion Audio blocks."""
    del section_level

    audio_url = _string_attribute(node=node, name="uri")

    assert node.document is not None
    if "://" not in audio_url:
        env = _build_environment(node=node)
        abs_path = Path(env.srcdir) / audio_url
        audio_url = abs_path.as_uri()

    return [UnoAudio(file=ExternalFile(url=audio_url))]


@beartype
@_process_node_to_blocks.register
def _(
    node: _PdfNode,
    *,
    section_level: int,
) -> list[Block]:
    """Process PDF nodes by creating Notion PDF blocks.

    This handles nodes created by our custom NotionPdfIncludeDirective.
    """
    del section_level

    pdf_url = _string_attribute(node=node, name="uri")

    if "://" not in pdf_url:
        assert node.document is not None
        env = _build_environment(node=node)
        abs_path = Path(env.srcdir) / pdf_url
        pdf_url = abs_path.as_uri()

    return [uno_blocks.PDF(file=ExternalFile(url=pdf_url))]


@beartype
@_process_node_to_blocks.register
def _(
    node: _FileNode,
    *,
    section_level: int,
) -> list[Block]:
    """Process File nodes by creating Notion File blocks.

    This handles nodes created by our custom NotionFileDirective.
    """
    del section_level

    file_url = _string_attribute(node=node, name="uri")

    if "://" not in file_url:
        assert node.document is not None
        env = _build_environment(node=node)
        abs_path = Path(env.srcdir) / file_url
        file_url = abs_path.as_uri()

    return [
        UnoFile(
            file=ExternalFile(url=file_url),
            name=node.attributes.get("name"),
            caption=node.attributes.get("caption"),
        )
    ]


@beartype
@_process_node_to_blocks.register
def _(
    node: _LinkToPageNode,
    *,
    section_level: int,
) -> list[Block]:
    """Process link-to-page nodes by creating Notion link-to-page blocks.

    This handles nodes created by our custom NotionLinkToPageDirective.
    """
    del section_level
    page_id: object = node.attributes["page_id"]
    assert isinstance(page_id, UUID)
    page_ref = PageRef(page_id=page_id)
    obj_link_to_page = ObjLinkToPage(link_to_page=page_ref)

    return [UnoLinkToPage.wrap_obj_ref(obj_link_to_page)]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.container,
    *,
    section_level: int,
) -> list[Block]:
    """Process container nodes."""
    num_children_for_captioned_literalinclude = 2
    if (
        len(node.children) == num_children_for_captioned_literalinclude
        and isinstance(node.children[0], nodes.caption)
        and isinstance(node.children[1], nodes.literal_block)
    ):
        caption_node, literal_node = node.children
        assert isinstance(caption_node, nodes.caption)
        assert isinstance(literal_node, nodes.literal_block)
        caption_rich_text = _create_rich_text_from_children(node=caption_node)

        code_text = _create_rich_text_from_children(node=literal_node)
        language = _get_code_language(node=literal_node)

        return [
            UnoCode(
                text=code_text,
                language=language,
                caption=caption_rich_text,
            )
        ]

    classes: object = node.attributes.get("classes", [])
    assert _is_string_list(classes)
    if "sphinx-tabs" in classes or "sd-tab-set" in classes:
        return _process_tabs_container(
            node=node,
            section_level=section_level,
        )

    blocks: list[Block] = []
    for child in node.children:
        child_blocks = _process_node_to_blocks(
            child, section_level=section_level
        )
        blocks.extend(child_blocks)
    return blocks


@beartype
@_process_node_to_blocks.register
def _(
    node: reSTExample,
    *,
    section_level: int,
) -> list[Block]:
    """Process the custom wrapper emitted by ``rest-example``."""
    return _process_rest_example_container(
        node=node,
        section_level=section_level,
    )


@beartype
@_process_node_to_blocks.register
def _(
    node: _HtmlEmbedNode,
    *,
    section_level: int,
) -> list[Block]:
    """Represent an explicitly included HTML artifact in the builder
    JSON.
    """
    del section_level
    return [UnoEmbed(url=_string_attribute(node=node, name="uri"))]


@beartype
@_process_node_to_blocks.register
def _(
    node: iframe_node,
    *,
    section_level: int,
) -> list[Block]:
    """Process a node from ``sphinx-iframes``."""
    del section_level

    soup = bs4.BeautifulSoup(markup=node.rawsource, features="html.parser")
    iframes = soup.find_all(name="iframe")
    (iframe,) = iframes
    url = iframe.get(key="src")
    assert url is not None
    return [UnoEmbed(url=str(object=url))]


@beartype
def _process_rest_example_container(
    *,
    node: reSTExample,
    section_level: int,
) -> list[Block]:
    """
    Process a ``rest-example`` container by creating nested callout
    blocks.
    """
    rst_source_node = node.children[0]
    assert isinstance(rst_source_node, nodes.literal_block)
    output_nodes = node.children[1:]
    code_blocks = _process_node_to_blocks(rst_source_node, section_level=1)

    output_blocks: list[Block] = []
    for output_node in output_nodes:
        output_blocks.extend(
            _process_node_to_blocks(output_node, section_level=section_level)
        )

    code_callout = UnoCallout(text=text(text="Code"))
    _ = code_callout.append(blocks=code_blocks)

    output_callout = UnoCallout(text=text(text="Output"))
    _ = output_callout.append(blocks=output_blocks)

    main_callout = UnoCallout(text=text(text="Example"))
    _ = main_callout.append(blocks=[code_callout, output_callout])

    return [main_callout]


@beartype
def _process_tabs_container(
    *,
    node: nodes.container,
    section_level: int,
) -> list[Block]:
    """Process a tabs container by creating a Notion Tabs block.

    Both ``sphinx-tabs`` (``tabs``/``tab``) and ``sphinx-design``
    (``tab-set``/``tab-item``) emit each tab for non-HTML builders as a
    container holding a label node and a content (panel) node. Notion tab
    labels are plain text, so the label is taken as the tab's text and the
    panel's children become the tab's content blocks.
    """
    labels: list[str] = []
    panels: list[nodes.Element] = []
    for tab_node in node.children:
        label_node, panel_node = tab_node.children
        assert isinstance(panel_node, nodes.Element)
        labels.append(label_node.astext())
        panels.append(panel_node)

    tabs_block = UnoTabs(tabs=labels)
    for index, panel_node in enumerate(iterable=panels):
        panel_blocks: list[Block] = []
        for child in panel_node.children:
            panel_blocks.extend(
                _process_node_to_blocks(child, section_level=section_level)
            )
        _ = tabs_block[index].append(blocks=panel_blocks)

    return [tabs_block]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.comment,
    *,
    section_level: int,
) -> list[Block]:
    """Process comment nodes by ignoring them completely.

    Comments in reStructuredText should not appear in the final output.
    """
    del node
    del section_level
    return []


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.math_block,
    *,
    section_level: int,
) -> list[Block]:
    """Process math block nodes by creating Notion Equation blocks."""
    del section_level
    latex_content = node.astext()
    return [UnoEquation(latex=latex_content)]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.rubric,
    *,
    section_level: int,
) -> list[Block]:
    """Process rubric nodes by creating bold Notion Paragraph blocks.

    Rubrics are informal headings that don't appear in the table of
    contents.
    """
    del section_level
    rich_text = _create_rich_text_from_children(node=node)
    for rt in rich_text.rich_texts:
        annotations = rt.obj_ref.annotations
        assert isinstance(annotations, Annotations)
        annotations.bold = True
    return [UnoParagraph(text=rich_text)]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.target,
    *,
    section_level: int,
) -> list[Block]:
    """Process target nodes by ignoring them completely."""
    del node
    del section_level
    return []


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.document,
    *,
    section_level: int,
) -> list[Block]:
    """Process document nodes by ignoring them completely."""
    del node
    del section_level
    return []


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.line_block,
    *,
    section_level: int,
) -> list[Block]:
    """
    Process line block nodes by creating separate paragraph blocks for
    each
    line.
    """
    del section_level

    line_text = _create_rich_text_from_line_block(
        node=node, indentation_level=0
    )
    return [UnoParagraph(text=line_text)]


@beartype
@_process_node_to_blocks.register
def _(
    node: nodes.transition,
    *,
    section_level: int,
) -> list[Block]:
    """Process transition nodes by creating Notion Divider blocks."""
    del node
    del section_level
    return [UnoDivider()]


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.index,
    *,
    section_level: int,
) -> list[Block]:
    """Process index nodes by ignoring them.

    Index nodes are used for building the index but don't produce
    visible output.
    """
    del node
    del section_level
    return []


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.tabular_col_spec,
    *,
    section_level: int,
) -> list[Block]:
    """Process tabular_col_spec nodes by ignoring them.

    tabular_col_spec nodes specify column widths for LaTeX output but
    don't produce visible output in other formats.
    """
    del node
    del section_level
    return []


@beartype
@_process_node_to_blocks.register
def _(
    node: autosummary_table,
    *,
    section_level: int,
) -> list[Block]:
    """Process autosummary_table nodes by processing their children.

    autosummary_table nodes wrap a regular table node, so we process the
    children to extract the table.
    """
    blocks: list[Block] = []
    for child in node.children:
        child_blocks = _process_node_to_blocks(
            child, section_level=section_level
        )
        blocks.extend(child_blocks)
    return blocks


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.glossary,
    *,
    section_level: int,
) -> list[Block]:
    """Process glossary nodes by processing their children.

    glossary nodes wrap a definition_list, so we process the children to
    extract the definitions.
    """
    blocks: list[Block] = []
    for child in node.children:
        child_blocks = _process_node_to_blocks(
            child, section_level=section_level
        )
        blocks.extend(child_blocks)
    return blocks


@beartype
@_process_node_to_blocks.register
def _(
    node: addnodes.desc,
    *,
    section_level: int,
) -> list[Block]:
    """Process desc nodes by creating Notion Callout blocks.

    The ``describe`` directive creates a ``desc`` node with a
    ``desc_signature`` child (containing the signature text) and a
    ``desc_content`` child (containing the body content).
    """
    signature_texts = [
        child.astext()
        for child in node.children
        if isinstance(child, addnodes.desc_signature)
    ]
    signature_text = "\n".join(signature_texts)

    content_blocks: list[Block] = []
    for child in node.children:
        if isinstance(child, addnodes.desc_content):
            for content_child in child.children:
                content_blocks.extend(
                    _process_node_to_blocks(
                        content_child,
                        section_level=section_level,
                    )
                )

    callout = UnoCallout(
        text=text(text=signature_text, code=True),
        icon=Emoji(emoji="📋"),
        color=BGColor.GRAY,
    )

    _ = callout.append(blocks=content_blocks)

    return [callout]


@beartype
class NotionTranslator(NodeVisitor):
    """Translate ``docutils`` nodes to Notion JSON."""

    def __init__(self, document: nodes.document, builder: TextBuilder) -> None:
        """Initialize the translator with storage for blocks."""
        super().__init__(document=document)
        docname = builder.current_docname
        metadata = (
            {} if docname is None else builder.env.metadata.get(docname, {})
        )
        self._blocks = _create_docinfo_blocks(metadata=metadata)
        self.body: str
        self._section_level = 0

    @override
    def dispatch_visit(self, node: nodes.Node) -> None:
        """Handle nodes by creating appropriate Notion heading blocks."""
        if isinstance(node, nodes.section):
            self._section_level += 1
            return

        blocks = _process_node_to_blocks(
            node,
            section_level=self._section_level,
        )
        self._blocks.extend(blocks)
        if not isinstance(node, nodes.document):
            raise nodes.SkipNode

    @override
    def depart_section(self, node: nodes.Element) -> None:
        """
        Handle leaving section nodes by decreasing the section
        level.
        """
        del node
        self._section_level -= 1

    @override
    def depart_document(self, node: nodes.Element) -> None:
        """Output collected block tree as JSON at document end."""
        del node

        json_output = json.dumps(
            obj=[
                serialize_block_with_children(block=block)
                for block in self._blocks
            ],
            indent=2,
            ensure_ascii=False,
        )
        self.body = json_output


@beartype
class NotionBuilder(TextBuilder):
    """Build Notion-compatible documents."""

    name = "notion"
    out_suffix = ".json"


@beartype
def _notion_register_pdf_include_directive(
    app: Sphinx,
) -> None:
    """Register the PDF include directive."""
    if isinstance(app.builder, NotionBuilder):
        sphinx_docutils.register_directive(
            name="pdf-include",
            directive=_NotionPdfIncludeDirective,
        )


@beartype
def _notion_register_link_to_page_directive(
    app: Sphinx,
) -> None:
    """Register the link-to-page directive."""
    del app
    sphinx_docutils.register_directive(
        name="notion-link-to-page",
        directive=_NotionLinkToPageDirective,
    )


@beartype
def _notion_register_file_directive(
    app: Sphinx,
) -> None:
    """Register the file directive."""
    del app
    sphinx_docutils.register_directive(
        name="notion-file",
        directive=_NotionFileDirective,
    )


@beartype
def _notion_register_mention_roles(
    app: Sphinx,
) -> None:
    """Register the mention roles."""
    del app
    sphinx_docutils.register_role(
        name="notion-mention-user",
        role=_notion_mention_user_role,
    )
    sphinx_docutils.register_role(
        name="notion-mention-page",
        role=_notion_mention_page_role,
    )
    sphinx_docutils.register_role(
        name="notion-mention-database",
        role=_notion_mention_database_role,
    )
    sphinx_docutils.register_role(
        name="notion-mention-date",
        role=_notion_mention_date_role,
    )


@beartype
def _visit_strike_node(_: NotionTranslator, __: strike_node) -> None:
    """Dummy visitor for strike nodes."""


@beartype
def _depart_strike_node(_: NotionTranslator, __: strike_node) -> None:
    """Dummy depart for strike nodes."""


@beartype
def _register_strike_node_handlers(app: Sphinx, __: Config) -> None:
    """Register strike_node handlers for the notion builder."""
    app.add_node(
        node=strike_node,
        override=True,
        notion=(_visit_strike_node, _depart_strike_node),
    )


@beartype
def _make_static_dir(app: Sphinx) -> None:
    """
    We make the ``_static`` directory that ``sphinx-iframes``
    expects.
    """
    (app.outdir / "_static").mkdir(parents=True, exist_ok=True)


@beartype
def _visit_mention_user_node_html(
    self: HTML5Translator,
    node: _MentionUserNode,
) -> None:
    """Visit a user mention node for HTML builder.

    Renders as a link to the Notion user page.
    """
    user_id: object = node.attributes["user_id"]
    assert isinstance(user_id, UUID)
    url = f"https://www.notion.so/{user_id.hex}"
    self.body.append(f'<a href="{url}">@{user_id}</a>')
    raise nodes.SkipNode


@beartype
def _visit_mention_page_node_html(
    self: HTML5Translator,
    node: _MentionPageNode,
) -> None:
    """Visit a page mention node for HTML builder.

    Renders as a link to the Notion page.
    """
    page_id: object = node.attributes["page_id"]
    assert isinstance(page_id, UUID)
    url = f"https://www.notion.so/{page_id.hex}"
    self.body.append(f'<a href="{url}">{page_id}</a>')
    raise nodes.SkipNode


@beartype
def _visit_mention_database_node_html(
    self: HTML5Translator,
    node: _MentionDatabaseNode,
) -> None:
    """Visit a database mention node for HTML builder.

    Renders as a link to the Notion database.
    """
    database_id: object = node.attributes["database_id"]
    assert isinstance(database_id, UUID)
    url = f"https://www.notion.so/{database_id.hex}"
    self.body.append(f'<a href="{url}">{database_id}</a>')
    raise nodes.SkipNode


@beartype
def _visit_mention_date_node_html(
    self: HTML5Translator,
    node: _MentionDateNode,
) -> None:
    """Visit a date mention node for HTML builder.

    Renders the date as plain text (dates don't have URLs in Notion).
    """
    self.body.append(node.astext())
    raise nodes.SkipNode


def _config_value[T](*, config: Config, name: str, expected: type[T]) -> T:
    """Read and validate a Sphinx configuration value."""
    value: object = config[name]
    assert isinstance(value, expected)
    return value


def _optional_config_string(*, config: Config, name: str) -> str | None:
    """Read a string setting that can be unset."""
    value: object = config[name]
    assert isinstance(value, (str, type(None)))
    return value


@beartype
def _validate_notion_config(
    _app: Sphinx,
    config: Config,
) -> None:
    """Validate Notion configuration values."""
    publish = _config_value(
        config=config, name="notion_publish", expected=bool
    )
    if not publish:
        return

    notification_mode = _config_value(
        config=config, name="notion_notification_mode", expected=str
    )
    page_id = _optional_config_string(config=config, name="notion_page_id")
    parent_page_id = _optional_config_string(
        config=config, name="notion_parent_page_id"
    )
    parent_database_id = _optional_config_string(
        config=config, name="notion_parent_database_id"
    )
    page_title = _optional_config_string(
        config=config, name="notion_page_title"
    )

    notification_modes = [mode.value for mode in NotificationMode]
    if notification_mode not in notification_modes:
        choices = ", ".join(notification_modes)
        msg = f"notion_notification_mode must be one of {choices}"
        raise ValueError(msg)

    if (
        not bool(page_id)
        and not bool(parent_page_id)
        and not bool(parent_database_id)
    ):
        msg = (
            "notion_publish is enabled but notion_page_id and both "
            "notion_parent_page_id and notion_parent_database_id are unset"
        )
        raise ValueError(msg)

    if bool(parent_page_id) and bool(parent_database_id):
        msg = (
            "notion_parent_page_id and notion_parent_database_id are "
            "mutually exclusive"
        )
        raise ValueError(msg)

    if not bool(page_title):
        msg = "notion_publish is enabled but notion_page_title is not set"
        raise ValueError(msg)


@beartype
def _load_blocks_from_file(*, output_file: Path) -> list[Block]:
    """Load Notion blocks from a builder output file."""
    decoded: object = json.loads(s=output_file.read_text(encoding="utf-8"))
    assert is_json_array(decoded)
    return [
        Block.wrap_obj_ref(UnoObjAPIBlock.model_validate(obj=details))
        for details in decoded
    ]


@beartype
def _get_toctree_parent_docnames(
    *,
    root_doc: str,
    toctree_includes: dict[str, list[str]],
) -> dict[str, str]:
    """Return the preferred parent of every document reachable from root.

    Start with a breadth-first tree, then replace a parent only with one of
    its descendants. This chooses the most deeply nested ``toctree`` reference
    without introducing cycles or choosing between unrelated parents.
    """
    parent_docnames: dict[str, str] = {}
    reachable_docnames = [root_doc]
    queue = deque(iterable=[root_doc])
    while len(queue) > 0:
        parent_docname = queue.popleft()
        for docname in toctree_includes.get(parent_docname, []):
            if docname == root_doc or docname in parent_docnames:
                continue
            parent_docnames[docname] = parent_docname
            reachable_docnames.append(docname)
            queue.append(docname)

    for parent_docname in reachable_docnames[1:]:
        for docname in toctree_includes.get(parent_docname, []):
            if docname == root_doc:
                continue

            current_parent_docname = parent_docnames[docname]
            ancestor_docname = parent_docname
            while ancestor_docname not in {
                root_doc,
                current_parent_docname,
                docname,
            }:
                ancestor_docname = parent_docnames[ancestor_docname]
            if ancestor_docname == current_parent_docname:
                parent_docnames[docname] = parent_docname

    return parent_docnames


class PublishedPage(Protocol):
    """The page identity used to publish an entire document tree."""

    @property
    def id(self) -> object:
        """The published page ID."""
        ...

    @property
    def url(self) -> str:
        """The published page URL."""
        ...


@beartype
def publish_to_notion(
    app: Sphinx,
    exception: Exception | None,
    *,
    upload: Callable[..., PublishedPage] = upload_to_notion,
) -> None:
    """Publish documentation to Notion after build completes."""
    if exception is not None:
        return

    publish = _config_value(
        config=app.config, name="notion_publish", expected=bool
    )
    if not publish:
        return

    if app.builder.name != "notion":
        return

    root_doc = _config_value(config=app.config, name="root_doc", expected=str)
    output_file = Path(app.outdir) / f"{root_doc}.json"
    if not output_file.exists():
        _LOGGER.warning(
            "No %s.json found, skipping publish",
            root_doc,
        )
        return

    toctree_includes: dict[str, list[str]] = app.env.toctree_includes
    parent_docnames = _get_toctree_parent_docnames(
        root_doc=root_doc,
        toctree_includes=toctree_includes,
    )
    child_docnames_by_parent: dict[str, list[str]] = {}
    for docname, parent_docname in parent_docnames.items():
        child_docnames_by_parent.setdefault(parent_docname, []).append(docname)

    api_base_url = _config_value(
        config=app.config, name="notion_api_base_url", expected=str
    )
    page_id = _optional_config_string(config=app.config, name="notion_page_id")
    parent_page_id = _optional_config_string(
        config=app.config, name="notion_parent_page_id"
    )
    parent_database_id = _optional_config_string(
        config=app.config, name="notion_parent_database_id"
    )
    page_title = _config_value(
        config=app.config, name="notion_page_title", expected=str
    )
    page_icon = _optional_config_string(
        config=app.config, name="notion_page_icon"
    )
    page_cover_url = _optional_config_string(
        config=app.config, name="notion_page_cover_url"
    )
    cancel_on_discussion = _config_value(
        config=app.config, name="notion_cancel_on_discussion", expected=bool
    )
    upload_strategy = _config_value(
        config=app.config, name="notion_upload_strategy", expected=str
    )
    provided_session: object = app.emit_firstresult(
        "notion-publish-session", api_base_url
    )
    session = (
        provided_session
        if isinstance(provided_session, Session)
        else Session(base_url=api_base_url)
    )
    try:
        root_page = upload(
            session=session,
            blocks=_load_blocks_from_file(output_file=output_file),
            page_id=page_id,
            parent_page_id=parent_page_id,
            parent_database_id=parent_database_id,
            title=page_title,
            icon=page_icon,
            cover_path=None,
            cover_url=page_cover_url,
            cancel_on_discussion=cancel_on_discussion,
            strategy=UploadStrategy(
                value=upload_strategy,
            ),
            allow_subpages=bool(child_docnames_by_parent.get(root_doc)),
        )
        _LOGGER.info(
            "Published page: '%s' (%s)",
            page_title,
            root_page.url,
        )

        published_pages = {root_doc: root_page}
        queue = deque(
            iterable=(
                (root_doc, child)
                for child in child_docnames_by_parent.get(root_doc, [])
            )
        )
        while len(queue) > 0:
            parent_docname, docname = queue.popleft()

            doc_output_file = Path(app.outdir) / f"{docname}.json"
            if not doc_output_file.exists():
                _LOGGER.warning(
                    "No %s.json found, skipping publish",
                    docname,
                )
                continue

            parent_page = (
                root_page
                if parent_docname == root_doc
                else published_pages[parent_docname]
            )
            title = app.env.titles[docname].astext()
            child_docnames = child_docnames_by_parent.get(docname, [])
            page = upload(
                session=session,
                blocks=_load_blocks_from_file(output_file=doc_output_file),
                page_id=None,
                parent_page_id=str(object=parent_page.id),
                parent_database_id=None,
                title=title,
                icon=None,
                cover_path=None,
                cover_url=None,
                cancel_on_discussion=cancel_on_discussion,
                strategy=UploadStrategy(
                    value=upload_strategy,
                ),
                allow_subpages=bool(child_docnames),
            )
            published_pages[docname] = page
            queue.extend((docname, child) for child in child_docnames)
            _LOGGER.info("Published page: '%s' (%s)", title, page.url)
    finally:
        session.close()


@runtime_checkable
class _ConfigRegistrar(Protocol):
    """The Sphinx configuration registration interface used by Notion."""

    def add_config_value(
        self,
        _name: str,
        _default: object,
        _rebuild: Literal[""],
        _types: tuple[type[object], ...],
        /,
    ) -> None:
        """Register a Notion configuration option."""
        ...


@beartype
def _register_notion_config(*, registrar: _ConfigRegistrar) -> None:
    """Register the Notion configuration options."""
    disabled_default = False
    registrar.add_config_value("notion_publish", disabled_default, "", (bool,))
    registrar.add_config_value("notion_parent_page_id", None, "", (str,))
    registrar.add_config_value("notion_parent_database_id", None, "", (str,))
    registrar.add_config_value("notion_page_title", None, "", (str,))
    registrar.add_config_value("notion_page_icon", None, "", (str,))
    registrar.add_config_value("notion_page_cover_url", None, "", (str,))
    registrar.add_config_value(
        "notion_cancel_on_discussion", disabled_default, "", (bool,)
    )
    registrar.add_config_value(
        "notion_upload_strategy", UploadStrategy.DIFF.value, "", (str,)
    )
    registrar.add_config_value(
        "notion_notification_mode", NotificationMode.DEFAULT.value, "", (str,)
    )
    registrar.add_config_value("notion_page_id", None, "", (str,))
    registrar.add_config_value(
        "notion_api_base_url", "https://api.notion.com", "", (str,)
    )


@beartype
def setup(app: Sphinx) -> ExtensionMetadata:
    """Add the builder to Sphinx."""
    app.add_builder(builder=NotionBuilder)
    app.add_directive(name="notion-html", cls=_NotionHtmlDirective)
    app.set_translator(name="notion", translator_class=NotionTranslator)

    _register_notion_config(registrar=app)

    _ = app.connect(event="config-inited", callback=_validate_notion_config)
    _ = app.connect(
        event="config-inited",
        callback=_register_strike_node_handlers,
    )

    _ = app.connect(
        event="builder-inited",
        callback=_notion_register_pdf_include_directive,
    )

    _ = app.connect(
        event="builder-inited",
        callback=_notion_register_link_to_page_directive,
    )

    _ = app.connect(
        event="builder-inited",
        callback=_notion_register_file_directive,
    )

    _ = app.connect(
        event="builder-inited",
        callback=_notion_register_mention_roles,
    )

    _ = app.connect(event="builder-inited", callback=_make_static_dir)

    app.add_event(name="notion-publish-session")
    _ = app.connect(event="build-finished", callback=publish_to_notion)

    app.add_node(
        node=_MentionUserNode,
        html=(_visit_mention_user_node_html, None),
    )
    app.add_node(
        node=_MentionPageNode,
        html=(_visit_mention_page_node_html, None),
    )
    app.add_node(
        node=_MentionDatabaseNode,
        html=(_visit_mention_database_node_html, None),
    )
    app.add_node(
        node=_MentionDateNode,
        html=(_visit_mention_date_node_html, None),
    )

    return {
        "parallel_read_safe": True,
        "version": version(distribution_name="sphinx-notionbuilder"),
    }

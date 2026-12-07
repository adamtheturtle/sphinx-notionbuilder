"""Integration tests for the Sphinx Notion Builder functionality."""

import base64
import datetime as dt
import json
import re
import textwrap
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from uuid import UUID

import anstrip
import pytest
import ultimate_notion.blocks as uno_blocks
from beartype import beartype
from docutils import nodes
from sphinx.errors import SphinxError
from sphinx.testing.util import SphinxTestApp
from ultimate_notion import Emoji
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


@beartype
def _assert_rst_converts_to_notion_objects(
    *,
    rst_content: str,
    expected_blocks: Sequence[Block],
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    extensions: tuple[str, ...],
    conf_py_content: str,
    expected_warnings: Collection[str],
    confoverrides: dict[str, object] | None,
) -> SphinxTestApp:
    """
    ReStructuredText content converts to expected Notion objects via
    Sphinx
    build process.
    """
    confoverrides = {} if confoverrides is None else confoverrides
    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)

    _ = (srcdir / "conf.py").write_text(data=conf_py_content)

    cleaned_content = textwrap.dedent(text=rst_content).strip()
    _ = (srcdir / "index.rst").write_text(data=cleaned_content)

    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="notion",
        confoverrides={"extensions": list(extensions)} | confoverrides,
    )
    app.build()
    assert app.statuscode == 0

    warning_output = app.warning.getvalue()
    ansi_stripped_warning_output = anstrip.strip(string=warning_output)
    warnings = [
        item.strip()
        for item in ansi_stripped_warning_output.split(sep="WARNING: ")
        if item.strip() != ""
    ]
    assert list(expected_warnings) == warnings

    output_file = app.outdir / "index.json"
    with output_file.open(encoding="utf-8") as f:
        generated_json: object = json.load(fp=f)

    expected_json = [
        serialize_block_with_children(block=expected_object)
        for expected_object in expected_blocks
    ]

    assert generated_json == expected_json
    return app


def test_single_paragraph(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Single paragraph becomes Notion paragraph block."""
    rst_content = """
        This is a simple paragraph for testing.
    """

    expected_blocks = [
        UnoParagraph(text=text(text="This is a simple paragraph for testing."))
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_rubric(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Rubric directive becomes bold paragraph (informal heading not in any
    table
    of contents).
    """
    rst_content = """
        .. rubric:: This is a rubric heading

        Rubrics are informal headings.

        .. rubric:: Another Rubric

        They are used by autodoc for section headers.
    """

    expected_blocks = [
        UnoParagraph(text=text(text="This is a rubric heading", bold=True)),
        UnoParagraph(text=text(text="Rubrics are informal headings.")),
        UnoParagraph(text=text(text="Another Rubric", bold=True)),
        UnoParagraph(
            text=text(text="They are used by autodoc for section headers.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_rubric_with_inline_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Rubric with inline formatting preserves bold, italic, and code
    styles.
    """
    rst_content = """
        .. rubric:: A rubric with ``code`` and *italic*
    """

    rubric_text = (
        text(text="A rubric with ", bold=True)
        + text(text="code", bold=True, code=True)
        + text(text=" and ", bold=True)
        + text(text="italic", bold=True, italic=True)
    )

    expected_blocks = [
        UnoParagraph(text=rubric_text),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_notion_link_to_page(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``notion-link-to-page`` directives become Notion link-to-page
    blocks.
    """
    test_page_id = "12345678-1234-1234-1234-123456789abc"

    rst_content = f"""
        .. notion-link-to-page:: {test_page_id}
    """

    page_ref = PageRef(page_id=UUID(hex=test_page_id))
    obj_link_to_page = ObjLinkToPage(link_to_page=page_ref)
    expected_blocks = [
        UnoLinkToPage.wrap_obj_ref(obj_link_to_page),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_notion_link_to_page_with_content_around(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``notion-link-to-page`` directive works with surrounding
    content.
    """
    test_page_id = "87654321-4321-4321-4321-cba987654321"

    rst_content = f"""
        This is a paragraph before.

        .. notion-link-to-page:: {test_page_id}

        This is a paragraph after.
    """

    page_ref = PageRef(page_id=UUID(hex=test_page_id))
    obj_link_to_page = ObjLinkToPage(link_to_page=page_ref)
    expected_blocks = [
        UnoParagraph(text=text(text="This is a paragraph before.")),
        UnoLinkToPage.wrap_obj_ref(obj_link_to_page),
        UnoParagraph(text=text(text="This is a paragraph after.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_notion_link_to_page_html_output(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``notion-link-to-page`` directive with HTML builder creates a
    link.
    """
    test_page_id = "12345678-1234-1234-1234-123456789abc"
    rst_content = f"""
        .. notion-link-to-page:: {test_page_id}
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(data=rst_content)
    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="html",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    app.build()
    assert app.statuscode == 0
    index_html = (tmp_path / "build" / "html" / "index.html").read_text()
    expected_url = f"https://www.notion.so/{test_page_id}"
    assert expected_url in index_html


def test_multiple_paragraphs(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Multiple paragraphs become separate Notion paragraph blocks."""
    rst_content = """
        First paragraph with some text.

        Second paragraph with different content.

        Third paragraph to test multiple blocks.
    """

    expected_blocks = [
        UnoParagraph(text=text(text="First paragraph with some text.")),
        UnoParagraph(
            text=text(text="Second paragraph with different content.")
        ),
        UnoParagraph(
            text=text(text="Third paragraph to test multiple blocks.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_centered_text(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Centered directives become paragraphs with formatting preserved."""
    rst_content = """
        .. centered:: Important **bold** and *italic* announcement
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:1:",
        (
            "Centered alignment cannot be represented by the Notion builder. "
            "Rendering as a normal paragraph. [notion.unsupported_layout]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(
            text=(
                text(text="Important ")
                + text(text="bold", bold=True)
                + text(text=" and ")
                + text(text="italic", italic=True)
                + text(text=" announcement")
            )
        )
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_inline_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Inline formatting (bold, italic, code) becomes rich text
    annotations.
    """
    rst_content = """
        This is **bold** and *italic* and ``inline code``.
    """

    normal_text = text(text="This is ")
    bold_text = text(text="bold", bold=True)
    normal_text2 = text(text=" and ")
    italic_text = text(text="italic", italic=True)
    normal_text3 = text(text=" and ")
    code_text = text(text="inline code", code=True)
    normal_text4 = text(text=".")

    combined_text = (
        normal_text
        + bold_text
        + normal_text2
        + italic_text
        + normal_text3
        + code_text
        + normal_text4
    )

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_subscript_and_superscript(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Subscript and superscript roles render as plain text with
    warnings.
    """
    rst_content = r"""
        Water is H\ :sub:`2`\ O and the area is x\ :sup:`2`.
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:1:",
        (
            "Subscript text cannot be vertically positioned by the Notion "
            "builder. Rendering as plain text. [notion.unsupported_inline]\n"
            f"{index_rst}:1:"
        ),
        (
            "Superscript text cannot be vertically positioned by the Notion "
            "builder. Rendering as plain text. [notion.unsupported_inline]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(text=text(text="Water is H2O and the area is x2.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_subscript_and_superscript_preserve_child_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Subscript and superscript preserve nested rich text formatting."""
    conf_py_content = textwrap.dedent(
        text="""
        from docutils import nodes

        def setup(app):
            def nested_subscript(
                name, rawtext, text, lineno, inliner, options={}, content=[]
            ):
                del name, lineno, inliner, options, content
                node = nodes.subscript(rawtext)
                node += nodes.strong(rawtext, text)
                return [node], []

            def nested_superscript(
                name, rawtext, text, lineno, inliner, options={}, content=[]
            ):
                del name, lineno, inliner, options, content
                node = nodes.superscript(rawtext)
                node += nodes.emphasis(rawtext, text)
                return [node], []

            app.add_role('nested-sub', nested_subscript)
            app.add_role('nested-sup', nested_superscript)
    """
    )
    rst_content = """
        Nested :nested-sub:`bold` and :nested-sup:`italic` text.
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:1:",
        (
            "Subscript text cannot be vertically positioned by the Notion "
            "builder. Rendering as plain text. [notion.unsupported_inline]\n"
            f"{index_rst}:1:"
        ),
        (
            "Superscript text cannot be vertically positioned by the Notion "
            "builder. Rendering as plain text. [notion.unsupported_inline]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(
            text=(
                text(text="Nested ")
                + text(text="bold", bold=True)
                + text(text=" and ")
                + text(text="italic", italic=True)
                + text(text=" text.")
            )
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        conf_py_content=conf_py_content,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        confoverrides=None,
    )


def test_single_heading(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Single heading becomes Heading 1 block."""
    rst_content = """
        Main Title
        ==========
    """

    expected_blocks = [
        UnoHeading1(text=text(text="Main Title")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_document_metadata(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Document metadata renders before the document body."""
    rst_content = """
        :orphan:
        :Authors: Ada Lovelace; Grace Hopper
        :Version: 2.0
        :Date: 2026-07-16

        Design Notes
        ============

        Body text.
    """

    authors_item = UnoBulletedItem(text=text(text="Authors", bold=True))
    _ = authors_item.append(
        blocks=[UnoParagraph(text=text(text="Ada Lovelace, Grace Hopper"))]
    )
    version_item = UnoBulletedItem(text=text(text="Version", bold=True))
    _ = version_item.append(blocks=[UnoParagraph(text=text(text="2.0"))])
    date_item = UnoBulletedItem(text=text(text="Date", bold=True))
    _ = date_item.append(blocks=[UnoParagraph(text=text(text="2026-07-16"))])

    expected_blocks = [
        authors_item,
        version_item,
        date_item,
        UnoHeading1(text=text(text="Design Notes")),
        UnoParagraph(text=text(text="Body text.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_multiple_heading_levels(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Multiple heading levels become appropriate Notion heading
    blocks.
    """
    rst_content = """
        Main Title
        ==========

        Content under main title.

        Section Title
        -------------

        Content under section.

        Subsection Title
        ~~~~~~~~~~~~~~~~

        Content under subsection.

        Sub-subsection Title
        ^^^^^^^^^^^^^^^^^^^^

        Content under sub-subsection.
    """

    expected_blocks = [
        UnoHeading1(text=text(text="Main Title")),
        UnoParagraph(text=text(text="Content under main title.")),
        UnoHeading2(text=text(text="Section Title")),
        UnoParagraph(text=text(text="Content under section.")),
        UnoHeading3(text=text(text="Subsection Title")),
        UnoParagraph(text=text(text="Content under subsection.")),
        UnoHeading4(text=text(text="Sub-subsection Title")),
        UnoParagraph(text=text(text="Content under sub-subsection.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_heading_with_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Headings with inline formatting become rich text in heading
    blocks.
    """
    rst_content = """
        **Bold** and *Italic* Title
        ============================
    """

    bold_text = text(text="Bold", bold=True)
    normal_text = text(text=" and ")
    italic_text = text(text="Italic", italic=True)
    normal_text2 = text(text=" Title")

    combined_text = bold_text + normal_text + italic_text + normal_text2

    expected_heading = UnoHeading1(text=combined_text)

    expected_blocks = [
        expected_heading,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_simple_link(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Simple links become rich text with href attributes."""
    rst_content = """
        This paragraph contains a `link to example <https://example.com>`_.
    """

    normal_text1 = text(text="This paragraph contains a ")
    link_text = text(text="link to example", href="https://example.com")
    normal_text2 = text(text=".")

    combined_text = normal_text1 + link_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_multiple_links(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Multiple links in a paragraph become separate rich text
    segments.
    """
    # Write proper rST content to file to avoid Python string escaping issues
    rst_file = tmp_path / "test_content.rst"
    content = (
        "Visit `Google <https://google.com>`_ and "
        "`GitHub <https://github.com>`_\ntoday."
    )
    _ = rst_file.write_text(data=content)
    rst_content = rst_file.read_text()

    normal_text1 = text(text="Visit ")
    link_text1 = text(text="Google", href="https://google.com")
    normal_text2 = text(text=" and ")
    link_text2 = text(text="GitHub", href="https://github.com")
    normal_text3 = text(text="\ntoday.")

    combined_text = (
        normal_text1 + link_text1 + normal_text2 + link_text2 + normal_text3
    )

    expected_paragraph = UnoParagraph(text=combined_text)
    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_citations(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Citation references and formatted bibliography entries render."""
    rst_content = """
        The algorithm is described in [SMITH2024]_ and again [SMITH2024]_.
        See [DOE2023]_.

        .. [SMITH2024] Smith, A. (2024). *Example Paper*.
        .. [DOE2023] Doe, J. (2023). ``Other Work``.
    """

    reference_paragraph = UnoParagraph(
        text=(
            text(text="The algorithm is described in ")
            + text(text="[SMITH2024]")
            + text(text=" and again ")
            + text(text="[SMITH2024]")
            + text(text=".\nSee ")
            + text(text="[DOE2023]")
            + text(text=".")
        )
    )

    smith_item = UnoBulletedItem(text=text(text="[SMITH2024]", bold=True))
    _ = smith_item.append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Smith, A. (2024). ")
                    + text(text="Example Paper", italic=True)
                    + text(text=".")
                )
            )
        ]
    )

    doe_item = UnoBulletedItem(text=text(text="[DOE2023]", bold=True))
    _ = doe_item.append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Doe, J. (2023). ")
                    + text(text="Other Work", code=True)
                    + text(text=".")
                )
            )
        ]
    )

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[reference_paragraph, smith_item, doe_item],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_footnotes(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Auto, explicit, and named footnotes retain references and
    bodies.
    """
    rst_content = """
        Auto [#]_. Explicit [1]_. Named [#note]_ and again [#note]_.

        .. [#] Auto *body*.
        .. [1] Explicit body.
        .. [#note] Named ``body``.
    """

    reference_paragraph = UnoParagraph(
        text=(
            text(text="Auto ")
            + text(text="[2]")
            + text(text=". Explicit ")
            + text(text="[1]")
            + text(text=". Named ")
            + text(text="[3]")
            + text(text=" and again ")
            + text(text="[3]")
            + text(text=".")
        )
    )

    auto_item = UnoBulletedItem(text=text(text="[2]", bold=True))
    _ = auto_item.append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Auto ")
                    + text(text="body", italic=True)
                    + text(text=".")
                )
            )
        ]
    )

    explicit_item = UnoBulletedItem(text=text(text="[1]", bold=True))
    _ = explicit_item.append(
        blocks=[UnoParagraph(text=text(text="Explicit body."))]
    )

    named_item = UnoBulletedItem(text=text(text="[3]", bold=True))
    _ = named_item.append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Named ")
                    + text(text="body", code=True)
                    + text(text=".")
                )
            )
        ]
    )

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[
            reference_paragraph,
            auto_item,
            explicit_item,
            named_item,
        ],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_link_in_heading(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Links in headings become rich text with href attributes."""
    rst_content = """
        Check out `Notion API <https://developers.notion.com>`_
        ========================================================
    """

    normal_text1 = text(text="Check out ")
    link_text = text(text="Notion API", href="https://developers.notion.com")

    combined_text = normal_text1 + link_text

    expected_heading = UnoHeading1(text=combined_text)

    expected_blocks = [
        expected_heading,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_mixed_formatting_with_links(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Links mixed with other formatting preserve all annotations."""
    rst_content = """
        This has **bold** and a `link <https://example.com>`_ and *italic*.
    """

    normal_text1 = text(text="This has ")
    bold_text = text(text="bold", bold=True)
    normal_text2 = text(text=" and a ")
    link_text = text(text="link", href="https://example.com")
    normal_text3 = text(text=" and ")
    italic_text = text(text="italic", italic=True)
    normal_text4 = text(text=".")

    combined_text = (
        normal_text1
        + bold_text
        + normal_text2
        + link_text
        + normal_text3
        + italic_text
        + normal_text4
    )

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_unnamed_link_with_backticks(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Unnamed links with backticks become rich text with URL as display
    text.

    The display text excludes angle brackets from the URL.
    """
    rst_content = """
        Visit `<https://example.com>`_ for more information.
    """

    normal_text1 = text(text="Visit ")
    link_text = text(text="https://example.com", href="https://example.com")
    normal_text2 = text(text=" for more information.")

    combined_text = normal_text1 + link_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_simple_quote(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Block quotes become Notion Quote blocks."""
    rst_content = """
        Some content.

            This is a block quote.
    """
    expected_blocks = [
        UnoParagraph(text=text(text="Some content.")),
        UnoQuote(text=text(text="This is a block quote.")),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_multiline_quote(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Multi-line block quotes become single Notion Quote blocks with line
    breaks.
    """
    rst_content = """
        Some content.

            This is a multi-line
            block quote with
            multiple lines.
    """
    expected_blocks = [
        UnoParagraph(text=text(text="Some content.")),
        UnoQuote(
            text=text(
                text="This is a multi-line\nblock quote with\nmultiple lines."
            )
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_multi_paragraph_quote(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Block quotes with multiple paragraphs create Quote blocks with
    nested
    paragraph children.
    """
    rst_content = """
        Some content.

            This is the first paragraph
            with multiple lines
            in the quote.

            This is a second paragraph
            with **bold text** and multiple
            lines as well.
    """
    quote = UnoQuote(
        text=text(
            text="This is the first paragraph\nwith multiple lines\n"
            "in the quote."
        )
    )

    nested_paragraph = UnoParagraph(
        text=(
            text(text="This is a second paragraph\nwith ")
            + text(text="bold text", bold=True)
            + text(text=" and multiple\nlines as well.")
        )
    )

    _ = quote.append(blocks=[nested_paragraph])

    expected_blocks = [
        UnoParagraph(text=text(text="Some content.")),
        quote,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_attributed_quote(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Attributed block quotes retain their author after the quote
    text.
    """
    rst_content = """
        Some content.

            Documentation is a love letter that you write to your future self.

            -- Damian Conway
    """
    quote = UnoQuote(
        text=text(
            text="Documentation is a love letter that you write to your "
            "future self."
        )
    )
    _ = quote.append(blocks=[UnoParagraph(text=text(text="— Damian Conway"))])

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[
            UnoParagraph(text=text(text="Some content.")),
            quote,
        ],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_epigraph(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Epigraph directives retain their attribution."""
    rst_content = """
        .. epigraph::

           Documentation is a love letter that you write to your future self.

           -- Damian Conway
    """
    quote = UnoQuote(
        text=text(
            text="Documentation is a love letter that you write to your "
            "future self."
        )
    )
    _ = quote.append(blocks=[UnoParagraph(text=text(text="— Damian Conway"))])

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[quote],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_table_of_contents(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``contents`` directive becomes Notion TableOfContents block."""
    rst_content = """
        Introduction
        ============

        .. contents::

        First Section
        -------------

        Second Section
        --------------
    """
    expected_blocks = [
        UnoHeading1(text=text(text="Introduction")),
        UnoTableOfContents(),
        UnoHeading2(text=text(text="First Section")),
        UnoHeading2(text=text(text="Second Section")),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_topic_directive(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``topic`` directives become callout blocks with nested bodies."""
    rst_content = """
        .. topic:: Release *notes*

           This is the visible topic body.

           This is the second paragraph.
    """
    callout = UnoCallout(
        text=text(text="Release ") + text(text="notes", italic=True),
    )
    _ = callout.append(
        blocks=[
            UnoParagraph(text=text(text="This is the visible topic body.")),
            UnoParagraph(text=text(text="This is the second paragraph.")),
        ]
    )

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[callout],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_toctree_directive(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``toctree`` directive produces no output as it's for navigation
    structure.
    """
    rst_content = """
        Introduction
        ============

        .. toctree::
    """

    expected_blocks = [
        UnoHeading1(text=text(text="Introduction")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_compound_directive(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``compound`` directives preserve their visible child blocks."""
    rst_content = """
        Before.

        .. compound::

           This is the first compound paragraph.

           This is the second compound paragraph.

        After.
    """
    expected_blocks = [
        UnoParagraph(text=text(text="Before.")),
        UnoParagraph(text=text(text="This is the first compound paragraph.")),
        UnoParagraph(text=text(text="This is the second compound paragraph.")),
        UnoParagraph(text=text(text="After.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_simple_code_block(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Code blocks become Notion Code blocks with syntax highlighting."""
    rst_content = """
        .. code-block:: python

           def hello():
               print("Hello, world!")
    """
    expected_blocks = [
        UnoCode(
            text=text(text='def hello():\n    print("Hello, world!")'),
            language=CodeLang.PYTHON,
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_code_block_unknown_language(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Unknown languages fall back to plain text with a warning.

    The warning uses type='misc' and subtype='highlighting_failure' to
    match Sphinx's HTML builder behavior, allowing users to suppress it
    via suppress_warnings = ['misc.highlighting_failure'].
    """
    rst_content = """
        .. code-block:: xyzgarbage123

           some code here
           that uses a fake language
    """
    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:1:",
        (
            "Unknown Notion code block language 'xyzgarbage123'. "
            "Falling back to plain text. [misc.highlighting_failure]"
        ),
    ]
    expected_blocks = [
        UnoCode(
            text=text(text="some code here\nthat uses a fake language"),
            language=CodeLang.PLAIN_TEXT,
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_code_block_unknown_language_suppressed(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """The unknown language warning can be suppressed via
    suppress_warnings.

    This verifies that the warning uses the correct type='misc' and
    subtype='highlighting_failure' parameters, not just text that looks
    like it.
    """
    rst_content = """
        .. code-block:: xyzgarbage123

           some code here
           that uses a fake language
    """
    expected_blocks = [
        UnoCode(
            text=text(text="some code here\nthat uses a fake language"),
            language=CodeLang.PLAIN_TEXT,
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[],
        confoverrides={"suppress_warnings": ["misc.highlighting_failure"]},
        extensions=("sphinx_notion",),
        conf_py_content="",
    )


def test_code_block_unknown_language_with_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Captioned code blocks with unknown languages also emit warnings with
    location info.
    """
    rst_content = """
        .. literalinclude:: example.txt
           :language: xyzgarbage123
           :caption: My Caption
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)
    _ = (srcdir / "example.txt").write_text(data="some code here")
    _ = (srcdir / "conf.py").write_text(data="")

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:1:",
        (
            "Unknown Notion code block language 'xyzgarbage123'. "
            "Falling back to plain text. [misc.highlighting_failure]"
        ),
    ]
    expected_blocks = [
        UnoCode(
            text=text(text="some code here"),
            language=CodeLang.PLAIN_TEXT,
            caption=text(text="My Caption"),
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_code_block_language_mapping(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Various languages map to appropriate Notion code block
    languages.
    """
    rst_content = """
        .. code-block:: console

           $ pip install example

        .. code-block:: javascript

           console.log("hello");

        .. code-block:: bash

           echo "test"

        .. code-block:: text

           Some plain text

        .. code-block::

           Code with no language
    """
    expected_blocks = [
        UnoCode(
            text=text(text="$ pip install example"), language=CodeLang.SHELL
        ),
        UnoCode(
            text=text(text='console.log("hello");'),
            language=CodeLang.JAVASCRIPT,
        ),
        UnoCode(text=text(text='echo "test"'), language=CodeLang.BASH),
        UnoCode(
            text=text(text="Some plain text"), language=CodeLang.PLAIN_TEXT
        ),
        UnoCode(
            text=text(text="Code with no language"),
            language=CodeLang.PLAIN_TEXT,
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_production_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Grammar productions become an aligned plain-text code block."""
    rst_content = """
        .. productionlist::
           expression: `term` ("+" `term`)*
           term: `NUMBER`
           NUMBER: /[0-9]+/
    """

    expected_blocks = [
        UnoCode(
            text=text(
                text='expression ::= term ("+" term)*\n'
                "term       ::= NUMBER\n"
                "NUMBER     ::= /[0-9]+/"
            ),
            language=CodeLang.PLAIN_TEXT,
        )
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_flat_bullet_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Flat bullet lists become separate Notion BulletedItem blocks."""
    rst_content = """
        * First bullet point
        * Second bullet point
        * Third bullet point with longer text
    """
    expected_blocks = [
        UnoBulletedItem(text=text(text="First bullet point")),
        UnoBulletedItem(text=text(text="Second bullet point")),
        UnoBulletedItem(text=text(text="Third bullet point with longer text")),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_bullet_list_with_inline_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Bullet lists preserve inline formatting in rich text."""
    rst_content = """
        * This is **bold text** in a bullet
    """
    bullet = UnoBulletedItem(
        text=(
            text(text="This is ", bold=False, italic=False, code=False)
            + text(text="bold text", bold=True, italic=False, code=False)
            + text(text=" in a bullet", bold=False, italic=False, code=False)
        )
    )

    expected_blocks = [
        bullet,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames=("columns", "items"),
    argvalues=[
        (1, ("One", "Two", "Three")),
        (2, ("One", "Two", "Three")),
        (3, ("One", "Two", "Three", "Four", "Five")),
    ],
)
def test_horizontal_list(
    *,
    columns: int,
    items: tuple[str, ...],
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Horizontal lists flatten into bulleted items in source order."""
    list_items = "\n".join(f"   * {item}" for item in items)
    rst_content = f"""
.. hlist::
   :columns: {columns}

{list_items}
    """

    expected_warnings = [
        (
            "Horizontal list columns cannot be represented by the Notion "
            "builder. Flattening into a single bulleted list. "
            "[notion.unsupported_layout]"
        ),
    ]

    expected_blocks = [UnoBulletedItem(text=text(text=item)) for item in items]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames=("admonition_type", "emoji", "background_color", "message"),
    argvalues=[
        ("note", "📝", BGColor.BLUE, "This is an important note."),
        ("warning", "⚠️", BGColor.YELLOW, "This is a warning message."),
        ("tip", "💡", BGColor.GREEN, "This is a helpful tip."),
        ("attention", "👀", BGColor.YELLOW, "This requires your attention."),
        ("caution", "⚠️", BGColor.YELLOW, "This is a caution message."),
        ("danger", "🚨", BGColor.RED, "This is a danger message."),
        ("error", "❌", BGColor.RED, "This is an error message."),
        ("hint", "💡", BGColor.GREEN, "This is a helpful hint."),
        ("important", "❗", BGColor.RED, "This is important information."),
    ],
)
def test_admonition_single_line(
    *,
    admonition_type: str,
    emoji: str,
    background_color: BGColor,
    message: str,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Admonitions become Notion Callout blocks with appropriate icons and
    colors.
    """
    rst_content = f"""
        .. {admonition_type}:: {message}
    """

    callout = UnoCallout(
        text=text(text=message),
        icon=Emoji(emoji=emoji),
        color=background_color,
    )

    expected_blocks = [
        callout,
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames=("admonition_type", "emoji", "background_color"),
    argvalues=[
        ("note", "📝", BGColor.BLUE),
        ("warning", "⚠️", BGColor.YELLOW),
        ("tip", "💡", BGColor.GREEN),
    ],
)
def test_admonition_multiline(
    *,
    admonition_type: str,
    emoji: str,
    background_color: BGColor,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Admonitions with multiple paragraphs create nested blocks.

    The first paragraph becomes the callout text, and subsequent
    paragraphs become nested blocks within the callout.
    """
    rst_content = f"""
        .. {admonition_type}::
           This is the first paragraph of the {admonition_type}.

           This is the second paragraph that should be nested.
    """
    callout = UnoCallout(
        text=text(
            text=f"This is the first paragraph of the {admonition_type}."
        ),
        icon=Emoji(emoji=emoji),
        color=background_color,
    )

    nested_paragraph = UnoParagraph(
        text=text(text="This is the second paragraph that should be nested.")
    )

    _ = callout.append(blocks=[nested_paragraph])

    expected_blocks = [
        callout,
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_admonition_with_code_block(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Admonitions contain code blocks as nested children."""
    rst_content = """
        .. note::
           This note contains a code example.

           .. code-block:: python

              def hello():
                  print("Hello, world!")

           The code above demonstrates a simple function.
    """

    callout = UnoCallout(
        text=text(text="This note contains a code example."),
        icon=Emoji(emoji="📝"),
        color=BGColor.BLUE,
    )

    nested_code_block = UnoCode(
        text=text(text='def hello():\n    print("Hello, world!")'),
        language=CodeLang.PYTHON,
    )
    nested_paragraph = UnoParagraph(
        text=text(text="The code above demonstrates a simple function.")
    )

    _ = callout.append(blocks=[nested_code_block])
    _ = callout.append(blocks=[nested_paragraph])

    expected_blocks = [
        callout,
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_admonition_with_code_block_first(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Admonition with code block as first child creates empty callout
    text.

    When the first child is not a paragraph, the callout text remains
    empty.
    """
    rst_content = """
        .. note::

           .. code-block:: python

              def hello():
                  print("Hello, world!")

           This paragraph comes after the code block.
    """

    callout = UnoCallout(
        text=text(text=""),
        icon=Emoji(emoji="📝"),
        color=BGColor.BLUE,
    )

    nested_code_block = UnoCode(
        text=text(text='def hello():\n    print("Hello, world!")'),
        language=CodeLang.PYTHON,
    )
    nested_paragraph = UnoParagraph(
        text=text(text="This paragraph comes after the code block.")
    )

    _ = callout.append(blocks=[nested_code_block])
    _ = callout.append(blocks=[nested_paragraph])

    expected_blocks = [callout]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_admonition_with_bullet_points(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Bullet points appear within admonitions as nested blocks (issue
    #78).
    """
    rst_content = """
        .. note::

           This is an important note that demonstrates the note admonition
           support.

           * A
           * B
    """

    callout = UnoCallout(
        text=text(
            text="This is an important note that demonstrates the note "
            "admonition\nsupport."
        ),
        icon=Emoji(emoji="📝"),
        color=BGColor.BLUE,
    )

    bullet_a = UnoBulletedItem(text=text(text="A"))
    bullet_b = UnoBulletedItem(text=text(text="B"))

    _ = callout.append(blocks=[bullet_a])
    _ = callout.append(blocks=[bullet_b])

    expected_blocks = [
        callout,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_version_change_directives(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Version change directives preserve labels, formatting, and
    blocks.
    """
    rst_content = """
        .. versionadded:: 1.2
           Added *inline* body.

           * Nested added item.

        .. versionchanged:: 1.3
           Changed **inline** body.

        .. deprecated:: 1.4
           Deprecated body.

           Nested paragraph.
    """

    added = UnoCallout(
        text=(
            text(text="Added in version 1.2: Added ")
            + text(text="inline", italic=True)
            + text(text=" body.")
        ),
        icon=Emoji(emoji="🏷️"),
        color=BGColor.GRAY,
    )
    _ = added.append(
        blocks=[UnoBulletedItem(text=text(text="Nested added item."))]
    )

    changed = UnoCallout(
        text=(
            text(text="Changed in version 1.3: Changed ")
            + text(text="inline", bold=True)
            + text(text=" body.")
        ),
        icon=Emoji(emoji="🏷️"),
        color=BGColor.GRAY,
    )

    deprecated = UnoCallout(
        text=text(text="Deprecated since version 1.4: Deprecated body."),
        icon=Emoji(emoji="🏷️"),
        color=BGColor.GRAY,
    )
    _ = deprecated.append(
        blocks=[UnoParagraph(text=text(text="Nested paragraph."))]
    )

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[added, changed, deprecated],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_definition_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Definition lists become bulleted lists with terms and nested
    definitions.
    """
    rst_content = """
        Term 1
           Definition for term 1.

        Term 2
           Definition for term 2.
    """

    first_item = UnoBulletedItem(
        text=text(text="Term 1"),
    )
    _ = first_item.append(
        blocks=[UnoParagraph(text=text(text="Definition for term 1."))]
    )

    second_item = UnoBulletedItem(
        text=text(text="Term 2"),
    )
    _ = second_item.append(
        blocks=[UnoParagraph(text=text(text="Definition for term 2."))]
    )

    expected_blocks = [
        first_item,
        second_item,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_definition_list_multiline(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Definition lists with multiple paragraphs in definitions."""
    rst_content = """
        Term
           First paragraph of definition.

           Second paragraph of definition.
    """

    item = UnoBulletedItem(
        text=text(text="Term"),
    )
    _ = item.append(
        blocks=[UnoParagraph(text=text(text="First paragraph of definition."))]
    )
    _ = item.append(
        blocks=[
            UnoParagraph(text=text(text="Second paragraph of definition."))
        ]
    )

    expected_blocks = [
        item,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_definition_list_with_inline_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Definition list terms preserve inline formatting like code and
    emphasis.
    """
    rst_content = """
        ``code_term``
           Definition for code term.

        *emphasized* term
           Definition for emphasized term.
    """

    # Code term - code formatting preserved
    code_term_text = text(text="code_term", code=True)
    first_item = UnoBulletedItem(text=code_term_text)
    _ = first_item.append(
        blocks=[UnoParagraph(text=text(text="Definition for code term."))]
    )

    # Emphasized term - italic preserved
    emph_text = text(text="emphasized", italic=True)
    space_text = text(text=" term")
    second_item = UnoBulletedItem(text=emph_text + space_text)
    _ = second_item.append(
        blocks=[
            UnoParagraph(text=text(text="Definition for emphasized term."))
        ]
    )

    expected_blocks = [
        first_item,
        second_item,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_definition_list_with_classifier(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Definition lists with classifiers append italic classifiers to the
    term.
    """
    rst_content = """
        term : classifier
           Definition with classifier.
    """

    term_text = text(text="term")
    separator = text(text=" : ")
    classifier_text = text(text="classifier", italic=True)
    item = UnoBulletedItem(text=term_text + separator + classifier_text)
    _ = item.append(
        blocks=[UnoParagraph(text=text(text="Definition with classifier."))]
    )

    expected_blocks = [
        item,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_option_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Option aliases, arguments, and descriptions become bullets."""
    rst_content = """
        -h, --help  Show command help.
        -v, --verbose  Enable *verbose* logging.
        --output FILE  Write output to ``FILE``.
    """

    help_item = UnoBulletedItem(text=text(text="-h, --help", code=True))
    _ = help_item.append(
        blocks=[UnoParagraph(text=text(text="Show command help."))]
    )

    verbose_item = UnoBulletedItem(text=text(text="-v, --verbose", code=True))
    _ = verbose_item.append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Enable ")
                    + text(text="verbose", italic=True)
                    + text(text=" logging.")
                )
            )
        ]
    )

    output_item = UnoBulletedItem(text=text(text="--output FILE", code=True))
    _ = output_item.append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Write output to ")
                    + text(text="FILE", code=True)
                    + text(text=".")
                )
            )
        ]
    )

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[help_item, verbose_item, output_item],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_custom_field_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Custom fields preserve labels, formatting, and body paragraphs."""
    rst_content = """
        Project metadata:

        :Status: *Draft*
        :Owner: Documentation Team
        :Notes: First paragraph.

                Second paragraph with ``code``.

        The rest of the document follows.
    """

    status_item = UnoBulletedItem(text=text(text="Status", bold=True))
    _ = status_item.append(
        blocks=[UnoParagraph(text=text(text="Draft", italic=True))]
    )

    owner_item = UnoBulletedItem(text=text(text="Owner", bold=True))
    _ = owner_item.append(
        blocks=[UnoParagraph(text=text(text="Documentation Team"))]
    )

    notes_item = UnoBulletedItem(text=text(text="Notes", bold=True))
    _ = notes_item.append(
        blocks=[UnoParagraph(text=text(text="First paragraph."))]
    )
    _ = notes_item.append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Second paragraph with ")
                    + text(text="code", code=True)
                    + text(text=".")
                )
            )
        ]
    )

    expected_blocks = [
        UnoParagraph(text=text(text="Project metadata:")),
        status_item,
        owner_item,
        notes_item,
        UnoParagraph(text=text(text="The rest of the document follows.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_generic_admonition(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Generic admonitions set callout text to the first line of the
    callout.

    Generic admonitions require a title so are different from other
    admonitions.
    """
    rst_content = """
        .. admonition:: Important Information

           This is the first paragraph.

           This is the second paragraph.
    """

    callout = UnoCallout(
        text=text(text="Important Information"),
        icon=Emoji(emoji="💬"),
        color=BGColor.GRAY,
    )

    nested_paragraph1 = UnoParagraph(
        text=text(text="This is the first paragraph.")
    )
    nested_paragraph2 = UnoParagraph(
        text=text(text="This is the second paragraph.")
    )

    _ = callout.append(blocks=[nested_paragraph1])
    _ = callout.append(blocks=[nested_paragraph2])

    expected_blocks = [
        callout,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_nested_bullet_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Deeply nested bullet lists create hierarchical block structures."""
    rst_content = """
        * Top level item
        * Top level with children

          * Second level item
          * Second level with children

            * Third level item (now allowed!)

        * Another top level item
    """

    third_level_1 = UnoBulletedItem(
        text=text(text="Third level item (now allowed!)")
    )

    second_level_1 = UnoBulletedItem(text=text(text="Second level item"))
    second_level_2 = UnoBulletedItem(
        text=text(text="Second level with children")
    )

    top_level_1 = UnoBulletedItem(text=text(text="Top level item"))
    top_level_2 = UnoBulletedItem(text=text(text="Top level with children"))

    _ = second_level_2.append(blocks=[third_level_1])
    _ = top_level_2.append(blocks=[second_level_1])
    _ = top_level_2.append(blocks=[second_level_2])

    top_level_3 = UnoBulletedItem(text=text(text="Another top level item"))

    expected_blocks = [
        top_level_1,
        top_level_2,
        top_level_3,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_toolbox.collapse"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_flat_numbered_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Flat numbered lists become separate Notion NumberedItem blocks."""
    rst_content = """
        1. First numbered point
        2. Second numbered point
        3. Third numbered point with longer text
    """
    expected_blocks = [
        UnoNumberedItem(text=text(text="First numbered point")),
        UnoNumberedItem(text=text(text="Second numbered point")),
        UnoNumberedItem(
            text=text(text="Third numbered point with longer text")
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_numbered_list_with_inline_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Numbered lists preserve inline formatting in rich text."""
    rst_content = """
        1. This is **bold text** in a numbered list
    """
    numbered_item = UnoNumberedItem(
        text=(
            text(text="This is ", bold=False, italic=False, code=False)
            + text(text="bold text", bold=True, italic=False, code=False)
            + text(
                text=" in a numbered list",
                bold=False,
                italic=False,
                code=False,
            )
        )
    )

    expected_blocks = [
        numbered_item,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_nested_numbered_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Deeply nested numbered lists create hierarchical block
    structures.
    """
    rst_content = """
        1. Top level item
        2. Top level with children

           1. Second level item
           2. Second level with children

              1. Third level item (now allowed!)

        3. Another top level item
    """

    third_level_1 = UnoNumberedItem(
        text=text(text="Third level item (now allowed!)")
    )

    second_level_1 = UnoNumberedItem(text=text(text="Second level item"))
    second_level_2 = UnoNumberedItem(
        text=text(text="Second level with children")
    )

    top_level_1 = UnoNumberedItem(text=text(text="Top level item"))
    top_level_2 = UnoNumberedItem(text=text(text="Top level with children"))

    _ = second_level_2.append(blocks=[third_level_1])
    _ = top_level_2.append(blocks=[second_level_1])
    _ = top_level_2.append(blocks=[second_level_2])

    top_level_3 = UnoNumberedItem(text=text(text="Another top level item"))

    expected_blocks = [
        top_level_1,
        top_level_2,
        top_level_3,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_collapse_block(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``collapse`` directives become Notion ToggleItem blocks for
    expandable
    content.
    """
    rst_content = """
        .. collapse:: Click to *expand*

           This content is hidden by default.

           It supports **formatting**.
    """

    toggle_block = UnoToggleItem(
        text=text(text="Click to ") + text(text="expand", italic=True)
    )

    nested_para1 = UnoParagraph(
        text=text(text="This content is hidden by default.")
    )
    nested_para2 = UnoParagraph(
        text=(
            text(text="It supports ", bold=False)
            + text(text="formatting", bold=True)
            + text(text=".", bold=False)
        )
    )

    _ = toggle_block.append(blocks=[nested_para1])
    _ = toggle_block.append(blocks=[nested_para2])

    expected_blocks = [
        toggle_block,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_toolbox.collapse"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_tabs(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``tabs``/``tab`` directives become a Notion Tabs block."""
    rst_content = """
        .. tabs::

           .. tab:: Apple

              Apple is a fruit.

           .. tab:: Pear

              Pear content with **formatting**.

              A second pear paragraph.
    """

    tabs_block = UnoTabs(tabs=["Apple", "Pear"])
    _ = tabs_block[0].append(
        blocks=[UnoParagraph(text=text(text="Apple is a fruit."))]
    )
    _ = tabs_block[1].append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Pear content with ")
                    + text(text="formatting", bold=True)
                    + text(text=".")
                )
            ),
            UnoParagraph(text=text(text="A second pear paragraph.")),
        ]
    )

    expected_blocks = [tabs_block]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_tabs.tabs"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_sphinx_design_tabs(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``tab-set``/``tab-item`` directives become a Notion Tabs block."""
    rst_content = """
        .. tab-set::

           .. tab-item:: Apple

              Apple is a fruit.

           .. tab-item:: Pear

              Pear content with **formatting**.

              A second pear paragraph.
    """

    tabs_block = UnoTabs(tabs=["Apple", "Pear"])
    _ = tabs_block[0].append(
        blocks=[UnoParagraph(text=text(text="Apple is a fruit."))]
    )
    _ = tabs_block[1].append(
        blocks=[
            UnoParagraph(
                text=(
                    text(text="Pear content with ")
                    + text(text="formatting", bold=True)
                    + text(text=".")
                )
            ),
            UnoParagraph(text=text(text="A second pear paragraph.")),
        ]
    )

    expected_blocks = [tabs_block]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_design"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_simple_table(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Simple rST table becomes Notion Table block with header row."""
    rst_content = """
        +----------+----------+
        | Header 1 | Header 2 |
        +==========+==========+
        | Cell 1   | Cell 2   |
        +----------+----------+
        | Cell 3   | Cell 4   |
        |          |          |
        | Cell 3   | Cell 4   |
        +----------+----------+
    """

    table = UnoTable(n_rows=3, n_cols=2, header_row=True)
    # Header row
    table[0, 0] = text(text="Header 1")
    table[0, 1] = text(text="Header 2")
    # First data row
    table[1, 0] = text(text="Cell 1")
    table[1, 1] = text(text="Cell 2")
    # Second data row - now creates separate text segments for each paragraph
    table[2, 0] = text(text="Cell 3") + text(text="\n\n") + text(text="Cell 3")
    table[2, 1] = text(text="Cell 4") + text(text="\n\n") + text(text="Cell 4")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_table_colspan_duplicates_content(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Horizontally merged content fills every covered Notion cell."""
    rst_content = """
        +---+---+
        | A | B |
        +===+===+
        | merged|
        +---+---+
    """
    table = UnoTable(n_rows=2, n_cols=2, header_row=True)
    table[0, 0] = text(text="A")
    table[0, 1] = text(text="B")
    table[1, 0] = text(text="merged")
    table[1, 1] = text(text="merged")

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}::",
        (
            "Table cell spans cannot be represented by the Notion builder. "
            "Duplicating merged cell content across the covered cells. "
            "[notion.unsupported_table]"
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[table],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_table_rowspan_preserves_logical_columns(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Vertically merged content does not shift later cells."""
    rst_content = """
        +---+---+
        | A | B |
        +===+===+
        | X | Y |
        +   +---+
        |   | Z |
        +---+---+
    """
    table = UnoTable(n_rows=3, n_cols=2, header_row=True)
    table[0, 0] = text(text="A")
    table[0, 1] = text(text="B")
    table[1, 0] = text(text="X")
    table[1, 1] = text(text="Y")
    table[2, 0] = text(text="X")
    table[2, 1] = text(text="Z")

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}::",
        (
            "Table cell spans cannot be represented by the Notion builder. "
            "Duplicating merged cell content across the covered cells. "
            "[notion.unsupported_table]"
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[table],
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_table_without_header_row(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Table without heading row becomes Notion Table block with
    header_row=False.
    """
    rst_content = """
        +--------+--------+
        | Cell 1 | Cell 2 |
        +--------+--------+
        | Cell 3 | Cell 4 |
        +--------+--------+
    """
    table = UnoTable(n_rows=2, n_cols=2, header_row=False)
    table[0, 0] = text(text="Cell 1")
    table[0, 1] = text(text="Cell 2")
    table[1, 0] = text(text="Cell 3")
    table[1, 1] = text(text="Cell 4")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_table_inline_formatting(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Table headers and cells preserve inline formatting as rich text."""
    rst_content = """
        +----------------------+----------------------+
        | **Header Bold**      | *Header Italic*      |
        +======================+======================+
        | ``cell code``        | Normal cell          |
        +----------------------+----------------------+
    """

    table = UnoTable(n_rows=2, n_cols=2, header_row=True)

    table[0, 0] = text(text="Header Bold", bold=True)
    table[0, 1] = text(text="Header Italic", italic=True)

    table[1, 0] = text(text="cell code", code=True)
    table[1, 1] = text(text="Normal cell")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_table_cell_non_paragraph_error(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Table cells with non-paragraph content raise a clear error
    message.
    """
    rst_content = """
        +----------+----------+
        | Header 1 | Header 2 |
        +==========+==========+
        | Cell 1   | Cell 2   |
        +----------+----------+
        | Cell 3   | * Item 1 |
        |          | * Item 2 |
        +----------+----------+
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_message = (
        r"^Notion table cells can only contain paragraph content. "
        r"Found non-paragraph node: bullet_list on line 6 "
        rf"in {re.escape(pattern=str(object=index_rst))}.$"
    )
    with pytest.raises(expected_exception=ValueError, match=expected_message):
        _ = _assert_rst_converts_to_notion_objects(
            rst_content=rst_content,
            expected_blocks=[],
            make_app=make_app,
            tmp_path=tmp_path,
            expected_warnings=(),
            extensions=("sphinx_notion",),
            conf_py_content="",
            confoverrides=None,
        )


def test_simple_image(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``image`` directives become Notion Image blocks with URL."""
    rst_content = """
        .. image:: https://www.example.com/path/to/image.png
    """

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url="https://www.example.com/path/to/image.png")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_image_with_alt_text_only(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``image`` directives with only alt text become Notion Image blocks
    without
    captions.
    """
    rst_content = """
        .. image:: https://www.example.com/path/to/image.png
           :alt: Example image
    """

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url="https://www.example.com/path/to/image.png"),
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_image_with_target(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Linked images preserve their target in a linked caption."""
    image_url = "https://example.com/thumbnail.png"
    target_url = "https://example.com/full-size.png"
    rst_content = f"""
        .. image:: {image_url}
           :target: {target_url}
    """

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url=image_url),
            caption=(
                text(text="Target: ") + text(text=target_url, href=target_url)
            ),
        )
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[
            f"{tmp_path / 'src' / 'index.rst'}::",
            (
                "Image targets cannot be represented as clickable Notion "
                "images. Preserving the target URL in the image caption. "
                "[notion.unsupported_image]"
            ),
        ],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_literalinclude_without_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``literalinclude`` directives without captions become code
    blocks.
    """
    rst_content = """
        .. literalinclude:: conf.py
           :language: python
    """

    conf_py_content = textwrap.dedent(
        text="""
        def hello():
            print("Hello from included file!")
        """,
    )

    expected_blocks = [
        UnoCode(
            text=text(text=conf_py_content),
            language=CodeLang.PYTHON,
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        conf_py_content=conf_py_content,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        confoverrides=None,
    )


def test_cross_reference_doc(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Cross-references render as plain text with a warning."""
    rst_content = """
        .. toctree::

           other

        See :doc:`other` for more details.
    """

    # Create the ``other.rst`` file so the ``:doc:`` reference resolves
    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)
    _ = (srcdir / "other.rst").write_text(
        data="Other document\n==============\n"
    )

    index_rst = srcdir / "index.rst"
    expected_warnings = [
        f"{index_rst}:5:",
        (
            "Cross-references are not supported by the Notion builder. "
            "Rendering as plain text. [ref.notion]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(text=text(text="See Other document for more details.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_ref(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:ref: cross-references render as plain text with a warning."""
    rst_content = """
        .. toctree::

           other

        See :ref:`my-label` for more details.
    """

    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)
    _ = (srcdir / "other.rst").write_text(
        data=".. _my-label:\n\nOther document\n==============\n"
    )

    index_rst = srcdir / "index.rst"
    expected_warnings = [
        f"{index_rst}:5:",
        (
            "Cross-references are not supported by the Notion builder. "
            "Rendering as plain text. [ref.notion]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(text=text(text="See Other document for more details.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_any(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:any: cross-references render as plain text with a warning."""
    rst_content = """
        .. toctree::

           other

        See :any:`other` for more details.
    """

    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)
    _ = (srcdir / "other.rst").write_text(
        data="Other document\n==============\n"
    )

    index_rst = srcdir / "index.rst"
    expected_warnings = [
        f"{index_rst}:5:",
        (
            "Cross-references are not supported by the Notion builder. "
            "Rendering as plain text. [ref.notion]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(text=text(text="See Other document for more details.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_download(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:download: references render as plain text with a warning."""
    rst_content = """
        Download :download:`conf.py` here.
    """

    srcdir = tmp_path / "src"
    index_rst = srcdir / "index.rst"

    expected_warnings = [
        f"{index_rst}:1:",
        (
            "Local file download references are not supported by the "
            "Notion builder. Rendering as plain text. [ref.notion]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(
            text=text(text="Download ")
            + text(
                text="conf.py",
                bold=False,
                italic=False,
                code=True,
            )
            + text(text=" here.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_download_external_url(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:download: references with external URLs render as linked text."""
    rst_content = """
        Download :download:`https://example.com/file.zip` here.
    """

    expected_warnings: list[str] = []

    expected_blocks = [
        UnoParagraph(
            text=text(text="Download ")
            + text(
                text="https://example.com/file.zip",
                href="https://example.com/file.zip",
                bold=False,
                italic=False,
                code=False,
            )
            + text(text=" here.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_numref(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``:numref:`` references render as plain text via style class
    handling.
    """
    rst_content = """
        .. _my-table:

        .. table:: My Table

           ====== ======
           Col1   Col2
           ====== ======
           A      B
           ====== ======

        See :numref:`my-table` for data.
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        (
            "Table has a title 'My Table' on line 3 in "
            f"{index_rst}, but Notion tables do not have titles.\n"
            f"{index_rst}:11:"
        ),
        (
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text. "
            "[ref.notion]"
        ),
    ]

    table = UnoTable(n_rows=2, n_cols=2, header_row=True)
    table[0, 0] = text(text="Col1")
    table[0, 1] = text(text="Col2")
    table[1, 0] = text(text="A")
    table[1, 1] = text(text="B")

    expected_blocks = [
        table,
        UnoParagraph(text=text(text="See Table 1 for data.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        confoverrides={"numfig": True},
        extensions=("sphinx_notion",),
        conf_py_content="",
    )


def test_cross_reference_keyword(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:keyword: references render as plain text."""
    rst_content = """
        .. _with:

        Keywords
        ========

        Test :keyword:`with` here.
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:6:",
        (
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text. "
            "[ref.notion]"
        ),
    ]

    expected_blocks = [
        UnoHeading1(text=text(text="Keywords")),
        UnoParagraph(
            text=text(text="Test ")
            + text(text="with", code=True)
            + text(text=" here.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_option(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:option: references render as plain text."""
    rst_content = """
        .. program:: myprogram

        .. option:: --verbose

           Enable verbose output.

        Test :option:`myprogram --verbose` here.
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:7:",
        (
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text. "
            "[ref.notion]"
        ),
    ]

    callout = UnoCallout(
        text=text(text="--verbose", code=True),
        icon=Emoji(emoji="📋"),
        color=BGColor.GRAY,
    )
    _ = callout.append(
        blocks=UnoParagraph(text=text(text="Enable verbose output."))
    )

    expected_blocks = [
        callout,
        UnoParagraph(
            text=text(text="Test ")
            + text(text="myprogram --verbose", code=True)
            + text(text=" here.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_envvar_unresolved(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``:envvar:`` without a directive renders as code text."""
    rst_content = """
        Test :envvar:`PATH` here.
    """

    expected_blocks = [
        UnoParagraph(
            text=text(text="Test ")
            + text(text="PATH", code=True)
            + text(text=" here.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_envvar_resolved(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``:envvar:`` with a directive renders as code text."""
    rst_content = """
        .. envvar:: PATH

           The system path.

        Test :envvar:`PATH` here.
    """

    envvar_callout = UnoCallout(
        text=text(text="PATH", code=True),
        icon=Emoji(emoji="📋"),
        color=BGColor.GRAY,
    )
    _ = envvar_callout.append(
        blocks=[UnoParagraph(text=text(text="The system path."))],
    )

    expected_blocks = [
        envvar_callout,
        UnoParagraph(
            text=text(text="Test ")
            + text(text="PATH", code=True)
            + text(text=" here.")
        ),
    ]

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:5:",
        (
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text. "
            "[ref.notion]"
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_confval(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``:confval:`` references render as plain text."""
    rst_content = """
        .. confval:: my_setting

           Description of the setting.

        See :confval:`my_setting` here.
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:5:",
        (
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text. "
            "[ref.notion]"
        ),
    ]

    confval_callout = UnoCallout(
        text=text(text="my_setting", code=True),
        icon=Emoji(emoji="📋"),
        color=BGColor.GRAY,
    )
    _ = confval_callout.append(
        blocks=[UnoParagraph(text=text(text="Description of the setting."))],
    )

    expected_blocks = [
        confval_callout,
        UnoParagraph(
            text=text(text="See ")
            + text(text="my_setting", code=True)
            + text(text=" here.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_cross_reference_token(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``:token:`` references render as code text."""
    rst_content = """
        Test :token:`expr` here.
    """

    expected_blocks = [
        UnoParagraph(
            text=text(text="Test ")
            + text(text="expr", code=True)
            + text(text=" here.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_literalinclude_with_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``literalinclude`` directives with captions become code blocks with
    formatted captions.
    """
    rst_content = """
        .. literalinclude:: conf.py
           :language: python
           :caption: **Example** Configuration File
    """

    conf_py_content = textwrap.dedent(
        text="""
        def hello():
            print("Hello from included file!")
        """,
    )

    # Create caption with bold text
    bold_text = text(text="Example", bold=True)
    normal_text = text(text=" Configuration File")
    caption_with_bold = bold_text + normal_text

    expected_blocks = [
        UnoCode(
            text=text(text=conf_py_content),
            language=CodeLang.PYTHON,
            caption=caption_with_bold,
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        conf_py_content=conf_py_content,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        confoverrides=None,
    )


def test_heading_level_5_error(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Heading level 5+ raises a clear error message."""
    rst_content = """
        Main Title
        ==========

        Section Title
        -------------

        Subsection Title
        ~~~~~~~~~~~~~~~~

        Sub-subsection Title
        ^^^^^^^^^^^^^^^^^^^^

        Sub-sub-subsection Title
        ''''''''''''''''''''''''

        Content under sub-sub-subsection.
    """

    index_rst = tmp_path / "src" / "index.rst"
    expected_message = (
        r"^Notion only supports heading levels 1-4, but found heading level 5 "
        rf"on line 14 in {re.escape(pattern=str(object=index_rst))}.$"
    )
    with pytest.raises(
        expected_exception=ValueError,
        match=expected_message,
    ):
        _ = _assert_rst_converts_to_notion_objects(
            rst_content=rst_content,
            expected_blocks=[],
            make_app=make_app,
            tmp_path=tmp_path,
            expected_warnings=(),
            extensions=("sphinx_notion",),
            conf_py_content="",
            confoverrides=None,
        )


def test_local_image_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Local image files are converted to file:// URLs in the JSON
    output.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    test_image_path = srcdir / "test_image.png"
    png_data = base64.b64decode(
        s="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    )
    _ = test_image_path.write_bytes(data=png_data)

    rst_content = """
        .. image:: test_image.png
    """

    expected_blocks = [
        UnoImage(file=ExternalFile(url=test_image_path.as_uri())),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_simple_video(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``video`` directives become Notion Video blocks with URL."""
    rst_content = """
        .. video:: https://www.example.com/path/to/video.mp4
    """

    expected_blocks = [
        UnoVideo(
            file=ExternalFile(url="https://www.example.com/path/to/video.mp4")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinxcontrib.video", "sphinx_notion"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_video_with_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Video directives with captions include the caption in the Notion
    Video
    block.
    """
    rst_content = """
        .. video:: https://www.example.com/path/to/video.mp4
           :caption: Example video
    """

    expected_blocks = [
        UnoVideo(
            file=ExternalFile(url="https://www.example.com/path/to/video.mp4"),
            caption=text(text="Example video"),
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinxcontrib.video", "sphinx_notion"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_local_video_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Local video files are converted to file:// URLs in the JSON
    output.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    test_video_path = srcdir / "test_video.mp4"
    # Create a minimal MP4 file (just some dummy data)
    _ = test_video_path.write_bytes(data=b"fake mp4 content")

    rst_content = """
        .. video:: test_video.mp4
    """

    expected_blocks = [
        UnoVideo(file=ExternalFile(url=test_video_path.as_uri())),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinxcontrib.video"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_simple_audio(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``audio`` directives become Notion Audio blocks with URL."""
    rst_content = """
        .. audio:: https://www.example.com/path/to/audio.mp3
    """

    expected_blocks = [
        UnoAudio(
            file=ExternalFile(url="https://www.example.com/path/to/audio.mp3")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "atsphinx.audioplayer"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_local_audio_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Local audio files are converted to file:// URLs in the JSON
    output.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    test_audio_path = srcdir / "test_audio.mp3"
    # Create a minimal MP3 file (just some dummy data)
    _ = test_audio_path.write_bytes(data=b"fake mp3 content")

    rst_content = """
        .. audio:: test_audio.mp3
    """

    expected_blocks = [
        UnoAudio(file=ExternalFile(url=test_audio_path.as_uri())),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "atsphinx.audioplayer"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_strikethrough_text(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Strikethrough text using ``sphinxnotes-strike`` becomes rich text
    with
    strikethrough formatting.

    See https://github.com/sphinx-toolbox/sphinxnotes-strike.
    """
    rst_content = """
        This text has :strike:`strikethrough` formatting.

        This text has :del:`strikethrough` formatting.
    """

    normal_text1 = text(text="This text has ")
    strikethrough_text = text(text="strikethrough", strikethrough=True)
    normal_text2 = text(text=" formatting.")

    combined_text = normal_text1 + strikethrough_text + normal_text2

    expected_blocks = [
        UnoParagraph(text=combined_text),
        UnoParagraph(text=combined_text),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=(
            "sphinxnotes.strike",
            "sphinx_notion",
        ),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_comment_ignored(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Comments in reStructuredText are ignored and do not appear in
    output.
    """
    rst_content = """
        This is a paragraph with content.

        .. This is a comment that should be ignored.
           It can span multiple lines.

        This is another paragraph after the comment.
    """

    expected_blocks = [
        UnoParagraph(text=text(text="This is a paragraph with content.")),
        UnoParagraph(
            text=text(text="This is another paragraph after the comment.")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_list_table_header_one_allowed(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    List table with header-rows option other than 0 raises
    ValueError.
    """
    rst_content = """
        .. list-table::
           :header-rows: 1

           * - Header 1
             - Header 2
           * - Cell 1
             - Cell 2
    """

    table = UnoTable(n_rows=2, n_cols=2, header_row=True)
    table[0, 0] = text(text="Header 1")
    table[0, 1] = text(text="Header 2")
    table[1, 0] = text(text="Cell 1")
    table[1, 1] = text(text="Cell 2")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_list_table_header_rows_zero_allowed(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """List table with header-rows: 0 should be allowed and processed."""
    rst_content = """
        .. list-table::
           :header-rows: 0

           * - Cell 1
             - Cell 2
    """

    table = UnoTable(n_rows=1, n_cols=2, header_row=False)
    table[0, 0] = text(text="Cell 1")
    table[0, 1] = text(text="Cell 2")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_list_table_header_maximum_one_allowed(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    List table with header-rows option other than 0 or 1 emits a
    warning.
    """
    rst_content = """
        .. list-table::
           :header-rows: 2

           * - Header a 1
             - Header a 2
           * - Header b 1
             - Header b 2
           * - Cell a 1
             - Cell a 2
    """

    expected_warning = (
        "Tables with multiple header rows are not supported. "
        f"First header row is on line 4 in {tmp_path / 'src' / 'index.rst'}, "
        "last header row is on line 6"
    )

    table = UnoTable(n_rows=3, n_cols=2, header_row=True)
    table[0, 0] = text(text="Header a 1")
    table[0, 1] = text(text="Header a 2")
    table[1, 0] = text(text="Header b 1")
    table[1, 1] = text(text="Header b 2")
    table[2, 0] = text(text="Cell a 1")
    table[2, 1] = text(text="Cell a 2")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[expected_warning],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_list_table_stub_columns_one(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    List table with :stub-columns: 1 creates table with header
    column.
    """
    rst_content = """
        .. list-table::
           :header-rows: 1
           :stub-columns: 1

           * - Header 1
             - Header 2
             - Header 3
           * - Row 1, Col 1
             - Row 1, Col 2
             - Row 1, Col 3
           * - Row 2, Col 1
             - Row 2, Col 2
             - Row 2, Col 3
    """

    table = UnoTable(n_rows=3, n_cols=3, header_row=True, header_col=True)
    # Header row
    table[0, 0] = text(text="Header 1")
    table[0, 1] = text(text="Header 2")
    table[0, 2] = text(text="Header 3")
    # First data row
    table[1, 0] = text(text="Row 1, Col 1")
    table[1, 1] = text(text="Row 1, Col 2")
    table[1, 2] = text(text="Row 1, Col 3")
    # Second data row
    table[2, 0] = text(text="Row 2, Col 1")
    table[2, 1] = text(text="Row 2, Col 2")
    table[2, 2] = text(text="Row 2, Col 3")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_list_table_stub_columns_two(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """List table with :stub-columns: 2 emits a warning."""
    rst_content = """
        .. list-table::
           :header-rows: 1
           :stub-columns: 2

           * - Header 1
             - Header 2
             - Header 3
           * - Row 1, Col 1
             - Row 1, Col 2
             - Row 1, Col 3
           * - Row 2, Col 1
             - Row 2, Col 2
             - Row 2, Col 3
    """

    expected_warning = (
        "Tables with more than 1 stub column are not supported. "
        "Found 2 stub columns on table with first body row on line 8 in "
        f"{tmp_path / 'src' / 'index.rst'}."
    )

    table = UnoTable(n_rows=3, n_cols=3, header_row=True, header_col=True)
    table[0, 0] = text(text="Header 1")
    table[0, 1] = text(text="Header 2")
    table[0, 2] = text(text="Header 3")
    table[1, 0] = text(text="Row 1, Col 1")
    table[1, 1] = text(text="Row 1, Col 2")
    table[1, 2] = text(text="Row 1, Col 3")
    table[2, 0] = text(text="Row 2, Col 1")
    table[2, 1] = text(text="Row 2, Col 2")
    table[2, 2] = text(text="Row 2, Col 3")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[expected_warning],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_list_table_with_title_error(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    List table with title emits a warning since Notion tables do not
    have
    titles.
    """
    rst_content = """
        .. list-table:: My Table Title
           :header-rows: 1

           * - Header 1
             - Header 2
           * - Cell 1
             - Cell 2
    """

    expected_warning = (
        f"Table has a title 'My Table Title' on line 1 in "
        f"{tmp_path / 'src' / 'index.rst'}, "
        "but Notion tables do not have titles."
    )

    table = UnoTable(n_rows=2, n_cols=2, header_row=True)
    table[0, 0] = text(text="Header 1")
    table[0, 1] = text(text="Header 2")
    table[1, 0] = text(text="Cell 1")
    table[1, 1] = text(text="Cell 2")

    expected_blocks = [table]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[expected_warning],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames="extensions",
    argvalues=[
        ("sphinx_notion",),
        ("sphinx_notion", "sphinx_simplepdf"),
        ("sphinx_simplepdf", "sphinx_notion"),
    ],
)
def test_simple_pdf(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    extensions: tuple[str, ...],
) -> None:
    """``pdf-include`` directives become Notion PDF blocks with URL."""
    rst_content = """
        .. pdf-include:: https://www.example.com/path/to/document.pdf
    """

    expected_blocks = [
        uno_blocks.PDF(
            file=ExternalFile(
                url="https://www.example.com/path/to/document.pdf"
            )
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=extensions,
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_pdf_with_options(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """PDF directives with options (width, height) are processed correctly."""
    rst_content = """
        .. pdf-include:: https://www.example.com/path/to/document.pdf
           :width: 50%
           :height: 300px
    """

    expected_blocks = [
        uno_blocks.PDF(
            file=ExternalFile(
                url="https://www.example.com/path/to/document.pdf"
            ),
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion",),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_local_pdf_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Local PDF files are converted to file:// URLs in the JSON
    output.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    test_pdf_path = srcdir / "test_document.pdf"
    # Create a minimal PDF file (just some dummy data)
    _ = test_pdf_path.write_bytes(data=b"fake pdf content")

    rst_content = """
        .. pdf-include:: test_document.pdf
    """

    expected_blocks = [
        uno_blocks.PDF(file=ExternalFile(url=test_pdf_path.as_uri())),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion",),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames="extensions",
    argvalues=[
        ("sphinx_notion", "sphinx_simplepdf"),
        ("sphinx_simplepdf", "sphinx_notion"),
    ],
)
def test_pdf_with_html(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    extensions: tuple[str, ...],
) -> None:
    """PDF directives with HTML output are processed correctly."""
    rst_content = """
        .. pdf-include:: https://www.example.com/path/to/document.pdf
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    test_pdf_path = srcdir / "test_document.pdf"
    # Create a minimal PDF file (just some dummy data)
    _ = test_pdf_path.write_bytes(data=b"fake pdf content")
    _ = (srcdir / "index.rst").write_text(data=rst_content)
    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="html",
        confoverrides={"extensions": list(extensions)},
    )
    app.build()
    assert app.statuscode == 0
    assert app.warning.getvalue() == ""
    index_html = (tmp_path / "build" / "html" / "index.html").read_text()
    expected_iframe = (
        "<iframe "
        'src="https://www.example.com/path/to/document.pdf" '
        'style="height: 400px; width: 100%">'
        "</iframe>"
    )
    assert expected_iframe in index_html


def test_colored_text(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Colored text from ``sphinxcontrib-text-styles`` becomes rich
    text.
    """
    rst_content = """
        This is :text-red:`red text` and :text-blue:`blue text` \
and :text-green:`green text`.
    """

    normal_text = text(text="This is ")
    red_text = text(text="red text", color=Color.RED)
    normal_text2 = text(text=" and ")
    blue_text = text(text="blue text", color=Color.BLUE)
    normal_text3 = text(text=" and ")
    green_text = text(text="green text", color=Color.GREEN)
    normal_text4 = text(text=".")

    combined_text = (
        normal_text
        + red_text
        + normal_text2
        + blue_text
        + normal_text3
        + green_text
        + normal_text4
    )

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinxcontrib_text_styles"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames=("role", "expected_color"),
    argvalues=[
        ("text-red", Color.RED),
        ("text-blue", Color.BLUE),
        ("text-green", Color.GREEN),
        ("text-yellow", Color.YELLOW),
        ("text-orange", Color.ORANGE),
        ("text-purple", Color.PURPLE),
        ("text-pink", Color.PINK),
        ("text-brown", Color.BROWN),
        ("text-gray", Color.GRAY),
        ("bg-red", BGColor.RED),
        ("bg-blue", BGColor.BLUE),
        ("bg-green", BGColor.GREEN),
        ("bg-yellow", BGColor.YELLOW),
        ("bg-orange", BGColor.ORANGE),
        ("bg-purple", BGColor.PURPLE),
        ("bg-pink", BGColor.PINK),
        ("bg-brown", BGColor.BROWN),
        ("bg-gray", BGColor.GRAY),
    ],
)
def test_individual_colors(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    role: str,
    expected_color: Color | BGColor,
) -> None:
    """Each supported color is converted correctly."""
    rst_content = f"""
        This is :{role}:`{role} text`.
    """

    normal_text = text(text="This is ")
    colored_text = text(
        text=f"{role} text",
        color=expected_color,
    )
    normal_text2 = text(text=".")

    combined_text = normal_text + colored_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinxcontrib_text_styles"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_text_styles_unsupported_color(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Unsupported colors from ``sphinxcontrib-text-styles`` emit warnings."""
    rst_content = """
        This is :text-cyan:`cyan text`.
    """

    expected_warning = (
        "Unsupported text style classes: text-cyan. "
        f"Text on line 1 in {tmp_path / 'src' / 'index.rst'} will be rendered "
        "without styling."
    )

    normal_text = text(text="This is ")
    cyan_text = text(text="cyan text")
    normal_text2 = text(text=".")

    combined_text = normal_text + cyan_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinxcontrib_text_styles"),
        expected_warnings=[expected_warning],
        conf_py_content="",
        confoverrides=None,
    )


def test_inline_node_without_classes(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Inline nodes without classes are handled as plain text."""
    # Using a custom role to create an inline node without classes
    conf_py_content = """
from docutils import nodes

def setup(app):
    app.add_role(
        'custom',
        lambda name, rawtext, text, lineno, inliner, options={}, content=[]:
            ([nodes.inline(rawtext, text)], [])
    )
    """

    rst_content = """
        This is :custom:`custom text`.
    """

    normal_text = text(text="This is ")
    custom_text = text(text="custom text")
    normal_text2 = text(text=".")

    combined_text = normal_text + custom_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        conf_py_content=conf_py_content,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        confoverrides=None,
    )


def test_text_styles_and_strike(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """There is no warning when using text styles and strike.

    This demonstrates a workaround for an issue where the extensions
    conflicted with each other.
    """
    rst_content = """
        This is :text-red:`red text` and :strike:`strikethrough text`.
    """

    normal_text = text(text="This is ")
    red_text = text(text="red text", color=Color.RED)
    normal_text2 = text(text=" and ")
    strikethrough_text = text(text="strikethrough text", strikethrough=True)
    normal_text3 = text(text=".")

    combined_text = (
        normal_text
        + red_text
        + normal_text2
        + strikethrough_text
        + normal_text3
    )

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=(
            "sphinx_notion",
            "sphinxcontrib_text_styles",
            "sphinxnotes.strike",
        ),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames=("role", "expected_text"),
    argvalues=[
        ("text-bold", text(text="text-bold text", bold=True)),
        ("text-italic", text(text="text-italic text", italic=True)),
        ("text-mono", text(text="text-mono text", code=True)),
        ("text-strike", text(text="text-strike text", strikethrough=True)),
        ("text-underline", text(text="text-underline text", underline=True)),
    ],
)
def test_additional_text_styles(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    role: str,
    expected_text: Text,
) -> None:
    """
    Additional text styles from the ``sphinxcontrib_text_styles``
    extension are
    supported.
    """
    rst_content = f"""
        This is :{role}:`{role} text`.
    """

    normal_text1 = text(text="This is ")
    normal_text2 = text(text=".")

    combined_text = normal_text1 + expected_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinxcontrib_text_styles"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_flat_task_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Flat task lists become separate Notion ToDoItem blocks."""
    rst_content = """
        .. task-list::

           - [ ] Unchecked task item
           - [x] Checked task item
           - [ ] Another unchecked task with **bold text**
    """
    expected_blocks = [
        UnoToDoItem(text=text(text="Unchecked task item"), checked=False),
        UnoToDoItem(text=text(text="Checked task item"), checked=True),
        UnoToDoItem(
            text=(
                text(text="Another unchecked task with ", bold=False)
                + text(text="bold text", bold=True)
            ),
            checked=False,
        ),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_immaterial.task_lists"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_bullet_list_with_nested_content(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Test that bullet lists can contain nested content like paragraphs
    and
    nested bullets.
    """
    rst_content = """
        * First bullet point

          This is a paragraph nested within a bullet list item.

          * Nested bullet point
          * Another nested bullet

        * Second bullet point

          Another nested paragraph.
    """

    first_bullet = UnoBulletedItem(text=text(text="First bullet point"))

    nested_paragraph = UnoParagraph(
        text=text(text="This is a paragraph nested within a bullet list item.")
    )
    _ = first_bullet.append(blocks=[nested_paragraph])

    nested_bullet_1 = UnoBulletedItem(text=text(text="Nested bullet point"))
    nested_bullet_2 = UnoBulletedItem(text=text(text="Another nested bullet"))
    _ = first_bullet.append(blocks=[nested_bullet_1])
    _ = first_bullet.append(blocks=[nested_bullet_2])

    second_bullet = UnoBulletedItem(text=text(text="Second bullet point"))

    nested_paragraph_2 = UnoParagraph(
        text=text(text="Another nested paragraph.")
    )
    _ = second_bullet.append(blocks=[nested_paragraph_2])

    expected_blocks = [
        first_bullet,
        second_bullet,
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_task_list_with_nested_content(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Task lists with nested content should create ToDoItem blocks with
    nested
    children.
    """
    rst_content = """
        .. task-list::

           - [ ] Task with nested content

             This is a paragraph nested within the task item.

             * A bullet point nested within the task item.
    """

    # Create the main task item
    task_item = UnoToDoItem(
        text=text(text="Task with nested content"), checked=False
    )

    # Add nested paragraph
    nested_paragraph = UnoParagraph(
        text=text(text="This is a paragraph nested within the task item.")
    )
    _ = task_item.append(blocks=[nested_paragraph])

    # Add nested bullet list
    nested_bullet = UnoBulletedItem(
        text=text(text="A bullet point nested within the task item.")
    )
    _ = task_item.append(blocks=[nested_bullet])

    expected_blocks = [task_item]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_immaterial.task_lists"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_nested_task_list(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Nested task lists should create nested ToDoItem blocks."""
    rst_content = """
        .. task-list::

           1. [x] Task A
           2. [ ] Task B

              .. task-list::

                  * [x] Task B1
                  * [x] Task B2
                  * [ ] Task B3

              A rogue paragraph.

              - A list item without a checkbox.
              - [ ] Another bullet point.

           3. [ ] Task C
    """
    # Create Task B with nested children (including the rogue paragraph)
    task_b = UnoToDoItem(text=text(text="Task B"), checked=False)
    _ = task_b.append(
        blocks=[UnoToDoItem(text=text(text="Task B1"), checked=True)]
    )
    _ = task_b.append(
        blocks=[UnoToDoItem(text=text(text="Task B2"), checked=True)]
    )
    _ = task_b.append(
        blocks=[UnoToDoItem(text=text(text="Task B3"), checked=False)]
    )
    # The rogue paragraph is nested within Task B
    # Note: The actual output has the text split across multiple rich text
    # segments
    rogue_paragraph = UnoParagraph(text=text(text="A rogue paragraph."))
    _ = task_b.append(blocks=[rogue_paragraph])

    # Regular bullet list items should be nested within Task B as bullet items
    regular_bullet = UnoBulletedItem(
        text=text(text="A list item without a checkbox.")
    )
    _ = task_b.append(blocks=[regular_bullet])

    # Another bullet item (has "[ ]" but should be treated as a bullet)
    another_bullet = UnoBulletedItem(
        text=text(text="[ ] Another bullet point.")
    )
    _ = task_b.append(blocks=[another_bullet])

    expected_blocks = [
        UnoToDoItem(text=text(text="Task A"), checked=True),
        task_b,
        UnoToDoItem(text=text(text="Task C"), checked=False),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_immaterial.task_lists"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_task_list_quote(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """A quote can exist within a task list."""
    rst_content = """
    .. task-list::

        1. [x] Task A
        2. [ ] Task B

          foo
    """

    # The actual processing creates a flat structure where the quote
    # becomes a separate quote block
    expected_blocks = [
        UnoToDoItem(text=text(text="Task A"), checked=True),
        UnoToDoItem(text=text(text="Task B"), checked=False),
        UnoQuote(text=text(text="foo")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_immaterial.task_lists"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_inline_single_backticks(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Reproduces a bug where we got confused by mismatching blocks."""
    rst_content = """
        A `B`
    """
    expected_blocks = [
        UnoParagraph(text=text(text="A ") + text(text="B", italic=True)),
    ]
    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_kbd_role(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """The ``:kbd:`` role creates keyboard input formatting.

    The ``:kbd:`` role splits keyboard shortcuts into separate segments,
    where each key is formatted as code but the + separator is not.
    """
    rst_content = """
        Press :kbd:`Ctrl+C` to copy and :kbd:`Ctrl+V` to paste.
    """

    normal_text1 = text(text="Press ")
    kbd_text1 = text(text="Ctrl", code=True)
    plus_text1 = text(text="+", code=False)
    kbd_text2 = text(text="C", code=True)
    normal_text2 = text(text=" to copy and ")
    kbd_text3 = text(text="Ctrl", code=True)
    plus_text2 = text(text="+", code=False)
    kbd_text4 = text(text="V", code=True)
    normal_text3 = text(text=" to paste.")

    combined_text = (
        normal_text1
        + kbd_text1
        + plus_text1
        + kbd_text2
        + normal_text2
        + kbd_text3
        + plus_text2
        + kbd_text4
        + normal_text3
    )

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_file_role(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """The ``:file:`` role creates file path formatting.

    File paths should be rendered as inline code.
    """
    rst_content = """
        Edit the :file:`config.py` file.
    """

    normal_text1 = text(text="Edit the ")
    file_text = text(text="config.py", code=True)
    normal_text2 = text(text=" file.")

    combined_text = normal_text1 + file_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_unsupported_node_types_in_rich_text(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Unsupported node types in rich text processing raise ValueError."""
    rst_content = """
        This is a test with :unsupported:`unsupported node`.
    """

    conf_py_content = """
from docutils import nodes

def setup(app):
    def unsupported_role(
        name, rawtext, text, lineno, inliner, options={}, content=[]
    ):  # noqa: PLR0913
        node = nodes.abbreviation(rawtext, text)
        return [node], []

    app.add_role('unsupported', unsupported_role)
    """
    expected_message = (
        r"^Unsupported node type within text: abbreviation on line 1 in "
        rf"{re.escape(pattern=str(object=tmp_path / 'src' / 'index.rst'))}\.$"
    )
    with pytest.raises(expected_exception=ValueError, match=expected_message):
        _ = _assert_rst_converts_to_notion_objects(
            rst_content=rst_content,
            expected_blocks=[],
            make_app=make_app,
            tmp_path=tmp_path,
            conf_py_content=conf_py_content,
            expected_warnings=(),
            extensions=("sphinx_notion",),
            confoverrides=None,
        )


@pytest.mark.parametrize(
    argnames=("rst_content", "node_name", "line_number_available"),
    argvalues=[
        (".. raw:: html\n\n   <hr width=50 size=10>", "raw", True),
        (
            ".. sidebar:: title\n\n   content",
            "sidebar",
            False,
        ),
    ],
)
def test_unsupported_node_types_in_process_node_to_blocks(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    rst_content: str,
    node_name: str,
    line_number_available: bool,
) -> None:
    """
    Unsupported node types in _process_node_to_blocks raise
    ``NotImplementedError``.
    """
    index_rst = tmp_path / "src" / "index.rst"
    # Some nodes do not have a line number available.
    if line_number_available:
        expected_message = (
            rf"^Unsupported node type: {node_name} on line "
            rf"1 in "
            rf"{re.escape(pattern=str(object=index_rst))}.$"
        )
    else:
        expected_message = rf"^Unsupported node type: {node_name}.$"
    with pytest.raises(
        expected_exception=NotImplementedError,
        match=expected_message,
    ):
        _ = _assert_rst_converts_to_notion_objects(
            rst_content=rst_content,
            expected_blocks=[],
            make_app=make_app,
            tmp_path=tmp_path,
            expected_warnings=(),
            extensions=("sphinx_notion",),
            conf_py_content="",
            confoverrides=None,
        )


def test_inline_equation(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Inline equations become Notion math rich text."""
    rst_content = """
        This is an inline equation :math:`E = mc^2` in a paragraph.
    """

    normal_text1 = text(text="This is an inline equation ")
    equation_text = math(expression="E = mc^2")
    normal_text2 = text(text=" in a paragraph.")

    combined_text = normal_text1 + equation_text + normal_text2

    expected_paragraph = UnoParagraph(text=combined_text)

    expected_blocks = [expected_paragraph]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx.ext.mathjax"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_block_equation(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Block equations become Notion Equation blocks."""
    rst_content = """
        .. math::

           E = mc^2
    """

    expected_blocks = [
        UnoEquation(latex="E = mc^2"),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx.ext.mathjax"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_rest_example_block(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Rest example blocks become Notion callout blocks with nested code
    and
    description.
    """
    rst_content = """
        .. rest-example::

           .. code-block:: python

              def hello_world():
                  print("Hello, World!")

           Rendered output shows what the code does.
    """

    code_callout = UnoCallout(
        text=text(text="Code"),
    )
    _ = code_callout.append(
        blocks=[
            UnoCode(
                text=text(
                    text=textwrap.dedent(
                        text="""\
                        .. code-block:: python

                           def hello_world():
                               print("Hello, World!")

                        Rendered output shows what the code does."""
                    )
                ),
                language="plain text",
            ),
        ]
    )

    output_callout = UnoCallout(
        text=text(text="Output"),
    )
    _ = output_callout.append(
        blocks=[
            UnoCode(
                text=text(
                    text=textwrap.dedent(
                        text="""\
                        def hello_world():
                            print("Hello, World!")""",
                    )
                ),
                language="python",
            ),
            UnoParagraph(
                text=text(text="Rendered output shows what the code does.")
            ),
        ]
    )

    main_callout = UnoCallout(text=text(text="Example"))
    _ = main_callout.append(blocks=[code_callout, output_callout])

    expected_blocks = [main_callout]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_toolbox.rest_example"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_rest_example_topic(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Topics inside ``rest-example`` blocks become nested callout
    blocks.
    """
    rst_content = """
        .. rest-example::

           .. topic:: Release *notes*

              This is the visible topic body.
    """

    topic_callout = UnoCallout(
        text=text(text="Release ") + text(text="notes", italic=True),
    )
    _ = topic_callout.append(
        blocks=[
            UnoParagraph(text=text(text="This is the visible topic body.")),
        ]
    )

    code_callout = UnoCallout(text=text(text="Code"))
    _ = code_callout.append(
        blocks=[
            UnoCode(
                text=text(
                    text=(
                        ".. topic:: Release *notes*\n\n"
                        "   This is the visible topic body."
                    )
                ),
                language="plain text",
            ),
        ]
    )

    output_callout = UnoCallout(text=text(text="Output"))
    _ = output_callout.append(blocks=[topic_callout])

    main_callout = UnoCallout(text=text(text="Example"))
    _ = main_callout.append(blocks=[code_callout, output_callout])

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=[main_callout],
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_toolbox.rest_example"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_embed_block(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    Blocks using the ``iframe`` directive become Notion Embed
    blocks.
    """
    rst_content = """
        .. iframe:: https://example.com/embed
           :width: 600
           :height: 400
    """

    expected_blocks = [UnoEmbed(url="https://example.com/embed")]

    # Create the _static directory that ``sphinx-iframes`` expects
    static_dir = tmp_path / "build" / "notion" / "_static"
    static_dir.mkdir(parents=True, exist_ok=True)

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinx_notion", "sphinx_iframes"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


@pytest.mark.parametrize(
    argnames=("filename", "message"),
    argvalues=[
        ("missing.htm", "notion-html file not found"),
        ("chart.svg", "notion-html requires a local .html or .htm file"),
        (
            "https://example.com/chart.html",
            "notion-html requires a local .html or .htm file",
        ),
    ],
)
def test_notion_html_rejects_invalid_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
    filename: str,
    message: str,
) -> None:
    """An invalid HTML artifact fails the build with its source
    location.
    """
    (tmp_path / "conf.py").touch()
    _ = (tmp_path / "index.rst").write_text(
        data=f".. notion-html:: {filename}\n", encoding="utf-8"
    )
    app = make_app(
        srcdir=tmp_path,
        buildername="notion",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    with pytest.raises(
        expected_exception=SphinxError,
        match=(
            rf"index\.rst:1 {re.escape(pattern=message)}"
            rf".*{re.escape(pattern=filename)}"
        ),
    ):
        app.build()


def test_notion_html_download_in_html_output(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """The HTML builder provides a working download link."""
    (tmp_path / "conf.py").touch()
    _ = (tmp_path / "index.rst").write_text(
        data=".. notion-html:: example.html\n", encoding="utf-8"
    )
    artifact = "<p>Example artifact</p>"
    _ = (tmp_path / "example.html").write_text(data=artifact, encoding="utf-8")
    app = make_app(
        srcdir=tmp_path,
        buildername="html",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    app.build()
    outdir = Path(app.outdir)
    html = (outdir / "index.html").read_text(encoding="utf-8")
    download = re.search(
        pattern=r'href="(_downloads/[^"]+/example\.html)"', string=html
    )
    assert download is not None
    assert (outdir / download[1]).read_text(encoding="utf-8") == artifact


def test_embed_and_video(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """The upstream frame and video integration works together."""
    rst_content = """
        .. iframe:: https://example.com/embed

        .. video:: https://example.com/video.mp4
           :caption: Example video
    """

    expected_blocks = [
        UnoEmbed(url="https://example.com/embed"),
        UnoVideo(
            file=ExternalFile(url="https://example.com/video.mp4"),
            caption=text(text="Example video"),
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinxcontrib.video", "sphinx_iframes", "sphinx_notion"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_line_block(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Line blocks become Notion paragraphs with preserved line breaks."""
    rst_content = """
        | This is a line block
        | with multiple lines
        | preserved exactly as written
    """

    expected_blocks = [
        UnoParagraph(
            text=text(text="This is a line block")
            + text(text="\n")
            + text(text="with multiple lines")
            + text(text="\n")
            + text(text="preserved exactly as written")
            + text(text="\n")
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_nested_line_block(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Nested line blocks flatten with indentation and inline
    formatting.
    """
    rst_content = """
        | First line with *italic*
        |   Indented **child** line
        |     Deep line with ``code``
        | Second line
    """

    expected_blocks = [
        UnoParagraph(
            text=(
                text(text="First line with ")
                + text(text="italic", italic=True)
                + text(text="\n  Indented ")
                + text(text="child", bold=True)
                + text(text=" line\n    Deep line with ")
                + text(text="code", code=True)
                + text(text="\nSecond line\n")
            )
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_transition_divider(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Transitions (horizontal rules) become Notion Divider blocks."""
    rst_content = """
        First paragraph.

        ----

        Second paragraph.
    """

    expected_blocks = [
        UnoParagraph(text=text(text="First paragraph.")),
        UnoDivider(),
        UnoParagraph(text=text(text="Second paragraph.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_notion_mention_user(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-mention-user`` role creates user mention in paragraph."""
    test_user_id = "12345678-1234-1234-1234-123456789abc"

    rst_content = f"""
        Hello :notion-mention-user:`{test_user_id}` there!
    """

    user_ref = UserRef(id=UUID(hex=test_user_id))
    mention_obj = MentionUser.build_mention_from(
        user=user_ref,
        # We require annotations else the equivalence check later will fail.
        style=Annotations(),
    )
    expected_blocks = [
        UnoParagraph(
            text=text(text="Hello ")
            + Text.wrap_obj_ref(obj_refs=[mention_obj])
            + text(text=" there!")
        )
    ]

    app = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )

    doctree = app.env.get_doctree(docname="index")
    (node,) = (
        node
        for node in doctree.findall(condition=nodes.TextElement)
        if "user_id" in node
    )
    shallow = node.copy()
    deep = node.deepcopy()
    assert shallow["user_id"] == deep["user_id"] == user_ref.id
    assert deep.astext() == f"@{test_user_id}"


def test_notion_mention_page(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-mention-page`` role creates page mention in paragraph."""
    test_page_id = "87654321-4321-4321-4321-cba987654321"

    rst_content = f"""
        See :notion-mention-page:`{test_page_id}` for details.
    """

    page_obj_ref = ObjectRef(id=UUID(hex=test_page_id))
    mention_obj = MentionPage.build_mention_from(
        page=page_obj_ref,
        style=Annotations(),
    )
    expected_blocks = [
        UnoParagraph(
            text=text(text="See ")
            + Text.wrap_obj_ref(obj_refs=[mention_obj])
            + text(text=" for details.")
        )
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_notion_mention_database(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``notion-mention-database`` role creates database mention in
    paragraph.
    """
    test_database_id = "abcdef12-3456-7890-abcd-ef1234567890"

    rst_content = f"""
        Check the :notion-mention-database:`{test_database_id}` database.
    """

    database_obj_ref = ObjectRef(id=UUID(hex=test_database_id))
    mention_obj = MentionDatabase.build_mention_from(
        db=database_obj_ref,
        style=Annotations(),
    )
    expected_blocks = [
        UnoParagraph(
            text=text(text="Check the ")
            + Text.wrap_obj_ref(obj_refs=[mention_obj])
            + text(text=" database.")
        )
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_notion_mention_date(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-mention-date`` role creates date mention in paragraph."""
    test_date = "2025-11-09"

    rst_content = f"""
        The meeting is on :notion-mention-date:`{test_date}`.
    """

    parsed_date = dt.date.fromisoformat(test_date)
    date_range = DateRange.build(dt_spec=parsed_date)
    mention_obj = MentionDate.build_mention_from(
        date_range=date_range,
        style=Annotations(),
    )
    expected_blocks = [
        UnoParagraph(
            text=text(text="The meeting is on ")
            + Text.wrap_obj_ref(obj_refs=[mention_obj])
            + text(text=".")
        )
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_notion_mention_user_html_output(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-mention-user`` role with HTML builder generates a link."""
    test_user_id = "12345678-1234-1234-1234-123456789abc"
    rst_content = f"""
        Hello :notion-mention-user:`{test_user_id}` there!
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(data=rst_content)
    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="html",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    app.build()
    assert app.statuscode == 0
    index_html = (tmp_path / "build" / "html" / "index.html").read_text()
    expected_url = f"https://www.notion.so/{test_user_id.replace('-', '')}"
    assert f'<a href="{expected_url}">@{test_user_id}</a>' in index_html


def test_notion_mention_page_html_output(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-mention-page`` role with HTML builder generates a link."""
    test_page_id = "87654321-4321-4321-4321-cba987654321"
    rst_content = f"""
        See :notion-mention-page:`{test_page_id}` for details.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(data=rst_content)
    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="html",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    app.build()
    assert app.statuscode == 0
    index_html = (tmp_path / "build" / "html" / "index.html").read_text()
    expected_url = f"https://www.notion.so/{test_page_id.replace('-', '')}"
    assert f'<a href="{expected_url}">{test_page_id}</a>' in index_html


def test_notion_mention_database_html_output(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-mention-database`` role with HTML builder generates a link."""
    test_database_id = "abcdef12-3456-7890-abcd-ef1234567890"
    rst_content = f"""
        Check the :notion-mention-database:`{test_database_id}` database.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(data=rst_content)
    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="html",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    app.build()
    assert app.statuscode == 0
    index_html = (tmp_path / "build" / "html" / "index.html").read_text()
    expected_url = f"https://www.notion.so/{test_database_id.replace('-', '')}"
    assert f'<a href="{expected_url}">{test_database_id}</a>' in index_html


def test_notion_mention_date_html_output(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-mention-date`` role with HTML builder shows the date."""
    test_date = "2025-11-09"
    rst_content = f"""
        The meeting is on :notion-mention-date:`{test_date}`.
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(data=rst_content)
    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="html",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    app.build()
    assert app.statuscode == 0
    index_html = (tmp_path / "build" / "html" / "index.html").read_text()
    assert test_date in index_html


def test_describe_directive(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``describe`` directive becomes a Notion Callout block with nested
    content.
    """
    rst_content = """
        .. describe:: Foo

           This is a describe directive example.
    """

    callout = UnoCallout(
        text=text(text="Foo", code=True),
        icon=Emoji(emoji="📋"),
        color=BGColor.GRAY,
    )

    nested_paragraph = UnoParagraph(
        text=text(text="This is a describe directive example.")
    )

    _ = callout.append(blocks=[nested_paragraph])

    expected_blocks = [
        callout,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_describe_directive_multiline(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """
    ``describe`` directive with multiple paragraphs nests all
    content.
    """
    rst_content = """
        .. describe:: Bar

           First paragraph of the description.

           Second paragraph with more details.
    """

    callout = UnoCallout(
        text=text(text="Bar", code=True),
        icon=Emoji(emoji="📋"),
        color=BGColor.GRAY,
    )

    paragraph1 = UnoParagraph(
        text=text(text="First paragraph of the description.")
    )
    paragraph2 = UnoParagraph(
        text=text(text="Second paragraph with more details.")
    )

    _ = callout.append(blocks=[paragraph1, paragraph2])

    expected_blocks = [
        callout,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_autosummary_directive(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``autosummary`` directive becomes a Notion Table block.

    The autosummary directive generates a table with function/class
    names in the first column and their descriptions in the second
    column.
    """
    # Create a simple module to document
    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)

    # Create example_module.py with documented items
    example_module = srcdir / "example_module.py"
    _ = example_module.write_text(
        data=textwrap.dedent(
            text='''\
            """Example module for autosummary testing."""


            def greet(*, name: str) -> str:
                """Return a greeting message."""
                return f"Hello, {name}!"


            class Calculator:
                """A simple calculator class for demonstration."""

                pass
            ''',
        ),
    )

    rst_content = textwrap.dedent(
        text="""\
        .. autosummary::
           :nosignatures:

           example_module.greet
           example_module.Calculator
        """,
    )

    # The autosummary directive produces a table with names and descriptions
    table = UnoTable(n_rows=2, n_cols=2, header_row=False)
    table[0, 0] = text(text="example_module.greet", code=True)
    table[0, 1] = text(text="Return a greeting message.")
    table[1, 0] = text(text="example_module.Calculator", code=True)
    table[1, 1] = text(text="A simple calculator class for demonstration.")

    expected_blocks = [table]

    conf_py_content = textwrap.dedent(
        text="""\
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).parent))
        """,
    )

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=(
            "sphinx.ext.autodoc",
            "sphinx.ext.autosummary",
            "sphinx_notion",
        ),
        conf_py_content=conf_py_content,
        expected_warnings=(),
        confoverrides=None,
    )


def test_autosummary_with_internal_references(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``autosummary`` with internal references renders without links.

    When ``autodoc`` creates targets for documented items and
    ``autosummary`` references them, it generates internal references
    (with ``refid`` instead of ``refuri``). These should be rendered as
    code text without links, with a warning.
    """
    # Create a simple module to document
    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)

    # Create example_module.py with documented items
    example_module = srcdir / "example_module.py"
    _ = example_module.write_text(
        data=textwrap.dedent(
            text='''\
            """Example module for autosummary testing."""


            def greet(*, name: str) -> str:
                """Return a greeting message."""
                return f"Hello, {name}!"
            ''',
        ),
    )

    # When autodoc documents the function first, autosummary creates
    # internal references to it
    rst_content = textwrap.dedent(
        text="""\
        .. autofunction:: example_module.greet

        .. autosummary::
           :nosignatures:

           example_module.greet
        """,
    )

    # The autosummary table
    table = UnoTable(n_rows=1, n_cols=2, header_row=False)
    table[0, 0] = text(text="example_module.greet", code=True)
    table[0, 1] = text(text="Return a greeting message.")

    # The autodoc output comes first (as a callout with the signature)
    autodoc_callout = UnoCallout(
        text=text(text="example_module.greet(*, name: str) -> str", code=True),
        icon=Emoji(emoji="📋"),
        color=BGColor.GRAY,
    )
    _ = autodoc_callout.append(
        blocks=[UnoParagraph(text=text(text="Return a greeting message."))],
    )

    expected_blocks = [autodoc_callout, table]

    conf_py_content = textwrap.dedent(
        text="""\
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).parent))

        autosummary_generate = True
        """,
    )

    index_rst = srcdir / "index.rst"
    expected_warnings = [
        f"{index_rst}:6:<autosummary>:1:",
        (
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text. "
            "[ref.notion]"
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=(
            "sphinx.ext.autodoc",
            "sphinx.ext.autosummary",
            "sphinx_notion",
        ),
        conf_py_content=conf_py_content,
        expected_warnings=expected_warnings,
        confoverrides=None,
    )


def test_glossary(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Glossary directives render as bulleted lists like definition
    lists.
    """
    rst_content = """
        .. glossary::

           environment
              A structure where information about all documents.

           source directory
              The directory which contains all source files.
    """

    first_item = UnoBulletedItem(
        text=text(text="environment"),
    )
    _ = first_item.append(
        blocks=[
            UnoParagraph(
                text=text(
                    text="A structure where information about all documents."
                )
            )
        ]
    )

    second_item = UnoBulletedItem(
        text=text(text="source directory"),
    )
    _ = second_item.append(
        blocks=[
            UnoParagraph(
                text=text(
                    text="The directory which contains all source files."
                )
            )
        ]
    )

    expected_blocks = [
        first_item,
        second_item,
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_glossary_term_same_page(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:term: references on the same page render as plain text with a
    warning.
    """
    rst_content = """
        .. glossary::

           myterm
              A glossary term definition.

        See :term:`myterm` for details.
    """

    glossary_item = UnoBulletedItem(
        text=text(text="myterm"),
    )
    _ = glossary_item.append(
        blocks=[UnoParagraph(text=text(text="A glossary term definition."))]
    )

    index_rst = tmp_path / "src" / "index.rst"
    expected_warnings = [
        f"{index_rst}:6:",
        (
            "Internal reference links (e.g., from autosummary) are not "
            "supported by the Notion builder. Rendering as plain text. "
            "[ref.notion]"
        ),
    ]

    expected_blocks = [
        glossary_item,
        UnoParagraph(text=text(text="See myterm for details.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_glossary_term_cross_page(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """:term: references to another page render as plain text with a
    warning.
    """
    rst_content = """
        .. toctree::

           other

        See :term:`myterm` for details.
    """

    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)
    _ = (srcdir / "other.rst").write_text(
        data=(
            "Other\n=====\n\n"
            ".. glossary::\n\n"
            "   myterm\n"
            "      A glossary term definition.\n"
        )
    )

    index_rst = srcdir / "index.rst"
    expected_warnings = [
        f"{index_rst}:5:",
        (
            "Cross-references are not supported by the Notion builder. "
            "Rendering as plain text. [ref.notion]"
        ),
    ]

    expected_blocks = [
        UnoParagraph(text=text(text="See myterm for details.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=expected_warnings,
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_mermaid_diagram(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``mermaid`` directives become Notion Code blocks with Mermaid
    language.
    """
    rst_content = """
        .. mermaid::

           graph LR
               A --> B
               B --> C
    """

    expected_blocks = [
        UnoCode(
            text=text(text="graph LR\n    A --> B\n    B --> C"),
            language=CodeLang.MERMAID,
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinxcontrib.mermaid", "sphinx_notion"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )


def test_simple_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-file`` directives become Notion File blocks with URL."""
    rst_content = """
        .. notion-file:: https://www.example.com/path/to/document.zip
    """

    expected_blocks = [
        UnoFile(
            file=ExternalFile(
                url="https://www.example.com/path/to/document.zip"
            )
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_file_with_name(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-file`` directives with ``:name:`` option set the file name."""
    rst_content = """
        .. notion-file:: https://www.example.com/path/to/document.zip
           :name: My Document
    """

    expected_blocks = [
        UnoFile(
            file=ExternalFile(
                url="https://www.example.com/path/to/document.zip"
            ),
            name="My Document",
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_file_with_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-file`` directives with ``:caption:`` option set the
    caption.
    """
    rst_content = """
        .. notion-file:: https://www.example.com/path/to/document.zip
           :caption: Download this file
    """

    expected_blocks = [
        UnoFile(
            file=ExternalFile(
                url="https://www.example.com/path/to/document.zip"
            ),
            caption="Download this file",
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_file_with_name_and_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-file`` directives with both name and caption."""
    rst_content = """
        .. notion-file:: https://www.example.com/path/to/document.zip
           :name: My Document
           :caption: Download this file
    """

    expected_blocks = [
        UnoFile(
            file=ExternalFile(
                url="https://www.example.com/path/to/document.zip"
            ),
            name="My Document",
            caption="Download this file",
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_local_file(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Local files are converted to file:// URLs in the JSON output."""
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    test_file_path = srcdir / "test_document.zip"
    _ = test_file_path.write_bytes(data=b"fake zip content")

    rst_content = """
        .. notion-file:: test_document.zip
    """

    expected_blocks = [
        UnoFile(file=ExternalFile(url=test_file_path.as_uri())),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_file_html_output(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``notion-file`` directive with HTML builder creates a link."""
    rst_content = """
        .. notion-file:: https://www.example.com/path/to/document.zip
    """
    srcdir = tmp_path / "src"
    srcdir.mkdir()
    (srcdir / "conf.py").touch()
    _ = (srcdir / "index.rst").write_text(data=rst_content)
    app = make_app(
        srcdir=srcdir,
        builddir=tmp_path / "build",
        buildername="html",
        confoverrides={"extensions": ["sphinx_notion"]},
    )
    app.build()
    assert app.statuscode == 0
    index_html = (tmp_path / "build" / "html" / "index.html").read_text()
    expected_url = "https://www.example.com/path/to/document.zip"
    assert expected_url in index_html
    expected_link = (
        f'<a class="reference external"'
        f' href="{expected_url}">{expected_url}</a>'
    )
    assert expected_link in index_html


def test_figure_directive(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``figure`` directives preserve captions on images."""
    rst_content = """
        .. figure:: https://www.example.com/path/to/image.png

           This is a caption.
    """

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url="https://www.example.com/path/to/image.png"),
            caption=text(text="This is a caption."),
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_figure_directive_with_target(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """Linked figures retain both their caption and target URL."""
    image_url = "https://example.com/thumbnail.png"
    target_url = "https://example.com/full-size.png"
    rst_content = f"""
        .. figure:: {image_url}
           :target: {target_url}

           Diagram *caption*.
    """

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url=image_url),
            caption=(
                text(text="Diagram ")
                + text(text="caption", italic=True)
                + text(text=".\nTarget: ")
                + text(text=target_url, href=target_url)
            ),
        )
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=[
            f"{tmp_path / 'src' / 'index.rst'}:1:",
            (
                "Image targets cannot be represented as clickable Notion "
                "images. Preserving the target URL in the image caption. "
                "[notion.unsupported_image]"
            ),
        ],
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_figure_directive_with_legend(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``figure`` directives preserve legend paragraphs after images."""
    rst_content = """
        .. figure:: https://www.example.com/path/to/image.png

           This is a caption.

           This is the first legend paragraph.

           This is the second legend paragraph.
    """

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url="https://www.example.com/path/to/image.png"),
            caption=text(text="This is a caption."),
        ),
        UnoParagraph(text=text(text="This is the first legend paragraph.")),
        UnoParagraph(text=text(text="This is the second legend paragraph.")),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_figure_directive_local_image(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``figure`` directives with local images preserve captions."""
    rst_content = """
        .. figure:: test-image.png

           A local image caption.
    """

    srcdir = tmp_path / "src"
    srcdir.mkdir(exist_ok=True)
    _ = (srcdir / "test-image.png").write_bytes(data=b"fake png data")

    expected_url = (srcdir / "test-image.png").as_uri()

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url=expected_url),
            caption=text(text="A local image caption."),
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_figure_directive_without_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``figure`` directives without captions process children
    normally.
    """
    rst_content = """
        .. figure:: https://www.example.com/path/to/image.png
    """

    expected_blocks = [
        UnoImage(
            file=ExternalFile(url="https://www.example.com/path/to/image.png"),
            caption=None,
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        expected_warnings=(),
        extensions=("sphinx_notion",),
        conf_py_content="",
        confoverrides=None,
    )


def test_mermaid_diagram_with_caption(
    *,
    make_app: Callable[..., SphinxTestApp],
    tmp_path: Path,
) -> None:
    """``mermaid`` directives with captions become captioned Notion Code
    blocks.
    """
    rst_content = """
        .. mermaid::
           :caption: My Flowchart

           graph LR
               A --> B
    """

    expected_blocks = [
        UnoCode(
            text=text(text="graph LR\n    A --> B"),
            language=CodeLang.MERMAID,
            caption=text(text="My Flowchart"),
        ),
    ]

    _ = _assert_rst_converts_to_notion_objects(
        rst_content=rst_content,
        expected_blocks=expected_blocks,
        make_app=make_app,
        tmp_path=tmp_path,
        extensions=("sphinxcontrib.mermaid", "sphinx_notion"),
        expected_warnings=(),
        conf_py_content="",
        confoverrides=None,
    )

"""Configuration for ``pytest``."""

import json
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
import respx
from pyprojroot import find_root, has_file
from ultimate_notion import Session
from ultimate_notion.config import Config, UNOCfg
from wiremock_mock import add_wiremock_to_respx

from tests._wiremock import json_object

pytest_plugins = "sphinx.testing.fixtures"  # pylint: disable=invalid-name


@pytest.fixture(name="respx_mock", scope="module")
def fixture_respx_mock() -> Iterator[respx.MockRouter]:
    """Provide a respx mock router loaded with WireMock stubs."""
    mappings_path = (
        find_root(
            criterion=has_file(file="pyproject.toml"),
            start=Path(__file__).resolve(),
        )
        / "tests"
        / "notion_sandbox"
        / "notion-wiremock-stubs.json"
    )
    assert mappings_path.is_file()

    with mappings_path.open(encoding="utf-8") as mappings_file:
        decoded: object = json.load(fp=mappings_file)
        stubs = json_object(value=decoded)

    mock = respx.MockRouter(assert_all_called=False)
    add_wiremock_to_respx(
        mock_obj=mock,
        stubs=stubs,
        base_url="https://mock.notion.test",
    )
    mock.start()
    try:
        yield mock
    finally:
        mock.stop()


@pytest.fixture(name="mock_api_base_url", scope="module")
def fixture_mock_api_base_url_fixture(
    *,
    respx_mock: respx.MockRouter,
) -> str:
    """Provide a prepared mock service base URL."""
    del respx_mock
    return "https://mock.notion.test"


@pytest.fixture(name="notion_token")
def fixture_notion_token() -> str:
    """Return an isolated synthetic credential."""
    return uuid4().hex


def open_mock_session(
    *, base_url: str, token: str, directory: Path
) -> Session:
    """Connect a real SDK session to the test API with explicit
    credentials.
    """
    path = directory / "notion.toml"
    path.touch()
    config = Config(
        ultimate_notion=UNOCfg(
            token=token,
            cfg_path=path,
            sync_state_dir=directory,
        ),
    )
    return Session(cfg=config, base_url=base_url)


@pytest.fixture(name="notion_session")
def fixture_notion_session_fixture(
    *,
    mock_api_base_url: str,
    notion_token: str,
    tmp_path: Path,
) -> Iterator[Session]:
    """Provide an `ultimate_notion` session wired to the mock API."""
    session = open_mock_session(
        base_url=mock_api_base_url, token=notion_token, directory=tmp_path
    )
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(name="parent_page_id")
def fixture_parent_page_id() -> str:
    """The page ID used by the mock API fixtures."""
    return "59833787-2cf9-4fdf-8782-e53db20768a5"

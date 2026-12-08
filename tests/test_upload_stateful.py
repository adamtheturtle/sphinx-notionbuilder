"""Test recovery across repeated Notion uploads through the HTTP API."""

import json
from http import HTTPStatus
from uuid import uuid4

import httpx
import pytest
from hypothesis import settings, stateful, strategies
from notion_client import Client
from notion_client.errors import APIResponseError
from ultimate_notion import Session
from ultimate_notion.blocks import Paragraph
from ultimate_notion.rich_text import text

from sphinx_notion._upload import UploadStrategy, upload_to_notion
from tests._wiremock import JSONValue, json_array, json_object


def _list_response(*, kind: str, results: list[JSONValue]) -> httpx.Response:
    """Return a single page of results from the mock API."""
    return httpx.Response(
        status_code=HTTPStatus.OK,
        json={
            "object": "list",
            "type": kind,
            kind: {},
            "has_more": False,
            "next_cursor": None,
            "results": results,
        },
    )


class _NotionPage:
    """Keep remote blocks across independent upload attempts."""

    def __init__(
        self, /, *, page_id: str, page_payload: dict[str, JSONValue]
    ) -> None:
        self.page_id = page_id
        self.page_payload = page_payload
        self.blocks: dict[str, dict[str, JSONValue]] = {}
        self.reject_next_append = False

    def respond(self, request: httpx.Request, /) -> httpx.Response:
        """Handle the Notion endpoints used for uploading paragraphs."""
        path = request.url.path.removeprefix("/v1/").split(sep="/")
        match request.method, path:
            case "PATCH", ["blocks", block_id, "children"]:
                assert block_id == self.page_id
                return self.append(request=request)
            case "GET", ["blocks", block_id, "children"]:
                results: list[JSONValue] = (
                    list(self.blocks.values())
                    if block_id == self.page_id
                    else []
                )
                return _list_response(kind="block", results=results)
            case "DELETE", ["blocks", block_id]:
                block = self.blocks.pop(block_id.replace("-", ""))
                return httpx.Response(
                    status_code=HTTPStatus.OK, json={**block, "in_trash": True}
                )
            case "GET", ["comments"]:
                return _list_response(kind="comment", results=[])
            case _:
                assert request.method in {"GET", "PATCH"}
                assert path[0] == "pages"
                assert path[1].replace("-", "") == self.page_id.replace(
                    "-", ""
                )
                return httpx.Response(
                    status_code=HTTPStatus.OK, json=self.page_payload
                )

    def append(self, /, *, request: httpx.Request) -> httpx.Response:
        """Append new blocks or report the injected failure."""
        if self.reject_next_append:
            self.reject_next_append = False
            return httpx.Response(
                status_code=HTTPStatus.BAD_REQUEST,
                json={
                    "object": "error",
                    "status": HTTPStatus.BAD_REQUEST,
                    "code": "validation_error",
                    "message": "Simulated append failure",
                },
            )

        decoded: object = json.loads(s=request.content)
        payload = json_object(value=decoded)
        assert "position" not in payload
        created: list[JSONValue] = []
        for child in json_array(value=payload["children"]):
            block_id = uuid4().hex
            block: dict[str, JSONValue] = {
                **json_object(value=child),
                "object": "block",
                "id": block_id,
                "parent": {"type": "page_id", "page_id": self.page_id},
                "created_time": "2023-02-24T21:06:00.000Z",
                "last_edited_time": "2023-02-24T21:06:00.000Z",
                "has_children": False,
                "archived": False,
                "in_trash": False,
            }
            self.blocks[block_id] = block
            created.append(block)
        return _list_response(kind="block", results=created)

    def publish(self, /, *, paragraphs: list[str]) -> None:
        """Publish through a fresh Notion session over the mock
        transport.
        """
        transport = httpx.MockTransport(handler=self.respond)
        with Session(
            client=Client(client=httpx.Client(transport=transport))
        ) as session:
            _ = upload_to_notion(
                session=session,
                blocks=[
                    Paragraph(text=text(text=value)) for value in paragraphs
                ],
                page_id=self.page_id,
                parent_page_id=None,
                parent_database_id=None,
                title="Upload Title",
                icon=None,
                cover_path=None,
                cover_url=None,
                cancel_on_discussion=False,
                strategy=UploadStrategy.DIFF,
                allow_subpages=False,
            )

    def paragraph_text(self, /) -> list[str]:
        """Read the exact paragraph content stored by the mock API."""
        return [
            "".join(
                str(
                    object=json_object(value=json_object(value=part)["text"])[
                        "content"
                    ]
                )
                for part in json_array(
                    value=json_object(value=block["paragraph"])["rich_text"]
                )
            )
            for block in self.blocks.values()
        ]


class _UploadMachine(stateful.RuleBasedStateMachine):
    """Update a page repeatedly and check recovery from an incomplete diff."""

    def __init__(
        self, /, *, page_id: str, page_payload: dict[str, JSONValue]
    ) -> None:
        super().__init__()
        self.remote = _NotionPage(page_id=page_id, page_payload=page_payload)
        self.revision = 0
        self.paragraphs = ["Revision 0"]
        self.remote.publish(paragraphs=self.paragraphs)

    @stateful.rule(
        paragraphs=strategies.lists(
            elements=strategies.sampled_from(elements=("Alpha", "Beta")),
            max_size=3,
        )
    )
    def interrupt_then_retry(self, /, *, paragraphs: list[str]) -> None:
        """Retry when the append fails after deleting the original
        blocks.
        """
        self.revision += 1
        self.paragraphs = [f"Revision {self.revision}", *paragraphs]
        self.remote.reject_next_append = True
        with pytest.raises(
            expected_exception=APIResponseError,
            match="Simulated append failure",
        ):
            self.remote.publish(paragraphs=self.paragraphs)
        assert len(self.remote.blocks) == 0

        self.remote.publish(paragraphs=self.paragraphs)
        assert self.remote.paragraph_text() == self.paragraphs

    @stateful.rule()
    def republish(self, /) -> None:
        """An identical upload keeps the existing block IDs."""
        block_ids = list(self.remote.blocks)
        self.remote.publish(paragraphs=self.paragraphs)
        assert list(self.remote.blocks) == block_ids
        assert self.remote.paragraph_text() == self.paragraphs


def test_recover_interrupted_upload(
    *, mock_api_base_url: str, notion_token: str, parent_page_id: str
) -> None:
    """Repeated diff uploads recover without dropping or duplicating
    blocks.
    """
    assert notion_token != ""
    response = httpx.get(url=f"{mock_api_base_url}/v1/pages/{parent_page_id}")
    _ = response.raise_for_status()
    decoded: object = response.json()
    payload = json_object(value=decoded)

    class _Machine(_UploadMachine):
        """Use the mock page fixture in each generated example."""

        def __init__(self, /) -> None:
            super().__init__(page_id=parent_page_id, page_payload=payload)

    stateful.run_state_machine_as_test(
        state_machine_factory=_Machine,
        settings=settings(
            max_examples=15,
            stateful_step_count=8,
            deadline=None,
            derandomize=True,
        ),
    )

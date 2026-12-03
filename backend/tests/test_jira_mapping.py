"""T-1.4: ADF conversion and the issue -> artifact mapping."""

import pytest

from app.agent.candidates import Artifact
from app.agent.service import content_hash
from app.agent.store import to_artifact
from app.jira.adf import adf_to_text
from app.jira.graph import issue_row

SITE = "https://acme.atlassian.net"


def p(*content):
    return {"type": "paragraph", "content": list(content)}


def t(text, **mark):
    node = {"type": "text", "text": text}
    if mark:
        node["marks"] = [mark]
    return node


def doc(*content):
    return {"type": "doc", "version": 1, "content": list(content)}


def test_paragraphs_headings_and_breaks():
    adf = doc(
        {"type": "heading", "attrs": {"level": 2}, "content": [t("Goal")]},
        p(t("Ship it"), {"type": "hardBreak"}, t("today")),
    )
    assert adf_to_text(adf) == "Goal\nShip it\ntoday"


def test_lists_nest_and_number():
    item = lambda *c: {"type": "listItem", "content": list(c)}
    adf = doc(
        {"type": "bulletList", "content": [item(p(t("a"))), item(p(t("b")), {"type": "orderedList", "content": [item(p(t("b1")))]})]}
    )
    assert adf_to_text(adf) == "- a\n- b\n  1. b1"


def test_an_empty_list_item_keeps_later_items_numbered_correctly():
    item = lambda *c: {"type": "listItem", "content": list(c)}
    adf = doc(
        {
            "type": "orderedList",
            "content": [item(p(t("Step one"))), item(), item(p(t("Step three")))],
        }
    )
    assert adf_to_text(adf) == "1. Step one\n2.\n3. Step three"


def test_code_block_mentions_links_cards_and_emoji():
    adf = doc(
        {"type": "codeBlock", "content": [t("x = 1\ny = 2")]},
        p({"type": "mention", "attrs": {"text": "@Pat"}}, t(" see "), t("docs", type="link", attrs={"href": "https://d.io"}),
          {"type": "inlineCard", "attrs": {"url": "https://c.io"}}, {"type": "emoji", "attrs": {"text": "🙂"}}),
    )
    assert adf_to_text(adf) == "x = 1\ny = 2\n@Pat see docs (https://d.io)https://c.io🙂"


def test_a_link_whose_text_is_the_url_is_not_doubled():
    assert adf_to_text(doc(p(t("https://d.io", type="link", attrs={"href": "https://d.io"})))) == "https://d.io"


def test_tables_quotes_and_unknown_nodes_keep_their_text():
    cell = lambda s: {"type": "tableCell", "content": [p(t(s))]}
    adf = doc(
        {"type": "table", "content": [{"type": "tableRow", "content": [cell("a"), cell("b")]}]},
        {"type": "blockquote", "content": [p(t("quoted"))]},
        {"type": "futureThing", "content": [p(t("still here"))]},
    )
    assert adf_to_text(adf) == "a | b\nquoted\nstill here"


@pytest.mark.parametrize("value, expected", [(None, ""), ({"type": "doc", "content": []}, ""), ("v2 text ", "v2 text"), (42, "")])
def test_empty_and_non_adf_inputs(value, expected):
    assert adf_to_text(value) == expected


ISSUE = {
    "id": "10007",
    "key": "KAN-7",
    "fields": {
        "summary": "Add login",
        "description": doc(p(t("Depends on KAN-3"))),
        "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
        "assignee": {"displayName": "Pat"},
        "issuetype": {"name": "Story"},
        "priority": {"name": "High"},
        "project": {"key": "KAN"},
        "created": "2026-12-01T20:04:04.236-0500",
        "updated": "2026-12-02T09:00:00.000+0100",
    },
}


def test_every_story_field_is_mapped():
    row = issue_row(ISSUE, site_url=SITE, source_ref=SITE, connection_id="c1")
    assert row["id"] == "jira/acme.atlassian.net/10007"
    assert row["props"] == {
        "id": "jira/acme.atlassian.net/10007", "external_id": "10007", "key": "KAN-7",
        "title": "KAN-7: Add login", "body": "Depends on KAN-3",
        "status": "In Progress", "status_category": "indeterminate",
        "assignee": "Pat", "issue_type": "Story", "priority": "High",
        "project_key": "KAN",
        "created_at": "2026-12-01T20:04:04.236000-05:00",
        "updated_at": "2026-12-02T09:00:00+01:00",
        "html_url": f"{SITE}/browse/KAN-7", "source_url": f"{SITE}/browse/KAN-7",
        "source": "jira", "kind": "jira", "source_ref": SITE, "connection_id": "c1",
    }


def test_null_assignee_priority_and_description_map_to_none_and_empty():
    bare = {"id": "1", "key": "KAN-1", "fields": {"summary": "S", "assignee": None, "priority": None, "description": None}}
    props = issue_row(bare, site_url=SITE, source_ref=SITE, connection_id="c")["props"]
    assert props["assignee"] is None and props["priority"] is None and props["body"] == ""
    assert props["status"] is None and props["status_category"] is None


def test_only_a_summary_or_description_change_alters_the_agent_hash():
    def artifact(**fields):
        issue = {**ISSUE, "fields": {**ISSUE["fields"], **fields}}
        props = issue_row(issue, site_url=SITE, source_ref=SITE, connection_id="c")["props"]
        return to_artifact(["JiraIssue"], props, None, "ws")

    base = content_hash(artifact())
    done = {"name": "Done", "statusCategory": {"key": "done"}}
    assert content_hash(artifact(status=done, assignee=None)) == base
    assert content_hash(artifact(summary="Add SSO login")) != base
    assert content_hash(artifact(description=doc(p(t("different"))))) != base
    assert artifact().label == "JiraIssue" and artifact().url == f"{SITE}/browse/KAN-7"

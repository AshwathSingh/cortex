"""US-30: what the contradiction check reads -- the agent's artifacts plus chat messages."""

from app.pruning.artifacts import (
    CHECKED_LABELS,
    CheckedArtifactStore,
    fetch_artifacts_by_key,
    message_title,
    to_checked_artifact,
)

WS = "ccccccc0-0000-4000-8000-00000000c0de"

MESSAGE_ROW = {
    "labels": ["Message"],
    "props": {"id": "discord/42/99", "body": "We are   dropping\nRedis for sessions.", "html_url": "https://discord.com/x"},
    "author": "discord/7",
    "channel": "general",
}
ISSUE_ROW = {
    "labels": ["Issue"],
    "props": {"id": 5, "number": 5, "title": "Sessions in Redis", "body": "Use Redis.", "repo": "a/b"},
    "author": "ashwath",
    "channel": None,
}


class Tx:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def run(self, cypher, **params):
        self.queries.append((cypher, params))
        if "n.id IN $ids" in cypher:
            label = cypher.split("MATCH (n:", 1)[1].split(")", 1)[0]
            return [r for r in self.rows if r["labels"][0] == label and r["props"]["id"] in params["ids"]]
        return self.rows


class Session:
    def __init__(self, tx):
        self.tx = tx

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, fn):
        return fn(self.tx)


class Driver:
    def __init__(self, rows):
        self.tx = Tx(rows)

    def session(self):
        return Session(self.tx)


def test_chat_messages_are_checked_alongside_the_agents_artifacts():
    assert "Message" in CHECKED_LABELS
    assert {"PullRequest", "Issue", "DocumentSection", "JiraIssue"} <= set(CHECKED_LABELS)


def test_a_message_is_titled_by_its_channel_and_opening_words():
    assert message_title("We are   dropping\nRedis.", "general") == "#general: We are dropping Redis."
    long = message_title("word " * 40, None)
    assert len(long) == 80 and long.endswith("…")
    assert message_title("", "general") == "#general: (no text)"


def test_a_message_becomes_an_artifact_with_its_author_and_link():
    artifact = to_checked_artifact(MESSAGE_ROW["labels"], MESSAGE_ROW["props"], "discord/7", "general", WS)
    assert artifact.key == "Message:discord/42/99"
    assert artifact.label == "Message"
    assert artifact.title == "#general: We are dropping Redis for sessions."
    assert artifact.author == "discord/7"
    assert artifact.url == "https://discord.com/x"


def test_the_store_reads_messages_and_issues_together():
    found = CheckedArtifactStore(Driver([MESSAGE_ROW, ISSUE_ROW])).fetch_artifacts(WS)
    assert {a.key for a in found} == {"Message:discord/42/99", "Issue:5"}


def test_presence_lookup_finds_messages_by_their_string_id():
    found = fetch_artifacts_by_key(Driver([MESSAGE_ROW, ISSUE_ROW]), WS, {"Message:discord/42/99", "Issue:404"})
    assert set(found) == {"Message:discord/42/99"}

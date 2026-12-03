"""Bounded, read-only evidence retrieval for the workspace assistant."""

import re
import uuid
from html.parser import HTMLParser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from neo4j import Driver, unit_of_work

from app.github.mapper import normalise_workspace_id
from app.graph.queries import _display_title, _label_predicate, active_edge, node_key
from app.sources.base import KIND_DISCORD, KIND_GITHUB, KIND_SLACK

MAX_ARTIFACTS = 4
MAX_GRAPH_EVIDENCE = 8
MAX_HOPS = 2
MAX_NEIGHBORS = 8
MAX_CONTENT_CHARS = 1800
MAX_SOURCE_CHARS = 12_000
MAX_RELATIONSHIPS = 2
AUTHORSHIP_EVIDENCE = """
MATCH (author:Author)-[r:AUTHORED]->(artifact)
WHERE author.workspace_id = $workspace_id AND artifact.workspace_id = $workspace_id
  AND (artifact:PullRequest OR artifact:Issue)
  AND coalesce(r.workspace_id, $workspace_id) = $workspace_id
  AND any(label IN labels(artifact) WHERE label + ':' + toString(artifact.id) IN $keys)
RETURN labels(artifact) AS labels, artifact.id AS id, author.login AS author
ORDER BY author.login, artifact.id
LIMIT $limit
"""
ARTIFACT_LABELS = ("PullRequest", "Issue", "JiraIssue", "Document", "DocumentSection", "Message")
STOP_WORDS = frozenset("all including worked details detail being used using use utilised utilized utilising utilizing application app project please kindly explain tell a an and are as at be been by can could did do does explain find for from give had has have how i in is it its me my of on or our please show tell that the their them there these they this those to us was we were what when where which who why will with would you your about walk through work works working project workspace summarize summary overview".split())

# Roster questions need coverage across documents, not four incidental keyword
# matches from one sprint. SECTION_OF provides the source document provenance.
PEOPLE_EVIDENCE = """
MATCH (n:DocumentSection)-[:SECTION_OF]->(document:Document)
WHERE n.workspace_id = $workspace_id AND document.workspace_id = $workspace_id
  AND ($sprint_patterns = [] OR any(pattern IN $sprint_patterns
       WHERE toLower(coalesce(document.filename, '')) =~ pattern))
WITH document, n, toLower(coalesce(n.body, '')) AS body
WHERE any(term IN $roster_terms WHERE body CONTAINS term)
WITH document, n, CASE WHEN body CONTAINS 'team members' OR body CONTAINS 'team roster'
                           OR body CONTAINS 'contributors' THEN 0 ELSE 1 END AS priority
ORDER BY priority, n.id
WITH document, collect(n)[..2] AS sections
ORDER BY document.id
LIMIT $document_limit
UNWIND sections AS n
RETURN labels(n) AS labels,
       {id: n.id, heading: n.heading, title: n.title,
        body: substring(coalesce(n.body, ''), 0, $body_limit)} AS props,
       document.id AS document_id, document.filename AS document_title
LIMIT $limit
"""

SEARCH_EVIDENCE = f"""
MATCH (n)
WHERE n.workspace_id = $workspace_id
  AND any(label IN labels(n) WHERE label IN $labels)
WITH n, toLower(coalesce(n.title, n.heading, n.filename, '')) AS title,
     toLower(coalesce(n.body, '')) AS body,
     toLower(coalesce(n.repo, '')) AS repo
WITH n, reduce(score = 0, term IN $terms |
    score + CASE WHEN title CONTAINS term THEN 3 ELSE 0 END
          + CASE WHEN body CONTAINS term THEN 1 ELSE 0 END
          + CASE WHEN repo CONTAINS term OR toString(n.number) = term THEN 2 ELSE 0 END) AS score
WHERE score > 0 OR $overview
RETURN labels(n) AS labels, score,
       {{id: n.id, number: n.number, title: n.title, heading: n.heading,
         filename: n.filename, body: substring(coalesce(n.body, ''), 0, $body_limit)}} AS props
ORDER BY CASE WHEN size(trim(coalesce(n.body, ''))) > 0 THEN 0 ELSE 1 END, score DESC, head(labels(n)), n.id
LIMIT $limit
"""

RELATED_EVIDENCE = f"""
MATCH (source)-[r]->(target)
WHERE source.workspace_id = $workspace_id AND target.workspace_id = $workspace_id
  AND ({_label_predicate('source')}) AND ({_label_predicate('target')})
  AND {active_edge('r')}
  AND coalesce(r.workspace_id, $workspace_id) = $workspace_id
  AND (any(label IN labels(source) WHERE label + ':' + toString(source.id) IN $keys)
       OR any(label IN labels(target) WHERE label + ':' + toString(target.id) IN $keys))
RETURN labels(source) AS source_labels, source.id AS source_id,
       labels(target) AS target_labels, target.id AS target_id,
       substring(coalesce(source.login, source.title, source.heading, source.filename, source.name, toString(source.id)), 0, 120) AS source_title,
       substring(coalesce(target.login, target.title, target.heading, target.filename, target.name, toString(target.id)), 0, 120) AS target_title,
       type(r) AS type, r.relationship_type AS relationship_type,
       CASE type(r) WHEN 'AGENT_RELATIONSHIP' THEN 'agent'
                    WHEN 'MANUAL_RELATIONSHIP' THEN 'manual' ELSE 'structural' END AS origin,
       toString(r.confidence) AS confidence,
       substring(coalesce(r.evidence, r.rationale, ''), 0, 160) AS evidence
ORDER BY head(labels(source)), source.id, head(labels(target)), target.id, type(r)
LIMIT $limit
"""


# One bounded hop at a time, rather than enumerating arbitrary variable-length
# paths. Restrict traversal to content-bearing artifact relationships; authors
# and channels are hubs, not useful evidence bridges for this first version.
EXPAND_EVIDENCE = f"""
MATCH (current)-[r:SECTION_OF|REPLY_TO|AGENT_RELATIONSHIP|MANUAL_RELATIONSHIP]-(neighbor)
WHERE current.workspace_id = $workspace_id AND neighbor.workspace_id = $workspace_id
  AND any(label IN labels(current) WHERE label + ':' + toString(current.id) = $key)
  AND any(label IN labels(neighbor) WHERE label IN $labels)
  AND {active_edge('r')}
  AND coalesce(r.workspace_id, $workspace_id) = $workspace_id
  AND NOT ($previous_type = 'SECTION_OF' AND type(r) = 'SECTION_OF')
WITH neighbor, r, startNode(r) AS source, endNode(r) AS target
RETURN labels(neighbor) AS labels,
       {{id: neighbor.id, number: neighbor.number, title: neighbor.title,
         heading: neighbor.heading, filename: neighbor.filename,
         body: substring(coalesce(neighbor.body, ''), 0, $body_limit)}} AS props,
       labels(source) AS source_labels, source.id AS source_id,
       labels(target) AS target_labels, target.id AS target_id,
       substring(coalesce(source.title, source.heading, source.filename, toString(source.id)), 0, 120) AS source_title,
       substring(coalesce(target.title, target.heading, target.filename, toString(target.id)), 0, 120) AS target_title,
       type(r) AS edge_type, coalesce(r.relationship_type, type(r)) AS relationship_type,
       substring(coalesce(r.evidence, r.rationale, ''), 0, 160) AS evidence,
       toString(r.confidence) AS confidence
ORDER BY CASE type(r) WHEN 'SECTION_OF' THEN 2 ELSE
             CASE coalesce(r.relationship_type, type(r)) WHEN 'RELATED_TO' THEN 1 ELSE 0 END END,
         reduce(score = 0, term IN $terms | score +
             CASE WHEN toLower(coalesce(neighbor.title, neighbor.heading, neighbor.filename, '') + ' ' + coalesce(neighbor.body, '')) CONTAINS term THEN 1 ELSE 0 END) DESC,
         CASE WHEN size(trim(coalesce(neighbor.body, ''))) > 0 THEN 0 ELSE 1 END,
         head(labels(neighbor)), neighbor.id, relationship_type
LIMIT $limit
"""


@dataclass(frozen=True)
class AssistantEvidence:
    citation_id: str
    node_key: str
    title: str
    content: str
    relationships: tuple[dict[str, str], ...] = ()
    source_content: str | None = None
    path: tuple[dict[str, str], ...] = ()
    graph_facts: tuple[str, ...] = ()

    def context(self) -> dict[str, Any]:
        return {"id": self.citation_id, "node_key": self.node_key, "title": self.title, "content": self.content,
                "relationships": list(self.relationships), "path": list(self.path), "graph_facts": list(self.graph_facts)}


PROVIDER_NAMES = frozenset((KIND_SLACK, KIND_DISCORD, KIND_GITHUB))
PROVIDER_PATTERN = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(PROVIDER_NAMES))) + r")\b", re.IGNORECASE)

HTML_BLOCKS = frozenset("p div section article header footer h1 h2 h3 h4 h5 h6 li ul ol table tr td th blockquote pre br hr".split())
HTML_INLINE = frozenset("a b strong em i u s del ins code span small sub sup math-inline img html body head title".split())


class _SourceText(HTMLParser):
    """Read text without rendering HTML or discarding code type parameters."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif not self.hidden:
            if tag in HTML_BLOCKS:
                self.parts.append("\n")
            elif tag not in HTML_INLINE:
                self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden:
            if tag in HTML_BLOCKS:
                self.parts.append("\n")
            elif tag not in HTML_INLINE:
                self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def readable_source_text(value: str) -> str:
    parser = _SourceText()
    parser.feed(value)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text).strip()


def project_people_question(question: str) -> bool:
    people = re.search(r"\b(contributors?|team roster|team members|people)\b|\bwho\b.*\b(worked|working|contributed|involved|on (?:the|this|our) team)\b", question, re.IGNORECASE)
    scope = re.search(r"\b(project|sprints?|team|contributors?)\b", question, re.IGNORECASE)
    roster_terms = {"contributors", "contributor", "team", "roster", "members", "member", "people", "sprint", "sprints", "developers"}
    # Mentioning "this project" must not turn a specific feature-ownership
    # question into a whole-team roster lookup.
    return bool(people and scope and all(term.isdigit() or term in roster_terms for term in search_terms(question)))


def provider_passages(text: str, terms: list[str]) -> str:
    """Preserve provider scope in mixed-provider notes, headings, and list items."""
    requested = set(terms) & PROVIDER_NAMES
    def mentions(value: str) -> set[str]:
        return {match.casefold() for match in PROVIDER_PATTERN.findall(value)}
    if not requested or len(mentions(text)) <= 1:
        return text
    blocks = re.split(r"\n\s*\n|\n(?=\s*(?:[-*] |#{1,6} ))", text)
    heading_scope: set[str] = set()
    scope: set[str] = set()
    selected = []
    for block in blocks:
        named = mentions(block)
        if re.match(r"^\s*#{1,6} ", block):
            heading_scope = named
            scope = named
        elif re.match(r"^\s*[-*] ", block):
            scope = named or heading_scope
        elif named:
            scope = named
        if not scope or scope & requested:
            selected.append(block)
    return "\n\n".join(selected)


def evidence_excerpt(body: str, terms: list[str]) -> str:
    """Prefer a passage covering query terms over an unrelated document prefix."""
    text = readable_source_text(body)
    text = provider_passages(text.replace("\r\n", "\n"), terms).strip()
    if len(text) <= MAX_CONTENT_CHARS:
        return text
    last_start = len(text) - MAX_CONTENT_CHARS
    starts = {0, last_start}
    for term in terms:
        for match in list(re.finditer(re.escape(term), text, re.IGNORECASE))[:32]:
            start = min(last_start, max(0, match.start() - MAX_CONTENT_CHARS // 3))
            boundary = text.rfind("\n", max(0, start - 120), start)
            starts.add(boundary + 1 if boundary >= 0 else start)
    def score(start: int) -> tuple[int, int]:
        passage = text[start:start + MAX_CONTENT_CHARS].casefold()
        return (sum(term in passage for term in terms), -start)
    start = max(starts, key=score)
    return text[start:start + MAX_CONTENT_CHARS]


def search_terms(question: str) -> list[str]:
    """Parameter values only: user text never becomes executable Cypher."""
    tokens = re.findall(r"[\w-]+", question.casefold())
    return list(dict.fromkeys(token[:80] for token in tokens
                              if (len(token) >= 3 or token.isdigit()) and token not in STOP_WORDS))[:12]


def select_graph_evidence(candidates: list[dict], terms: list[str], limit: int) -> list[dict]:
    """Bounded evidence diversity; graph depth alone is not relevance.

    Reserve a small share for two-hop paths only when every edge has a
    meaningful relationship type. Generic association/containment paths compete
    normally and never acquire relevance simply by being two hops away.
    """
    if limit <= 0:
        return []
    semantic = {"IMPLEMENTS", "DEPENDS_ON", "DECIDED_IN", "REFERENCES", "REPLY_TO"}
    def rank(row):
        props = row["props"]
        title = str(props.get("title") or props.get("heading") or props.get("filename") or "").casefold()
        body = (props.get("body") or "").casefold()
        overlap = sum(3 * (term in title) + (term in body) for term in terms)
        specific = sum(edge["type"] in semantic for edge in row["path"]) / len(row["path"])
        return (-overlap, -specific, len(row["path"]),
                node_key(row["labels"], props["id"]),
                tuple((edge["source"], edge["target"], edge["type"], edge["evidence"]) for edge in row["path"]))
    chosen = []
    used = set()
    counts = {}
    def take(pool, count):
        for _ in range(count):
            available = [row for row in pool if node_key(row["labels"], row["props"]["id"]) not in used]
            if not available:
                break
            row = min(available, key=lambda item: (counts.get(item["seed"], 0), rank(item), item["seed"]))
            chosen.append(row)
            used.add(node_key(row["labels"], row["props"]["id"]))
            counts[row["seed"]] = counts.get(row["seed"], 0) + 1
    meaningful_two_hops = [row for row in candidates if len(row["path"]) == 2
                          and all(edge["type"] in semantic for edge in row["path"])]
    take(meaningful_two_hops, min(len(meaningful_two_hops), max(1, limit // 3)))
    take(candidates, limit - len(chosen))
    return chosen


class Neo4jEvidenceRetriever:
    def __init__(self, driver_factory: Callable[[], Driver], *, expand_graph: bool = True):
        self.driver_factory = driver_factory
        self.expand_graph = expand_graph

    def retrieve(self, workspace_id: uuid.UUID, question: str) -> tuple[AssistantEvidence, ...]:
        workspace = normalise_workspace_id(workspace_id)
        terms = search_terms(question)
        people_question = project_people_question(question)
        overview = not terms and bool(re.search(r"\b(summarize|summary|overview)\b", question.casefold()))
        if not terms and not overview and not people_question:
            return ()

        @unit_of_work(timeout=10)
        def read(tx):
            if people_question:
                roster = list(tx.run(PEOPLE_EVIDENCE, workspace_id=workspace,
                    roster_terms=["team members", "team roster", "contributors", "developer name", "workload distribution"],
                    sprint_patterns=[rf".*sprint[ _-]*{number}(?:[^0-9].*|$)" for number in dict.fromkeys(
                        number for group in re.findall(r"\bsprints?\s+(\d+(?:\s*(?:,\s*(?:and\s+)?|and\s+|&\s*)\d+)*)", question.casefold())
                        for number in re.findall(r"\d+", group))],
                    body_limit=MAX_SOURCE_CHARS, document_limit=MAX_ARTIFACTS, limit=MAX_GRAPH_EVIDENCE))
                if roster:
                    # Source text supplies names/workload; containment only says
                    # which document lists it, never proves completed work.
                    return [{**dict(row), "path": ({
                        "source": node_key(row["labels"], row["props"]["id"]),
                        "target": f"Document:{row['document_id']}",
                        "source_title": row["props"].get("heading") or "",
                        "target_title": row["document_title"] or "",
                        "type": "SECTION_OF", "origin": "structural", "confidence": "", "evidence": "",
                    },)} for row in roster], []
            nodes = list(tx.run(SEARCH_EVIDENCE, workspace_id=workspace, terms=terms,
                                overview=overview, labels=list(ARTIFACT_LABELS),
                                body_limit=MAX_SOURCE_CHARS, limit=MAX_ARTIFACTS))
            # Keep weak incidental matches from crowding a strong title match.
            # Overview requests intentionally retain the bounded sample.
            if nodes and not overview:
                readable = [row for row in nodes if (row["props"].get("body") or "").strip()]
                candidates = readable or nodes
                best_score = max(row.get("score", 1) for row in candidates)
                nodes = [row for row in candidates if row.get("score", 1) >= best_score / 2]
            keys = [node_key(row["labels"], row["props"]["id"]) for row in nodes]
            edges = []  # Read metadata once after graph expansion below.
            # Preserve lexical seeds; graph discoveries occupy their own slots.
            # Paths are discovery provenance, never substitutes for source text.
            if self.expand_graph and not overview:
                # Gather before choosing: an early high-degree seed must not
                # consume the evidence budget before later seeds are visited.
                seen = {(seed, seed) for seed in keys}
                frontier = [(seed, seed, (), "") for seed in keys]
                candidates = []
                for depth in range(MAX_HOPS):
                    following = {seed: [] for seed in keys}
                    for seed, key, path, previous_type in frontier:
                        neighbors = tx.run(EXPAND_EVIDENCE, workspace_id=workspace,
                                           key=key, previous_type=previous_type, terms=terms,
                                           labels=list(ARTIFACT_LABELS),
                                           body_limit=MAX_SOURCE_CHARS, limit=MAX_NEIGHBORS)
                        for row in neighbors:
                            neighbor_key = node_key(row["labels"], row["props"]["id"])
                            if neighbor_key in keys or (seed, neighbor_key) in seen or len(neighbor_key) > 1000:
                                continue
                            seen.add((seed, neighbor_key))
                            edge_type = row["edge_type"]
                            edge = {
                                "source": node_key(row["source_labels"], row["source_id"]),
                                "target": node_key(row["target_labels"], row["target_id"]),
                                "source_title": row["source_title"] or "",
                                "target_title": row["target_title"] or "",
                                "type": row["relationship_type"],
                                "evidence": row["evidence"] or "",
                                "origin": {"AGENT_RELATIONSHIP": "agent", "MANUAL_RELATIONSHIP": "manual"}.get(edge_type, "structural"),
                                "confidence": row["confidence"] or "",
                            }
                            next_path = (*path, edge)
                            candidate = {**dict(row), "path": next_path, "seed": seed}
                            if (row["props"].get("body") or "").strip():
                                candidates.append(candidate)
                            following[seed].append((seed, neighbor_key, next_path, edge_type))
                    # A bounded round-robin frontier gives every seed a turn
                    # before a hub gets a second continuation.
                    frontier = []
                    for position in range(MAX_NEIGHBORS):
                        for seed in keys:
                            if position < len(following[seed]) and len(frontier) < MAX_NEIGHBORS:
                                frontier.append(following[seed][position])
                    if not frontier:
                        break
                nodes.extend(select_graph_evidence(candidates, terms,
                                                    MAX_GRAPH_EVIDENCE - len(nodes)))
            return nodes, edges

        with self.driver_factory().session() as session:
            nodes, edges = session.execute_read(read)
            keys = [node_key(row["labels"], row["props"]["id"]) for row in nodes]
            @unit_of_work(timeout=10)
            def authors(tx):
                authorships = list(tx.run(AUTHORSHIP_EVIDENCE, workspace_id=workspace, keys=keys,
                                         limit=MAX_GRAPH_EVIDENCE * MAX_RELATIONSHIPS))
                # Include context for graph-discovered artifacts too, not just
                # lexical seeds. Endpoints and the edge are workspace-scoped.
                context = list(tx.run(RELATED_EVIDENCE, workspace_id=workspace, keys=keys,
                                      limit=MAX_GRAPH_EVIDENCE * MAX_RELATIONSHIPS * 2))
                return authorships, context
            if keys:
                authorships, edges = session.execute_read(authors)
            else:
                authorships = []
        result = []
        for row in nodes:
            key = node_key(row["labels"], row["props"]["id"])
            if len(key) > 1000:
                continue
            relationships = []
            for edge in edges:
                source = node_key(edge["source_labels"], edge["source_id"])
                target = node_key(edge["target_labels"], edge["target_id"])
                if key not in (source, target):
                    continue
                relationships.append({"source": source[:1000], "target": target[:1000],
                                      "source_title": (edge.get("source_title") or source)[:120],
                                      "target_title": (edge.get("target_title") or target)[:120],
                                      "type": (edge["relationship_type"] or edge["type"])[:100],
                                      "origin": edge.get("origin") or "structural",
                                      "confidence": edge.get("confidence") or "",
                                      "evidence": (edge["evidence"] or "")[:160]})
                if len(relationships) >= MAX_RELATIONSHIPS:
                    break
            label = next(label for label in ARTIFACT_LABELS if label in row["labels"])
            title = _display_title(label, row["props"]) or key
            facts = tuple(dict.fromkeys(
                f'Indexed authorship: {title[:200]} was authored by GitHub account {str(author["author"])[:120]}.'
                for author in authorships if author.get("author")
                and node_key(author["labels"], author["id"]) == key))[:MAX_RELATIONSHIPS]
            # A citable record says that this link exists in the index. It is
            # deliberately labelled by origin, never rewritten as a proven
            # real-world dependency, decision, implementation, or agreement.
            recorded_links = tuple(
                f'Indexed graph link ({"agent-inferred" if edge["origin"] == "agent" else "user-recorded" if edge["origin"] == "manual" else "structural"}): '
                f'"{edge["source_title"][:80]}" --{edge["type"][:60]}--> "{edge["target_title"][:80]}".'
                for edge in relationships if edge["type"] != "AUTHORED")
            facts = (*facts, *recorded_links)[:MAX_RELATIONSHIPS]
            excerpt_terms = [*terms, "team members", "workload distribution", "developer name"] if people_question else terms
            result.append(AssistantEvidence(citation_id=f"E{len(result) + 1}", node_key=key,
                          title=title[:200], content=evidence_excerpt(row["props"].get("body") or "", excerpt_terms),
                          relationships=tuple(relationships), source_content=row["props"].get("body") or "",
                          path=row.get("path", ()), graph_facts=facts))
        return tuple(result)

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import (
    assistant,
    auth,
    dashboard,
    flags,
    graph,
    connections,
    graph_comments,
    health,
    ingest,
    invites,
    jira,
    members,
    roles,
    source_failures,
    sources,
    uploads,
    workspaces,
)
from app.agent import events as agent_events
from app.pruning import contradiction_jobs
from app.jira import scheduler as jira_scheduler
from app.config import settings
from app.db.neo4j_driver import close_driver
from app.db.postgres import dispose_engine
from app.graph.timeline import (
    register_timeline_listener,
    unregister_timeline_listener,
)
from app.security import validate_encryption_keys


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_encryption_keys()
    register_timeline_listener()
    # US-23: the agent only runs when a Jev key is configured.
    agent_events.configure(
        agent_events.default_factory if settings.connection_agent_enabled else None
    )
    # US-30: the contradiction check shares the agent's Jev key, so it is on
    # exactly when the Connection Agent is.
    contradiction_jobs.configure(
        contradiction_jobs.default_factory if settings.connection_agent_enabled else None
    )
    jira_scheduler.start_scheduler()
    try:
        yield
    finally:
        unregister_timeline_listener()
        jira_scheduler.stop_scheduler()
        close_driver()
        dispose_engine()


app = FastAPI(title="Cortex", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(health.router)
app.include_router(ingest.router)
app.include_router(workspaces.router)
app.include_router(roles.catalogue_router)
app.include_router(roles.router)
app.include_router(assistant.router)
app.include_router(invites.router)
app.include_router(invites.accept_router)
app.include_router(members.router)
# After workspaces.router: both own /api/workspaces, and the more specific
# /{workspace_id}/graph and /{workspace_id}/connections must not be shadowed by
# /{workspace_id}.
app.include_router(graph.router)
app.include_router(dashboard.router)
app.include_router(flags.router)
app.include_router(sources.router)
app.include_router(uploads.router)
# Before graph.router would also work -- the paths are literal and do not
# overlap -- but keeping every /api/workspaces router after workspaces.router
# is the rule that stops /{workspace_id} shadowing anything.
app.include_router(graph_comments.router)
app.include_router(source_failures.router)
app.include_router(connections.router)
app.include_router(jira.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

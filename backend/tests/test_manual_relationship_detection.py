"""Explicit intent, request budgets, permissions, and duplicate protection. No paid calls."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.agent import events
from app.agent.service import RunSummary
from app.api import connections
from app.config import settings
from app.main import app
from app.models import Role
from tests.authz import sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID
from tests.test_connection_agent import art, says, mem  # reuse the isolated fake mutation layer

BASE=f"/api/workspaces/{TEST_WORKSPACE_ID}/connections"


@pytest.fixture
def detection_api(api_db, monkeypatch):
    client,sessions=api_db
    pool=[art(1,'Reliable delivery queue'),art(2,'Reliable delivery queue receipts')]
    store=SimpleNamespace(fetch_artifacts=lambda ws:pool,analysis_summary=lambda ws:{'unanalysed':len(pool),'pending_review':0})
    monkeypatch.setattr(connections,'Neo4jStore',lambda driver:store)
    monkeypatch.setattr(settings,'jev_api_key',SecretStr('fake-key-never-used'))
    monkeypatch.setattr(settings,'connection_agent_confidence_threshold',0.8)
    monkeypatch.setattr(events,'_states',{})
    queued=[]
    monkeypatch.setattr(events,'request_analysis',lambda ws,**kw: queued.append((ws,kw)) or 'run-1')
    app.dependency_overrides[connections.get_neo4j]=lambda:object()
    yield client,sessions,pool,queued
    app.dependency_overrides.pop(connections.get_neo4j,None)


def login(context,role=Role.EDITOR):
    client,sessions,_,_=context
    sign_in_with_role(client,sessions,TEST_WORKSPACE_ID,role)
    return client


def test_preview_is_read_only_and_only_confirmation_starts_a_bounded_job(detection_api):
    client=login(detection_api)
    plan=client.get(BASE+'/plan').json()
    assert plan['candidate_pairs']==plan['comparisons']==1
    assert plan['auto_add_above']==0.8 and plan['max_requests']==1+settings.jev_max_retries
    assert not detection_api[3]
    response=client.post(BASE+'/detect',json={'revision':plan['revision']})
    assert response.status_code==202 and response.json()['run_id']=='run-1'
    assert detection_api[3][0][1]=={'max_pairs':1}


@pytest.mark.parametrize('role',[Role.VIEWER,None])
def test_viewers_and_nonmembers_cannot_preview_or_start_detection(detection_api,role):
    client=login(detection_api,role)
    assert client.get(BASE+'/plan').status_code==403
    assert client.post(BASE+'/detect',json={'revision':'a'*64}).status_code==403
    assert client.post(BASE+'/retry').status_code==403
    assert not detection_api[3]


def test_changed_sources_or_settings_require_a_fresh_estimate(detection_api,monkeypatch):
    client=login(detection_api)
    revision=client.get(BASE+'/plan').json()['revision']
    detection_api[2][0]=replace(detection_api[2][0],body='Edited source evidence')
    assert client.post(BASE+'/detect',json={'revision':revision}).status_code==409
    revision=client.get(BASE+'/plan').json()['revision']
    monkeypatch.setattr(settings,'jev_max_retries',settings.jev_max_retries+1)
    assert client.post(BASE+'/detect',json={'revision':revision}).status_code==409
    assert not detection_api[3]


def test_disabled_detection_and_no_changes_never_queue_work(detection_api,monkeypatch):
    client=login(detection_api)
    revision=client.get(BASE+'/plan').json()['revision']
    monkeypatch.setattr(settings,'jev_api_key',None)
    assert client.post(BASE+'/detect',json={'revision':revision}).status_code==503
    monkeypatch.setattr(settings,'jev_api_key',SecretStr('fake'))
    detection_api[2].clear()
    revision=client.get(BASE+'/plan').json()['revision']
    assert client.post(BASE+'/detect',json={'revision':revision}).json()['status']=='no_changes'
    assert not detection_api[3]


def test_estimate_caps_the_run_and_accounts_for_transport_retries(detection_api,monkeypatch):
    client=login(detection_api)
    detection_api[2][:]=[art(i,'Reliable delivery queue receipts') for i in range(12)]
    monkeypatch.setattr(settings,'connection_agent_max_pairs_per_run',10)
    plan=client.get(BASE+'/plan').json()
    assert plan['candidate_pairs']>10 and plan['comparisons']==10
    assert plan['max_requests']==10*(1+settings.jev_max_retries)


def test_queue_claim_prevents_duplicate_followup_runs_and_reports_completion(monkeypatch):
    submissions=[]
    monkeypatch.setattr(events,'_states',{})
    monkeypatch.setattr(events,'get_driver',lambda:object())
    monkeypatch.setattr(events,'_pool',SimpleNamespace(submit=lambda *args:submissions.append(args)))
    closed=[]
    class Agent:
        jev=SimpleNamespace(close=lambda:closed.append(True))
        def run(self,ws,*,max_pairs):
            assert events.detection_state(ws)['status']=='running'
            assert events.request_analysis(ws,max_pairs=9) is None
            return RunSummary(created=2,considered=max_pairs,limited=True)
    monkeypatch.setattr(events,'_agent_factory',lambda driver:Agent())
    run_id=events.request_analysis(TEST_WORKSPACE_ID,max_pairs=8)
    assert events.detection_state(TEST_WORKSPACE_ID)['status']=='queued'
    assert events.request_analysis(TEST_WORKSPACE_ID,max_pairs=9) is None
    callback,*args=submissions[0]; callback(*args)
    state=events.detection_state(TEST_WORKSPACE_ID)
    assert state['status']=='limited' and state['run_id']==run_id and state['result']['created']==2
    assert len(submissions)==1 and closed==[True]


def test_run_budget_stops_between_artifacts_and_next_manual_run_progresses(mem):
    pool=[art(i,'Reliable delivery queue receipts') for i in range(5)]
    store,jev,agent=mem(pool,says(0.9))
    first=agent.run(TEST_WORKSPACE_ID,max_pairs=4)
    assert first.limited and first.considered==4 and len(jev.calls)==4
    done=len(store.hashes)
    second=agent.run(TEST_WORKSPACE_ID,max_pairs=4)
    assert second.considered<=4 and len(store.hashes)>done


def test_successful_upload_does_not_schedule_detection(api_db,monkeypatch):
    from tests.test_uploads_api import setup,upload
    def unexpected(*args,**kwargs):
        raise AssertionError('Ingestion must never schedule relationship analysis')
    monkeypatch.setattr(events,'request_analysis',unexpected)
    monkeypatch.setattr(events,'_pool',SimpleNamespace(submit=unexpected))
    client,_=setup(api_db)
    try:
        assert upload(client).status_code==201
    finally:
        from app.api.uploads import get_neo4j
        app.dependency_overrides.pop(get_neo4j,None)

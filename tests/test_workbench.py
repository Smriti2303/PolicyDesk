"""The public demo must run against fictional data with no API credentials."""
import asyncio
import json
from importlib import import_module

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope='module')
def client(tmp_path_factory):
    with pytest.MonkeyPatch.context() as config:
        config.setenv('POLICYDESK_DATA_DIR', str(tmp_path_factory.mktemp('fictional-index')))
        config.setenv('POLICYDESK_SEED_DEMO', 'true')
        config.setenv('POLICYDESK_PROVIDER', 'offline')
        config.setenv('POLICYDESK_EMBED_PROVIDER', 'offline')
        server = import_module('server')
        with TestClient(server.app, base_url='http://127.0.0.1:8511', client=('127.0.0.1', 50000)) as app:
            yield app


def sign_in(client, employee):
    response = client.post('/api/demo-login', json={'user': employee})
    assert response.status_code == 200
    return {'X-Demo-CSRF': client.get('/api/session').json()['csrf']}


def ask(client, employee, question):
    headers = sign_in(client, employee)
    answer = client.post('/api/chat', json={'question': question}, headers=headers)
    assert answer.status_code == 200
    events = [json.loads(line[6:]) for line in answer.text.splitlines() if line.startswith('data: ')]
    assert events[0]['type'] == 'status' and events[-1]['type'] == 'done'
    return events[-1]


def test_real_fixture_retrieval_has_page_evidence(client):
    result = ask(client, 'EMP001', 'What is the annual leave allowance?')
    assert '15 working days' in result['answer']
    source = next(row for row in result['sources'] if 'Time-Off Handbook' in row['document'])
    assert source['page'] == 1
    assert client.get(f'/api/documents/{source["document_id"]}/pdf').content.startswith(b'%PDF-')


def test_same_question_returns_only_the_active_accounts_evidence(client):
    first = ask(client, 'EMP001', 'How much is the learning allowance?')
    assert '$650' in first['answer'] and '$850' not in str(first)
    restricted = next(row for row in first['sources'] if 'Product' in row['document'])
    second = ask(client, 'EMP002', 'How much is the learning allowance?')
    assert '$850' in second['answer'] and '$650' not in str(second)
    assert client.get(f'/api/documents/{restricted["document_id"]}/pdf').status_code == 403


def test_service_rejects_untrusted_hosts_and_actions_without_session_token(client):
    assert client.get('/', headers={'Host': 'external.example'}).status_code == 403
    sign_in(client, 'EMP001')
    assert client.post('/api/chat', json={'question': 'How much is the learning allowance?'}).status_code == 403


def test_fictional_travel_matrix_is_available_as_authorized_table_evidence(client):
    result = ask(client, 'EMP001', 'What is the lodging travel reimbursement limit?')
    assert any('Lodging' in row['excerpt'] and '$130' in row['excerpt'] for row in result['sources'])
    assert 'Travel Claims Guide' in str(result['sources'])
    assert '$130' in result['answer'] and '$48' not in result['answer']


def test_model_fragments_reach_browser_before_final_answer(client, monkeypatch):
    module = import_module('public_answers')
    prepared = module.prepare_answer('EMP001', 'What is the annual leave allowance?')
    monkeypatch.setenv('POLICYDESK_PROVIDER', 'ollama')

    class SyntheticStream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def stream(self, method, url, *, headers, json):
            assert method == 'POST' and url.startswith('http://127.0.0.1:') and not headers
            assert json['stream'] is True and 'EMP001' not in str(json)
            return self

        def raise_for_status(self):
            pass

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"15 working days "}}]}'
            yield 'data: {"choices":[{"delta":{"content":"[S1]"}}]}'
            yield 'data: [DONE]'

    monkeypatch.setattr(module.httpx, 'AsyncClient', lambda **_: SyntheticStream())

    async def perform():
        stream = module.stream_answer('What is the annual leave allowance?', prepared)
        return [json.loads(event[6:]) async for event in stream]

    status, first, second, done = asyncio.run(perform())
    assert status['type'] == 'status'
    assert first == {'type': 'delta', 'text': '15 working days '}
    assert second == {'type': 'delta', 'text': '[S1]'}
    assert done['type'] == 'done' and done['answer'] == '15 working days [S1]'

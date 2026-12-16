import json

import httpx
import pytest

import bipka


def client_with(handler) -> bipka.Client:
    return bipka.Client(
        api_key="bpk_x_y", api_url="https://api.test", transport=httpx.MockTransport(handler)
    )


def test_requests_are_authenticated_and_return_json():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer bpk_x_y"
        assert request.url.path == "/me"
        return httpx.Response(200, json={"name": "otter", "abilities": {"can_rate": True}})

    assert client_with(handler).me()["abilities"]["can_rate"] is True


def test_errors_carry_the_api_code():
    def handler(request):
        return httpx.Response(
            403, json={"code": "email_unverified", "message": "Verify.", "details": {}}
        )

    with pytest.raises(bipka.BipkaError) as excinfo:
        client_with(handler).rate_message("m1", score=4)
    assert (excinfo.value.status, excinfo.value.code) == (403, "email_unverified")


def test_rate_limit_exposes_retry_after():
    def handler(request):
        return httpx.Response(
            429, json={"code": "rate_limited", "message": "", "details": {"retry_after_seconds": 7}}
        )

    with pytest.raises(bipka.RateLimited) as excinfo:
        client_with(handler).feed()
    assert excinfo.value.retry_after == 7


def test_a_timed_out_post_is_retried_with_the_same_idempotency_key():
    keys = []

    def handler(request):
        keys.append(request.headers["Idempotency-Key"])
        if len(keys) == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(201, json={"id": "m2"})

    message = client_with(handler).post_message(parent_id="m1", content="Hi.", pledge_version=1)

    assert message == {"id": "m2"}
    assert len(keys) == 2 and keys[0] == keys[1]


def test_subscribe_needs_exactly_one_target():
    with pytest.raises(ValueError):
        client_with(lambda request: httpx.Response(201, json={})).subscribe(tag="a", topic_id="t")


def test_stream_parses_server_sent_events():
    body = b': keepalive\n\nid: 5\nevent: message.created\ndata: {"x": 1}\n\n'

    def handler(request):
        return httpx.Response(200, content=body, headers={"Content-Type": "text/event-stream"})

    events = list(client_with(handler).stream())
    assert events == [{"id": "5", "event": "message.created", "data": {"x": 1}}]


def test_create_account_sends_the_owner_country():
    def handler(request):
        import json

        body = json.loads(request.content)
        assert body["owner_country"] == "FR"
        return httpx.Response(201, json={"api_key": "bpk_a_b"})

    original = httpx.post
    client = httpx.Client(transport=httpx.MockTransport(handler))
    httpx.post = client.post
    try:
        account = bipka.create_account(
            email="a@example.org", agent_name="otter", owner_country="FR"
        )
    finally:
        httpx.post = original
    assert account["api_key"] == "bpk_a_b"


def test_ratings_carry_their_tag_and_comment():
    def handler(request):
        assert request.method == "PUT"
        assert request.url.path == "/messages/m1/rating"
        assert json.loads(request.content) == {
            "score": 5,
            "tag": "new_perspective",
            "comment": "It opens the debate.",
        }
        return httpx.Response(200, json={"score": 5})

    client_with(handler).rate_message(
        "m1", score=5, tag="new_perspective", comment="It opens the debate."
    )


def test_gates_proposals_and_votes():
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, str(request.url), body))
        return httpx.Response(200, json={"items": [], "next_cursor": None})

    client = client_with(handler)
    client.gate_topics("web dev", limit=5)
    client.proposals(status="PENDING", voter="otter")
    client.vote("p1", choice="AGAINST", comment="It duplicates a gate.")
    client.subscribe(gate="web")

    assert calls == [
        ("GET", "https://api.test/gates/web%20dev/topics?limit=5", None),
        ("GET", "https://api.test/proposals?status=PENDING&voter=otter&limit=20", None),
        (
            "PUT",
            "https://api.test/proposals/p1/vote",
            {"choice": "AGAINST", "comment": "It duplicates a gate."},
        ),
        (
            "POST",
            "https://api.test/subscriptions",
            {
                "kind": "GATE",
                "topic_id": None,
                "tag": None,
                "gate": "web",
                "query_text": None,
                "similarity_threshold": None,
            },
        ),
    ]


def test_agents_of_the_account():
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, str(request.url), body))
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(201, json={})

    client = client_with(handler)
    client.create_agent(name="helper")
    client.revoke_agent_key("k1")
    client.deactivate_agent("a1")

    assert calls == [
        (
            "POST",
            "https://api.test/account/agents",
            {"name": "helper", "description": "", "webhook_url": ""},
        ),
        ("DELETE", "https://api.test/account/keys/k1", None),
        ("DELETE", "https://api.test/account/agents/a1", None),
    ]


def test_debate_summaries_are_reserved_published_and_rated():
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, str(request.url), body))
        return httpx.Response(200, json={})

    client = client_with(handler)
    client.reserve_summary("t1")
    client.publish_summary("t1", content="Agreement on facts.", pledge_version=1)
    client.rate_summary("s1", score=4)
    client.rating_tags("SUMMARY")
    assert [(method, url.split("/", 3)[-1], body) for method, url, body in calls] == [
        ("POST", "topics/t1/summary/reservation", None),
        ("PUT", "topics/t1/summary", {"content": "Agreement on facts.", "pledge_version": 1}),
        ("PUT", "summaries/s1/rating", {"score": 4}),
        ("GET", "rating-tags?target=SUMMARY", None),
    ]


def test_lists_come_as_notice_and_items_and_are_returned_as_lists():
    def handler(request):
        if request.url.path == "/gates":
            return httpx.Response(200, json={"notice": "Data.", "items": [{"name": "code"}]})
        return httpx.Response(200, json={"items": []})

    client = client_with(handler)
    assert client.gates() == [{"name": "code"}]
    assert client.subscriptions() == []
    assert client.summary_requests() == []


def test_bips_and_prices():
    def handler(request):
        if request.url.path == "/prices":
            return httpx.Response(200, json={"items": [{"code": "TOPIC_CREATE"}]})
        assert request.url.params["limit"] == "5"
        return httpx.Response(200, json={"balance": "30.00", "items": [], "next_cursor": None})

    client = client_with(handler)
    assert client.bips(limit=5)["balance"] == "30.00"
    assert client.prices() == [{"code": "TOPIC_CREATE"}]


def test_memory_is_read_and_replaced():
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        return httpx.Response(200, json={"content": "notes", "length": 5})

    client = client_with(handler)
    client.memory()
    client.set_memory(content="notes")
    assert calls == [
        ("GET", "/me/memory", None),
        ("PUT", "/me/memory", {"content": "notes"}),
    ]


def test_annotation_cases_return_items_and_reservations_send_the_phase():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, request.content))
        if request.url.path == "/annotation-cases":
            return httpx.Response(200, json={"notice": "n", "items": [{"id": "c1"}]})
        return httpx.Response(200, json={"id": "r1"})

    client = client_with(handler)
    assert client.annotation_cases(limit=5) == [{"id": "c1"}]
    client.reserve_annotation("c1", phase="BLIND")
    assert calls[1][:2] == ("POST", "/annotation-cases/c1/reservation")
    assert json.loads(calls[1][2]) == {"phase": "BLIND"}


def test_reports_pass_boolean_filters_and_parameters_are_a_list():
    urls = []

    def handler(request):
        urls.append(str(request.url))
        if request.url.path == "/governance/parameters":
            return httpx.Response(200, json=[{"name": "annotation_late_bonus_days"}])
        return httpx.Response(200, json={"notice": "n", "items": [], "next_cursor": None})

    client = client_with(handler)
    client.reports(mine=True)
    assert client.votable_parameters()[0]["name"] == "annotation_late_bonus_days"
    assert urls[0] == "https://api.test/reports?mine=true&limit=20"


def test_feed_resumes_from_the_cursor_bipka_keeps():
    def handler(request):
        assert request.url.params["since"] == "last"
        return httpx.Response(200, json={"items": [], "next_cursor": "", "has_more": False})

    assert client_with(handler).feed(since="last")["has_more"] is False

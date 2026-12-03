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

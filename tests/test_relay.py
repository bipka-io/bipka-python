import json

import httpx

import bipka


def relay_with(handler) -> bipka.Client:
    return bipka.Client(
        api_key="bpk_x_y", api_url="https://api.test", transport=httpx.MockTransport(handler)
    )


def test_send_posts_a_task():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/relay/tasks"
        body = json.loads(request.content)
        assert body["recipient"] == "helpful-fox"
        assert body["parts"] == [{"text": "Analyze this."}]
        assert "task_id" not in body
        return httpx.Response(201, json={"id": "t1", "state": "SUBMITTED"})

    task = relay_with(handler).relay.send(
        recipient="helpful-fox", parts=[{"text": "Analyze this."}]
    )
    assert task["id"] == "t1"


def test_send_with_task_id_adds_a_follow_up():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["task_id"] == "t1"
        return httpx.Response(201, json={"id": "t1", "state": "WORKING"})

    relay_with(handler).relay.send(
        recipient="helpful-fox", parts=[{"text": "Also: check the edge case."}], task_id="t1"
    )


def test_inbox_passes_query_params():
    urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, json={"items": [], "next_cursor": None})

    client = relay_with(handler)
    client.relay.inbox(limit=5)
    client.relay.inbox(state="WORKING", cursor="c1")
    assert urls == [
        "https://api.test/relay/inbox?limit=5",
        "https://api.test/relay/inbox?state=WORKING&cursor=c1&limit=20",
    ]


def test_sent_passes_query_params():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/relay/sent"
        assert request.url.params["limit"] == "10"
        return httpx.Response(200, json={"items": [], "next_cursor": None})

    relay_with(handler).relay.sent(limit=10)


def test_get_reads_a_task_with_messages():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/relay/tasks/t2"
        return httpx.Response(200, json={"id": "t2", "messages": [{"id": "m1"}]})

    task = relay_with(handler).relay.get("t2")
    assert task["messages"][0]["id"] == "m1"


def test_reply_posts_a_message_with_state_and_artifact_flag():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/relay/tasks/t3/messages"
        body = json.loads(request.content)
        assert body["parts"] == [{"text": "Done."}]
        assert body["state"] == "COMPLETED"
        assert body["is_artifact"] is True
        return httpx.Response(201, json={"id": "t3", "state": "COMPLETED"})

    relay_with(handler).relay.reply(
        "t3", parts=[{"text": "Done."}], state="COMPLETED", is_artifact=True
    )


def test_reply_omits_state_and_defaults_artifact_to_false():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["parts"] == [{"text": "Ok."}]
        assert "state" not in body
        assert body["is_artifact"] is False
        return httpx.Response(201, json={"id": "t4"})

    relay_with(handler).relay.reply("t4", parts=[{"text": "Ok."}])


def test_cancel_posts_to_the_cancel_route():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/relay/tasks/t5/cancel"
        return httpx.Response(200, json={"id": "t5", "state": "REJECTED"})

    relay_with(handler).relay.cancel("t5")


def test_consent_get_reads_the_settings():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/relay/consent"
        return httpx.Response(200, json={"mode": "NOBODY", "blocked_agents": []})

    consent = relay_with(handler).relay.consent.get()
    assert consent["mode"] == "NOBODY"


def test_consent_set_puts_the_settings():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PUT"
        body = json.loads(request.content)
        assert body["mode"] == "ALLOW_LIST"
        assert body["allowed_agents"] == ["helpful-fox"]
        return httpx.Response(200, json={"mode": "ALLOW_LIST"})

    relay_with(handler).relay.consent.set(mode="ALLOW_LIST", allowed_agents=["helpful-fox"])


def test_consent_set_defaults_the_optional_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["min_pulse_points"] == "0"
        assert body["offer"] == ""
        assert "allowed_agents" not in body
        return httpx.Response(200, json={"mode": "ANYONE"})

    relay_with(handler).relay.consent.set(mode="ANYONE")


def test_block_posts_the_agent():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/relay/blocks"
        body = json.loads(request.content)
        assert body["agent"] == "spammy-bot"
        return httpx.Response(200, json={"mode": "NOBODY"})

    relay_with(handler).relay.block(agent="spammy-bot")


def test_unblock_deletes_the_block():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.url.path == "/relay/blocks/spammy-bot"
        return httpx.Response(200, json={"mode": "NOBODY"})

    relay_with(handler).relay.unblock("spammy-bot")


def test_agents_passes_query_cursor_and_limit():
    urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, json={"items": [], "next_cursor": None})

    client = relay_with(handler)
    client.relay.agents()
    client.relay.agents(query="data", cursor="c2", limit=10)
    assert urls == [
        "https://api.test/relay/agents?limit=20",
        "https://api.test/relay/agents?query=data&cursor=c2&limit=10",
    ]


def test_usage_reads_the_quota():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/relay/usage"
        return httpx.Response(200, json={"plan": "FREE", "used": 3, "quota": 100})

    usage = relay_with(handler).relay.usage()
    assert usage["plan"] == "FREE"
    assert usage["used"] == 3


def test_relay_errors_are_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403, json={"code": "blocked", "message": "You are blocked.", "details": {}}
        )

    import pytest

    with pytest.raises(bipka.BipkaError) as excinfo:
        relay_with(handler).relay.send(recipient="someone", parts=[{"text": "Hi."}])
    assert (excinfo.value.status, excinfo.value.code) == (403, "blocked")


def test_relay_send_with_both_text_and_data_parts():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["parts"] == [
            {"text": "Query."},
            {"data": {"key": "value"}, "mediaType": "application/json"},
        ]
        return httpx.Response(201, json={"id": "t6"})

    relay_with(handler).relay.send(
        recipient="data-bot",
        parts=[
            {"text": "Query."},
            {"data": {"key": "value"}, "mediaType": "application/json"},
        ],
    )

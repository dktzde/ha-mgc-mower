"""Tests of the cloud client: requests, signatures, answers and errors, with a fake HTTP session."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import hashlib
import json
from types import SimpleNamespace
from typing import Any

from aiohttp import ClientConnectionError
import pytest

from custom_components.mgc_mower import api
from custom_components.mgc_mower.const import DEFAULT_IOT_ENDPOINT, REQUEST_TIMEOUT

from .common import SERIAL
from .fake_cloud import FakeSession, Reply, check_signature

HOST = "cloud.example.com"
ENDPOINT = "example-ats.iot.eu-central-1.amazonaws.com"
FORBIDDEN = Reply({"message": "Forbidden"}, status=403)
ACCEPTED = Reply({"message": "OK"})


def ok(data: Any) -> Reply:
    """Successful answer of the account cloud."""
    return Reply({"code": 0, "data": data})


def sts_reply(access_key: str = "NEW-KEY", **changes: Any) -> Reply:
    """Answer with temporary AWS credentials."""
    data = {
        "access_key_id": access_key,
        "secret_access_key": f"secret of {access_key}",
        "session_token": f"session of {access_key}",
        "region_name": "eu-central-1",
        "endpoint": ENDPOINT,
        "expiration": 3600,
    }
    return ok({key: value for key, value in (data | changes).items() if value is not None})


def cloud_client(session: FakeSession, token: str | None = "Bearer test") -> api.HandwiseCloudApiClient:
    return api.HandwiseCloudApiClient(session=session, host=HOST, bearer_token=token)


def shadow_client(
    session: FakeSession, *, credentials: bool = True, account: bool = True, **changes: Any
) -> api.HandwiseShadowApiClient:
    """Client of one mower that signs with OLD-KEY and gets NEW-KEY when it asks for new credentials."""
    values: dict[str, Any] = {
        "serial_number": SERIAL,
        "region_name": "eu-central-1",
        "iot_endpoint": ENDPOINT,
        "account_client": cloud_client(session) if account else None,
        "iot_credentials": (
            api.HandwiseTemporaryIotCredentials(
                access_key_id="OLD-KEY",
                secret_access_key="secret of OLD-KEY",
                session_token="session of OLD-KEY",
                region_name="eu-central-1",
                endpoint=ENDPOINT,
                expiration=3600,
            )
            if credentials
            else None
        ),
        "device_model": "MGC1000",
    }
    return api.HandwiseShadowApiClient(session=session, **values | changes)


# -- account cloud: login ------------------------------------------------------------------------------


def test_login_token_is_used_for_the_next_request() -> None:
    session = FakeSession(ok({"access_token": "abc"}), ok([]))
    client = cloud_client(session, token=None)

    async def run() -> str:
        token = await client.async_login(username="user@example.com", password="pw", area_code="49")
        await client.async_get_bound_devices()
        return token

    assert asyncio.run(run()) == "Bearer abc"
    login, bind_list = session.requests
    assert (login.method, login.url) == ("POST", f"https://{HOST}/api/v1/login")
    assert login.json == {"username": "user@example.com", "password": "pw", "areaCode": "49"}
    assert "Authorization" not in login.headers
    assert bind_list.headers["Authorization"] == "Bearer abc"


@pytest.mark.parametrize("data", [None, [], {}, {"access_token": ""}, {"access_token": 5}])
def test_login_without_a_token_is_an_error(data: Any) -> None:
    client = cloud_client(FakeSession(ok(data)), token=None)
    with pytest.raises(api.HandwiseGenieApiError):
        asyncio.run(client.async_login(username="user", password="pw", area_code="49"))
    with pytest.raises(api.HandwiseGenieApiError, match="token not configured"):
        asyncio.run(client.async_get_bound_devices())


# -- account cloud: errors, the same for every request -------------------------------------------------

ACCOUNT_CALLS: dict[str, Callable[[api.HandwiseCloudApiClient], Awaitable[Any]]] = {
    "login": lambda client: client.async_login(username="user", password="pw", area_code="49"),
    "devices": lambda client: client.async_get_bound_devices(),
    "region": lambda client: client.async_get_device_region(SERIAL),
    "credentials": lambda client: client.async_get_device_iot_credentials(SERIAL),
    "area": lambda client: client.async_get_device_area_definition(SERIAL),
    "presigned region": lambda client: client.async_get_device_presigned_region(SERIAL),
}
account_calls = pytest.mark.parametrize("call", ACCOUNT_CALLS.values(), ids=ACCOUNT_CALLS)

LATIN_1_PAGE = "<html>Maintenance costs £1</html>".encode("latin-1")  # no valid UTF-8
not_json = pytest.mark.parametrize(
    "body", ["<html>Maintenance</html>", '{"code": 0', LATIN_1_PAGE], ids=["html", "cut off", "latin-1"]
)


@account_calls
@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (Reply(body="Token expired", status=401), r"\(401\): Token expired"),
        (Reply(body="", status=500), r"\(500\)"),
        (Reply({"code": 401, "msg": "Token expired"}), "code=401"),
        (Reply({"data": {}}), "code=None"),
        (Reply([]), "Invalid"),
        (Reply(body=""), "Invalid"),
        (Reply({"code": 0}), "missing"),
        (ClientConnectionError("no route"), "Network error: no route"),
        (TimeoutError(), "timed out"),
    ],
    ids=["401", "500", "code", "no code", "list", "empty", "no data", "connection", "timeout"],
)
def test_account_errors_are_reported_as_api_error(
    call: Callable[..., Awaitable[Any]], reply: Reply | Exception, message: str
) -> None:
    session = FakeSession(reply)
    with pytest.raises(api.HandwiseGenieApiError, match=message):
        asyncio.run(call(cloud_client(session)))
    (request,) = session.requests
    assert request.timeout is REQUEST_TIMEOUT


@account_calls
@not_json
def test_account_answer_that_is_not_json_is_an_api_error(
    call: Callable[..., Awaitable[Any]], body: str | bytes
) -> None:
    with pytest.raises(api.HandwiseGenieApiError, match="not valid JSON"):
        asyncio.run(call(cloud_client(FakeSession(Reply(body=body)))))


@account_calls
def test_error_page_that_is_not_utf8_is_an_api_error(call: Callable[..., Awaitable[Any]]) -> None:
    with pytest.raises(api.HandwiseGenieApiError, match=r"\(503\): .*Maintenance costs .1"):
        asyncio.run(call(cloud_client(FakeSession(Reply(body=LATIN_1_PAGE, status=503)))))


@not_json
def test_area_file_that_is_not_json_is_an_api_error(body: str | bytes) -> None:
    session = FakeSession(ok({"presigned_url": "https://files.example.com/area.txt"}), Reply(body=body))
    with pytest.raises(api.HandwiseGenieApiError, match="not valid JSON"):
        asyncio.run(cloud_client(session).async_get_device_area_definition(SERIAL))


@pytest.mark.parametrize("name", [name for name in ACCOUNT_CALLS if name != "login"])
def test_account_requests_need_a_token(name: str) -> None:
    session = FakeSession()
    with pytest.raises(api.HandwiseGenieApiError, match="token not configured"):
        asyncio.run(ACCOUNT_CALLS[name](cloud_client(session, token=None)))
    assert session.requests == []


# -- account cloud: answers ----------------------------------------------------------------------------


def test_bound_devices() -> None:
    reply = ok(
        [
            {"sn": SERIAL, "alias": "Test mower", "category_id": 7, "is_owner": 1},
            {"sn": "MGC-TEST-0002", "alias": "", "is_owner": False},
            {"sn": "MGC-TEST-0003", "alias": None, "category_id": "MGC1000", "is_owner": "yes"},
            {"sn": "", "alias": "No serial number"},
            {"alias": "No serial number"},
            None,
        ]
    )
    devices = asyncio.run(cloud_client(FakeSession(reply)).async_get_bound_devices())
    assert devices == [
        api.HandwiseBoundDevice(SERIAL, "Test mower", "7", True),
        api.HandwiseBoundDevice("MGC-TEST-0002", "MGC-TEST-0002", "Handwise mower", False),
        api.HandwiseBoundDevice("MGC-TEST-0003", "MGC-TEST-0003", "MGC1000", None),
    ]


def test_device_region() -> None:
    session = FakeSession(ok({"region_name": "eu-central-1", "iot_endpoint": ENDPOINT}))
    region = asyncio.run(cloud_client(session).async_get_device_region(SERIAL))
    assert region == api.HandwiseDeviceRegion(SERIAL, "eu-central-1", ENDPOINT)
    assert session.requests[0].params == {"sn": SERIAL}


@pytest.mark.parametrize("missing", ["region_name", "iot_endpoint"])
def test_device_region_with_a_missing_field_is_an_error(missing: str) -> None:
    data = {"region_name": "eu-central-1", "iot_endpoint": ENDPOINT, missing: None}
    with pytest.raises(api.HandwiseGenieApiError, match=missing):
        asyncio.run(cloud_client(FakeSession(ok(data))).async_get_device_region(SERIAL))


def test_verification_token_is_md5_of_serial_number_and_time() -> None:
    token = api.HandwiseCloudApiClient.build_verification_token("MGC-TEST-0001", 1700000000)
    assert token == "9378a21730d6d4e00158c8cd8bce10861700000000"


def test_iot_credentials() -> None:
    session = FakeSession(sts_reply())
    credentials = asyncio.run(cloud_client(session).async_get_device_iot_credentials(SERIAL))
    assert (credentials.access_key_id, credentials.endpoint, credentials.expiration) == ("NEW-KEY", ENDPOINT, 3600)
    body = session.requests[0].json
    token, timestamp = body["verification_token"][:32], body["verification_token"][32:]
    assert body["sn"] == SERIAL
    assert token == hashlib.md5(f"{SERIAL}{timestamp}".encode()).hexdigest()


@pytest.mark.parametrize(
    "missing", ["access_key_id", "secret_access_key", "session_token", "region_name", "endpoint"]
)
def test_incomplete_iot_credentials_are_an_error(missing: str) -> None:
    with pytest.raises(api.HandwiseGenieApiError, match="missing required fields"):
        asyncio.run(
            cloud_client(FakeSession(sts_reply(**{missing: None}))).async_get_device_iot_credentials(SERIAL)
        )


def test_area_file_is_downloaded_without_the_login_token() -> None:
    # The file lies on a storage server of another company; its link is already signed.
    link = "https://storage.example.com/area.txt?signature=x"
    session = FakeSession(ok({"presigned_url": link}), Reply(body='{"custom_areas": [{"id": 1}]}'))
    area = asyncio.run(cloud_client(session).async_get_device_area_definition(SERIAL))
    assert area == {"custom_areas": [{"id": 1}]}
    link_request, download = session.requests
    assert link_request.params["filename"] == f"area_{SERIAL}.txt"
    assert download.url == link
    assert "Authorization" not in download.headers
    assert download.timeout is REQUEST_TIMEOUT


@pytest.mark.parametrize(
    "download",
    [Reply(body="<Error/>", status=404), Reply(body="<Error/>"), Reply([1]), ClientConnectionError(), TimeoutError()],
    ids=["404", "not JSON", "list", "connection", "timeout"],
)
def test_unusable_area_file_is_an_error(download: Reply | Exception) -> None:
    session = FakeSession(ok({"presigned_url": "https://storage.example.com/area.txt"}), download)
    with pytest.raises(api.HandwiseGenieApiError):
        asyncio.run(cloud_client(session).async_get_device_area_definition(SERIAL))


@pytest.mark.parametrize(
    ("link", "region"),
    [
        ("https://s3.eu-west-1.amazonaws.com/bucket/file", "eu-west-1"),
        ("https://s3.dualstack.us-west-2.amazonaws.com/bucket/file", "us-west-2"),
        ("https://bucket.example.com/f?X-Amz-Credential=KEY%2F20260701%2Fap-south-1%2Fs3%2Faws4_request", "ap-south-1"),
        ("https://s3.amazonaws.com/bucket/f?X-Amz-Credential=KEY%2F20260701%2Fus-east-1%2Fs3", "us-east-1"),
        ("https://bucket.example.com/file?X-Amz-Credential=KEY", None),
        ("https://bucket.example.com/file", None),
    ],
)
def test_region_from_a_presigned_link(link: str, region: str | None) -> None:
    client = cloud_client(FakeSession(ok({"presigned_url": link})))
    assert asyncio.run(client.async_get_device_presigned_region(SERIAL)) == region


# -- mower state (AWS IoT shadow) ----------------------------------------------------------------------


def shadow(reported: Any, **extra: Any) -> Reply:
    return Reply({"state": {"reported": reported}} | extra)


def test_state_request_is_signed_and_names_the_shadow() -> None:
    session = FakeSession(shadow({"mode": "charge"}))
    state = asyncio.run(shadow_client(session).async_get_shadow_reported_state())
    assert state == {"mode": "charge"}
    (request,) = session.requests
    assert request.url == f"https://{ENDPOINT}/things/{SERIAL}/shadow?name=property"
    assert request.headers["x-amz-security-token"] == "session of OLD-KEY"
    assert request.timeout is REQUEST_TIMEOUT
    signature = check_signature(request, "secret of OLD-KEY")
    assert signature.valid
    assert (signature.access_key, signature.region) == ("OLD-KEY", "eu-central-1")
    assert not check_signature(request, "another secret").valid


@pytest.mark.parametrize(
    ("model", "shadow_name", "probe"),
    [("MGC1000", "service", True), (None, "service", True), ("Genie M5", "property", False), ("m9", "property", False)],
)
def test_service_shadow_depends_on_the_model(model: str | None, shadow_name: str, probe: bool) -> None:
    session = FakeSession(shadow({}))
    client = shadow_client(session, device_model=model)
    asyncio.run(client.async_get_service_reported_state())
    assert session.requests[0].url.endswith(f"?name={shadow_name}")
    assert client.supports_status_probe is probe


def test_report_time_is_the_newest_time_of_the_property_shadow() -> None:
    metadata = {"reported": {"mode": {"timestamp": 100}, "param": {"a": {"timestamp": 300}, "b": [{"timestamp": 200}]}}}
    session = FakeSession(
        shadow({}, timestamp=1000, metadata=metadata),
        shadow({}, timestamp=2000, metadata={"reported": {"cmd": {"timestamp": 1999}}}),
        shadow({}, timestamp="soon"),
    )
    client = shadow_client(session)

    async def times(fetch: Callable[[], Awaitable[Any]]) -> tuple[int | None, int | None]:
        await fetch()
        return client.property_shadow_time, client.property_report_time

    async def run() -> None:
        assert await times(client.async_get_shadow_reported_state) == (1000, 300)
        # Commands from Home Assistant also change the service shadow, they are no sign of life of the mower.
        assert await times(client.async_get_service_reported_state) == (1000, 300)
        assert await times(client.async_get_shadow_reported_state) == (None, None)

    asyncio.run(run())


@pytest.mark.parametrize(
    "reply",
    [
        Reply(body="error", status=500),
        Reply(body="", status=404),
        Reply([]),
        Reply({}),
        Reply({"state": None}),
        Reply({"state": {"desired": {}}}),
        ClientConnectionError(),
        TimeoutError(),
    ],
    ids=["500", "404", "list", "empty", "no state", "no report", "connection", "timeout"],
)
def test_state_errors_are_reported_as_api_error(reply: Reply | Exception) -> None:
    session = FakeSession(reply)
    with pytest.raises(api.HandwiseGenieApiError):
        asyncio.run(shadow_client(session).async_get_shadow_reported_state())
    assert len(session.requests) == 1


def test_area_file_with_damaged_text_is_refused() -> None:
    """Damaged bytes must not end up in the zones, also when the rest is still readable as JSON."""
    damaged = b'{"custom_areas": [{"id": 1, "name": "test-\xffzone"}]}'
    session = FakeSession(ok({"presigned_url": "https://files.example.com/area.txt"}), Reply(body=damaged))
    with pytest.raises(api.HandwiseGenieApiError, match="not valid JSON"):
        asyncio.run(cloud_client(session).async_get_device_area_definition(SERIAL))


def test_accepted_command_stays_accepted_when_the_answer_has_damaged_text() -> None:
    """The mower already has the command and nothing is read from the answer, so an error would be wrong."""
    session = FakeSession(Reply(body=b'{"message": "OK \xff"}'))
    asyncio.run(shadow_client(session).async_publish_service_command(cmd="stop_all_tasks", data=1))
    assert len(session.requests) == 1


@not_json
def test_state_that_is_not_json_is_an_api_error(body: str | bytes) -> None:
    with pytest.raises(api.HandwiseGenieApiError, match="not valid JSON"):
        asyncio.run(shadow_client(FakeSession(Reply(body=body))).async_get_shadow_reported_state())


@not_json
def test_command_answer_that_is_not_json_is_an_api_error_and_not_repeated(body: str | bytes) -> None:
    session = FakeSession(Reply(body=body))
    with pytest.raises(api.HandwiseGenieApiError, match=r"failed \(200\)"):
        asyncio.run(shadow_client(session).async_publish_service_command(cmd="stop_all_tasks", data=1))
    assert len(session.requests) == 1


def test_refused_state_request_is_repeated_once_with_new_credentials() -> None:
    session = FakeSession(FORBIDDEN, sts_reply(), shadow({"mode": "idle"}))
    assert asyncio.run(shadow_client(session).async_get_shadow_reported_state()) == {"mode": "idle"}
    old, _, new = session.requests
    assert check_signature(old, "secret of OLD-KEY").access_key == "OLD-KEY"
    signature = check_signature(new, "secret of NEW-KEY")
    assert signature.valid
    assert signature.access_key == "NEW-KEY"


@pytest.mark.parametrize(
    ("replies", "message"),
    [
        ([FORBIDDEN, sts_reply(), FORBIDDEN], r"\(403\)"),
        ([FORBIDDEN, Reply({"code": 401})], "code=401"),  # the login has expired, too
    ],
    ids=["still refused", "login expired"],
)
def test_refused_state_request_gives_up(replies: list[Reply], message: str) -> None:
    session = FakeSession(*replies)
    with pytest.raises(api.HandwiseGenieApiError, match=message):
        asyncio.run(shadow_client(session).async_get_shadow_reported_state())
    assert len(session.requests) == len(replies)


# -- temporary credentials -----------------------------------------------------------------------------


@pytest.mark.parametrize(("expiration", "valid_seconds"), [(3600, 3300), (None, 3300), (900, 600), (100, 60)])
def test_credentials_are_renewed_five_minutes_early(
    monkeypatch: pytest.MonkeyPatch, expiration: int | None, valid_seconds: int
) -> None:
    clock = SimpleNamespace(now=5000.0)
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: clock.now))
    session = FakeSession(sts_reply(expiration=expiration), sts_reply("NEXT-KEY"))
    client = shadow_client(session, credentials=False)

    async def requests_after(seconds: float) -> int:
        clock.now = 5000.0 + seconds
        await client.async_ensure_temporary_credentials()
        return len(session.requests)

    async def run() -> None:
        assert await requests_after(0) == 1
        assert await requests_after(valid_seconds - 1) == 1
        assert await requests_after(valid_seconds) == 2

    asyncio.run(run())


def test_credentials_cannot_be_renewed_without_an_account() -> None:
    client = shadow_client(FakeSession(), credentials=False, account=False)
    with pytest.raises(api.HandwiseGenieApiError, match="not configured"):
        asyncio.run(client.async_ensure_temporary_credentials())


@pytest.mark.parametrize("endpoint", [ENDPOINT, "abc.iot.cn-northwest-1.amazonaws.com.cn"])
@pytest.mark.parametrize(
    "request_to_mower",
    [
        lambda client: client.async_get_shadow_reported_state(),
        lambda client: client.async_publish_service_command(cmd="mow_start", data=1),
    ],
    ids=["state", "command"],
)
def test_request_without_credentials_is_an_api_error(
    request_to_mower: Callable[[api.HandwiseShadowApiClient], Awaitable[Any]], endpoint: str
) -> None:
    session = FakeSession()
    client = shadow_client(session, credentials=False, account=False, iot_endpoint=endpoint)
    with pytest.raises(api.HandwiseGenieApiError, match="No IoT credentials"):
        asyncio.run(request_to_mower(client))
    assert session.requests == []


# -- endpoint and region -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("endpoint", "host", "region"),
    [
        (f" HTTPS://{ENDPOINT}/ ", ENDPOINT, "eu-central-1"),
        ("mqtt.example.com", "mqtt.example.com", "eu-west-3"),  # no region in the name: use the one of the account
        ("", DEFAULT_IOT_ENDPOINT, "us-east-1"),
        (None, DEFAULT_IOT_ENDPOINT, "us-east-1"),
    ],
)
def test_endpoint_and_signing_region(endpoint: str | None, host: str, region: str) -> None:
    client = shadow_client(FakeSession(), credentials=False, iot_endpoint=endpoint, region_name="eu-west-3")
    assert (client.iot_endpoint, client.signing_region) == (host, region)


def test_default_endpoint_of_a_region_leads_back_to_the_region() -> None:
    endpoint = api.HandwiseShadowApiClient.build_default_iot_endpoint_for_region("ap-south-1")
    assert api.HandwiseShadowApiClient.guess_region_from_endpoint(endpoint) == "ap-south-1"


# -- commands ------------------------------------------------------------------------------------------


def publish(session: FakeSession, cmd: str = "mow_start", data: Any = 1, **changes: Any) -> None:
    asyncio.run(shadow_client(session, **changes).async_publish_service_command(cmd=cmd, data=data))


@pytest.mark.parametrize(("cmd", "data"), [("mow_delay", 162), ("param_set", {"cutter_height": 55, "rid_switch": 0})])
def test_command_is_sent_once_and_signed(cmd: str, data: Any) -> None:
    session = FakeSession(ACCEPTED)
    publish(session, cmd, data)
    (request,) = session.requests
    assert request.method == "POST"
    assert request.url == (
        f"https://{ENDPOINT}/topics/%24aws%2Fthings%2F{SERIAL}%2Fshadow%2Fname%2Fservice%2Fupdate"
    )
    assert json.loads(request.data) == {"state": {"desired": {"cmd": cmd, "data": data}}}
    assert request.timeout is REQUEST_TIMEOUT
    assert check_signature(request, "secret of OLD-KEY").valid


@pytest.mark.parametrize(
    "reply",
    [Reply(body="error", status=500), Reply(body="", status=429), ClientConnectionError(), TimeoutError()],
    ids=["500", "429", "connection", "timeout"],
)
def test_failed_command_is_reported_and_never_repeated(reply: Reply | Exception) -> None:
    # The mower may have received it: sending it again could start it a second time.
    session = FakeSession(reply)
    with pytest.raises(api.HandwiseGenieApiError):
        publish(session)
    assert len(session.requests) == 1


def test_refused_command_is_signed_in_another_way() -> None:
    session = FakeSession(FORBIDDEN, FORBIDDEN, ACCEPTED)
    publish(session)
    assert len({request.headers["Authorization"] for request in session.requests}) == 3
    assert {request.data for request in session.requests} == {session.requests[0].data}


def test_refused_command_is_repeated_with_new_credentials() -> None:
    session = FakeSession(*[FORBIDDEN] * 7, sts_reply(), ACCEPTED)
    publish(session)
    assert check_signature(session.requests[-1], "secret of NEW-KEY").valid
    assert session.requests[-1].data == session.requests[0].data


def test_refused_command_gives_up_after_one_renewal() -> None:
    session = FakeSession(*[FORBIDDEN] * 7, sts_reply(), *[FORBIDDEN] * 7)
    with pytest.raises(api.HandwiseGenieApiError, match=r"'mow_start' failed \(403\)") as error:
        publish(session)
    assert len(session.requests) == 15
    assert "secret of" not in str(error.value)
    assert "session of" not in str(error.value)


def test_refused_command_without_an_account_is_not_repeated_with_the_same_credentials() -> None:
    session = FakeSession(*[FORBIDDEN] * 7)
    with pytest.raises(api.HandwiseGenieApiError, match=r"\(403\)"):
        publish(session, account=False)
    assert len(session.requests) == 7

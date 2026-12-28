"""Offline contract checks for Deye Smart and Deye Home."""

import asyncio
import json
import re
from unittest.mock import MagicMock, patch

from aiohttp import ClientRequest, ClientResponseError, ClientSession
from aioresponses import aioresponses
import jwt
import pytest
from yarl import URL

from libdeye import (
    DeyeClient,
    DeyeCloudApi,
    DeyeCloudApiCannotConnectError,
    DeyeCloudApiInvalidAuthError,
    DeyeRegion,
)
from libdeye.cli import main
from scripts.smoke_international import main as smoke_main, smoke

CHINA = "https://api.deye.com.cn/v3/enduser"
HOME = "https://api-da-us.deyecloud.com/v3/enduser"
EMAIL = "test@example.invalid"
PASSWORD = "mock+& 密码"
CID = "63d5b0df098443db906f857003f29d12"


def _token(exp: int) -> str:
    return jwt.encode({"enduserid": "account", "exp": exp}, "mock")


def _ok(data: object) -> dict[str, object]:
    return {"meta": {"code": 0}, "data": data}


@pytest.mark.asyncio
@pytest.mark.parametrize("region", list(DeyeRegion))
async def test_account_contract(region: DeyeRegion) -> None:
    """Check complete login, forced refresh and an empty authenticated list."""
    home = region is DeyeRegion.INTERNATIONAL
    base = HOME if home else CHINA
    login = f"{base}/login/email" if home else f"{base}/login/"
    refresh = f"{base}/refreshToken/"
    devices = f"{base}/deviceList/?app=new"
    token, updated = _token(4000000000), _token(4100000000)
    with aioresponses() as http:
        http.post(login, payload=_ok({"token": token}))
        http.post(refresh, payload=_ok({"token": updated}))
        http.get(devices, payload=_ok([]))
        async with ClientSession() as session:
            client = DeyeClient.from_credentials(
                session, EMAIL, PASSWORD, None, None, region=region
            )
            await client.authenticate()
            assert client.cloud_api.user_id == "account"
            callback = MagicMock()
            client.cloud_api.on_auth_token_refreshed = callback
            await client.cloud_api.refresh_token_if_near_expiry(force=True)
            callback.assert_called_once_with(updated)
            assert await client.list_devices() == []

        request = http.requests["POST", URL(login)][0].kwargs
        refresh_request = http.requests["POST", URL(refresh)][0].kwargs
        if home:
            assert (
                request["headers"]["Content-Type"] == "application/json; charset=utf-8"
            )
            assert request["json"] == {
                "email": EMAIL,
                "password": PASSWORD,
                "appid": "c6faa884-6231-11ef-932a-00505685f729",
                "extend": f'{{"cid":"{CID}","type":0}}',
            }
            assert refresh_request["data"] == {"token": token}
            assert refresh_request.get("json") is None
            wire = ClientRequest(
                "POST",
                URL(refresh),
                data=refresh_request["data"],
                headers=refresh_request.get("headers"),
                loop=asyncio.get_running_loop(),
            )
            assert wire.headers["Content-Type"] == "application/x-www-form-urlencoded"
            assert wire.body is not None
            assert wire.body.decode() == f"token={token}"
        else:
            assert request["json"] == {
                "loginname": EMAIL,
                "password": PASSWORD,
                "appid": "a774310e-a430-11e7-9d4c-00163e0c1b21",
                "pushtype": "Ali",
                "extend": f'{{"cid":"{CID}","type":"1"}}',
            }
            assert refresh_request["json"] == {"token": token}
            assert refresh_request.get("data") is None
        assert (
            http.requests["GET", URL(devices)][0].kwargs["headers"]["Authorization"]
            == f"JWT {updated}"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "token"),
    [
        ("POST", "login/email", None),
        ("POST", "refreshToken/", _token(1)),
        ("GET", "deviceList/?app=new", _token(4100000000)),
    ],
)
async def test_home_http_429(method: str, path: str, token: str | None) -> None:
    """Preserve rate-limit metadata without retrying login or replacing the token."""
    with aioresponses() as http:
        http.add(
            f"{HOME}/{path}",
            method=method,
            status=429,
            headers={"Retry-After": "90"},
            payload={"meta": {"code": 1}, "data": None},
        )
        async with ClientSession() as session:
            api = DeyeCloudApi(
                session, EMAIL, PASSWORD, token, region=DeyeRegion.INTERNATIONAL
            )
            request = api.authenticate if token is None else api.get_device_list
            with pytest.raises(DeyeCloudApiCannotConnectError) as exc:
                await request()

            http.assert_called_once()
            assert api.auth_token == token
            cause = exc.value.__cause__
            assert isinstance(cause, ClientResponseError)
            assert cause.status == 429
            assert cause.headers is not None
            assert cause.headers["Retry-After"] == "90"


@pytest.mark.asyncio
async def test_relogin_and_shared_routes() -> None:
    """Rejected refresh uses the same regional email login and custom CID."""
    token = _token(4100000000)
    with aioresponses() as http:
        http.post(f"{HOME}/refreshToken/", payload={"meta": {"code": 1}})
        http.post(f"{HOME}/login/email", payload=_ok({"token": token}))
        http.get(f"{HOME}/mqttInfo/", payload=_ok({"mqtthost": "classic.invalid"}))
        http.get(
            re.compile(rf"{re.escape(HOME)}/fogmqttinfo/\?random=.+"),
            payload=_ok({"mqtt_host": "fog.invalid"}),
        )
        http.get(
            re.compile(rf"{re.escape(HOME)}/get/properties/\?device_id=dev&random=.+"),
            payload=_ok({"properties": {"Power": 1}}),
        )
        http.post(f"{HOME}/set/properties/", payload=_ok({}))
        http.get(f"{HOME}/productlist/?app=new", payload=_ok({"result": []}))
        async with ClientSession() as session:
            api = DeyeCloudApi(
                session,
                EMAIL,
                PASSWORD,
                _token(1),
                region=DeyeRegion.INTERNATIONAL,
                client_id='custom"id',
            )
            assert (await api.get_deye_platform_mqtt_info())[
                "mqtthost"
            ] == "classic.invalid"
            assert (await api.get_fog_platform_mqtt_info())[
                "mqtt_host"
            ] == "fog.invalid"
            assert (await api.get_fog_platform_device_properties("dev"))["Power"] == 1
            await api.set_fog_platform_device_properties("dev", {"Power": 1})
            assert await api.get_product_list() == []
        login = http.requests["POST", URL(f"{HOME}/login/email")][0].kwargs["json"]
        assert json.loads(login["extend"]) == {"cid": 'custom"id', "type": 0}
        command = http.requests["POST", URL(f"{HOME}/set/properties/")][0].kwargs
        assert command["headers"]["Authorization"] == f"JWT {token}"
        assert command["json"] == {"device_id": "dev", "params": {"Power": 1}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        {"meta": {"code": 1}},
        _ok(None),
        _ok({"token": jwt.encode({"exp": 1}, "mock")}),
        _ok({"token": "broken"}),
    ],
)
async def test_home_auth_errors(response: dict[str, object]) -> None:
    """Invalid credentials and malformed tokens do not trigger cross-region retries."""
    with aioresponses() as http:
        http.post(f"{HOME}/login/email", payload=response)
        async with ClientSession() as session:
            api = DeyeCloudApi(
                session, EMAIL, PASSWORD, region=DeyeRegion.INTERNATIONAL
            )
            with pytest.raises(DeyeCloudApiInvalidAuthError):
                await api.authenticate()
            assert api.auth_token is None
        assert len(http.requests) == 1


@pytest.mark.asyncio
async def test_invalid_list_is_not_empty() -> None:
    """Do not treat unexpected data as a successful empty account."""
    with aioresponses() as http:
        http.get(f"{HOME}/deviceList/?app=new", payload=_ok(None))
        async with ClientSession() as session:
            api = DeyeCloudApi(
                session,
                EMAIL,
                PASSWORD,
                _token(4100000000),
                region=DeyeRegion.INTERNATIONAL,
            )
            with pytest.raises(DeyeCloudApiCannotConnectError):
                await api.get_device_list()


@pytest.mark.asyncio
@pytest.mark.parametrize("rejected", [False, True])
async def test_smoke(rejected: bool, capsys: pytest.CaptureFixture[str]) -> None:
    """Only login, strict refresh and list are allowed. Never print secrets."""
    token = _token(4100000000)
    with aioresponses() as http:
        http.post(f"{HOME}/login/email", payload=_ok({"token": token}))
        http.post(
            f"{HOME}/refreshToken/",
            payload={"meta": {"code": 1, "message": PASSWORD}}
            if rejected
            else _ok({"token": token}),
        )
        http.get(f"{HOME}/deviceList/?app=new", payload=_ok([]))
        assert await smoke(EMAIL, PASSWORD, None) == int(rejected)
        assert sum(map(len, http.requests.values())) == (2 if rejected else 3)
    out, err = capsys.readouterr()
    assert ("refresh failed" in err) if rejected else ("Devices: 0" in out)
    for secret in (token, EMAIL, PASSWORD):
        assert secret not in out + err


@pytest.mark.parametrize(
    ("args", "env", "region"),
    [
        ([], {}, DeyeRegion.CHINA),
        ([], {"DEYE_REGION": "international"}, DeyeRegion.INTERNATIONAL),
        (
            ["--region", "international"],
            {"DEYE_REGION": "china"},
            DeyeRegion.INTERNATIONAL,
        ),
    ],
)
def test_cli_region(args: list[str], env: dict[str, str], region: DeyeRegion) -> None:
    """Resolve region and CID through the real argument parser."""
    with (
        patch("sys.argv", ["deye-cli", *args, "devices"]),
        patch(
            "libdeye.cli.load_config",
            return_value=env | {"DEYE_AUTH_TOKEN": "mock", "DEYE_CLIENT_ID": "stable"},
        ),
        patch("libdeye.cli.DeyeCloudApi") as api,
        patch("libdeye.cli.list_devices"),
    ):
        main()
    assert api.call_args.kwargs == {"region": region, "client_id": "stable"}


def test_bad_region() -> None:
    """A misspelled region must not send credentials to the default host."""
    with (
        patch("sys.argv", ["deye-cli", "devices"]),
        patch("libdeye.cli.load_config", return_value={"DEYE_REGION": "invalid"}),
        pytest.raises(SystemExit) as exc,
    ):
        main()
    assert exc.value.code == 2


def test_smoke_requires_secure_input() -> None:
    """An unavailable terminal must stop the check before any HTTP request."""
    with (
        patch("scripts.smoke_international.getpass", side_effect=EOFError),
        patch("scripts.smoke_international.smoke") as check,
    ):
        assert smoke_main() == 2
        check.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [TimeoutError(), ValueError("invalid JSON")])
async def test_login_transport_error(error: Exception) -> None:
    """Classify unreachable or unreadable login responses as connection errors."""
    with aioresponses() as http:
        http.post(f"{HOME}/login/email", exception=error)
        async with ClientSession() as session:
            api = DeyeCloudApi(
                session, EMAIL, PASSWORD, region=DeyeRegion.INTERNATIONAL
            )
            with pytest.raises(DeyeCloudApiCannotConnectError):
                await api.authenticate()

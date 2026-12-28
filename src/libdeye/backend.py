"""Regional Deye end-user API settings."""

from dataclasses import dataclass
from enum import StrEnum
import json

from .const import (
    DEFAULT_CLIENT_ID,
    DEYE_API_END_USER_ENDPOINT,
    DEYE_LOGIN_PARAM_APP_ID,
)


class DeyeRegion(StrEnum):
    """Account region, determined by the app used to register."""

    CHINA = "china"
    INTERNATIONAL = "international"


@dataclass(frozen=True)
class Backend:
    """Wire format differences between Deye Smart and Deye Home."""

    endpoint: str
    app_id: str
    login_path: str
    email_login: bool
    form_refresh: bool

    def login_payload(
        self, username: str, password: str, client_id: str | None
    ) -> dict[str, str]:
        """Build the login JSON, including the nested JSON string."""
        extend = json.dumps(
            {
                "cid": client_id or DEFAULT_CLIENT_ID,
                "type": 0 if self.email_login else "1",
            },
            separators=(",", ":"),
        )
        return {
            "appid": self.app_id,
            "password": password,
            "extend": extend,
            **(
                {"email": username}
                if self.email_login
                else {"loginname": username, "pushtype": "Ali"}
            ),
        }


BACKENDS = {
    DeyeRegion.CHINA: Backend(
        endpoint=DEYE_API_END_USER_ENDPOINT,
        app_id=DEYE_LOGIN_PARAM_APP_ID,
        login_path="login/",
        email_login=False,
        form_refresh=False,
    ),
    DeyeRegion.INTERNATIONAL: Backend(
        endpoint="https://api-da-us.deyecloud.com/v3/enduser",
        app_id="c6faa884-6231-11ef-932a-00505685f729",
        login_path="login/email",
        email_login=True,
        form_refresh=True,
    ),
}

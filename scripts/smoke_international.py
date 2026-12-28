"""Read-only Deye Home login, refresh and device list check."""

import asyncio
from getpass import GetPassWarning, getpass
import os
import sys
import warnings

from aiohttp import ClientSession, ClientTimeout

from libdeye import DeyeCloudApi, DeyeRegion


async def smoke(email: str, password: str, client_id: str | None) -> int:
    """Check only account endpoints and keep response content out of output."""
    stage = "login"
    try:
        async with ClientSession(timeout=ClientTimeout(total=30)) as session:
            api = DeyeCloudApi(
                session,
                email,
                password,
                region=DeyeRegion.INTERNATIONAL,
                client_id=client_id,
            )
            await api.authenticate()
            stage = "refresh"
            await api.refresh_token_if_near_expiry(force=True, allow_relogin=False)
            stage = "device list"
            devices = await api.get_device_list()
    except Exception as err:  # noqa: BLE001 - never print response bodies or credentials
        sys.stderr.write(f"{stage} failed ({type(err).__name__})\n")
        return 1
    sys.stdout.write(f"Login and refresh succeeded. Devices: {len(devices)}\n")
    return 0


def main() -> int:
    """Read credentials without echo or command-line arguments."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            email = getpass("Deye Home email: ").strip()
            password = getpass("Deye Home password: ")
        except EOFError, GetPassWarning, KeyboardInterrupt:
            sys.stderr.write("A secure interactive terminal is required.\n")
            return 2
    if not email or not password:
        sys.stderr.write("Both credentials are required.\n")
        return 2
    return asyncio.run(smoke(email, password, os.getenv("DEYE_CLIENT_ID")))


if __name__ == "__main__":
    sys.exit(main())

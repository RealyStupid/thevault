"""Manual, regtest-only RPC connectivity and five-user API lifecycle checks."""

import argparse
import asyncio
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from typing import cast
from urllib.parse import urlsplit

from pydantic import ValidationError

from core.config import Configs, get_config
from core.crypto.exceptions import BitcoinBackendError
from core.crypto.providers.bitcoin_core import BitcoinCoreAdapter


USER_COUNT = 5
DEPOSIT_AMOUNT = Decimal("0.1")
TRANSFER_AMOUNT = Decimal("0.01")
WITHDRAWAL_AMOUNT = Decimal("0.005")
REQUEST_TIMEOUT_SECONDS = 30


class ClientTestError(RuntimeError):
    """A test precondition or lifecycle assertion failed."""


def _is_loopback_url(url: str) -> bool:
    """Accept only HTTP URLs pointing to a loopback host."""
    parsed = urlsplit(url)
    return (
        parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    )


def validate_test_target(config: Configs, api_url: str) -> None:
    """Refuse to run mutating test actions outside local development regtest."""
    if config.ENVIRONMENT != "development":
        raise ClientTestError("Client lifecycle tests require ENVIRONMENT=development")
    if config.BITCOIN_NETWORK != "regtest":
        raise ClientTestError("Client lifecycle tests require BITCOIN_NETWORK=regtest")
    if not _is_loopback_url(api_url):
        raise ClientTestError("The test API URL must use HTTP on a loopback host")
    if not _is_loopback_url(config.BITCOIN_RPC_URL):
        raise ClientTestError("The Bitcoin RPC URL must use HTTP on a loopback host")
    if config.BITCOIN_CLIENT_TEST_WALLET == config.BITCOIN_RPC_WALLET:
        raise ClientTestError(
            "BITCOIN_CLIENT_TEST_WALLET must differ from BITCOIN_RPC_WALLET"
        )


class ApiClient:
    """Small standard-library HTTP client for the local FastAPI endpoints."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, object] | None = None,
        token: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> object:
        """Send a JSON request and raise a useful error for non-2xx responses."""
        request_headers = {"Accept": "application/json"}
        request_headers.update(headers or {})
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if token is not None:
            request_headers["Authorization"] = f"Bearer {token}"

        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(
                request,
                timeout=REQUEST_TIMEOUT_SECONDS,
            ) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            response_body = exc.read().decode("utf-8", errors="replace")
            try:
                details = json.loads(response_body)
            except json.JSONDecodeError:
                details = response_body
            raise ClientTestError(
                f"{method} {path} returned HTTP {exc.code}: {details}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ClientTestError(
                f"Could not reach API at {self.base_url}: {exc.reason}"
            ) from exc

        if not payload:
            return None
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ClientTestError(
                f"{method} {path} returned a non-JSON response"
            ) from exc


def _object(value: object, context: str) -> dict[str, object]:
    """Require a JSON object at an API or RPC boundary."""
    if not isinstance(value, dict):
        raise ClientTestError(f"{context} did not return a JSON object")
    return cast(dict[str, object], value)


def _array(value: object, context: str) -> list[object]:
    """Require a JSON array at an API or RPC boundary."""
    if not isinstance(value, list):
        raise ClientTestError(f"{context} did not return a JSON array")
    return cast(list[object], value)


def _text(value: object, context: str) -> str:
    """Require a non-empty JSON string."""
    if not isinstance(value, str) or not value:
        raise ClientTestError(f"{context} did not return a usable string")
    return value


def _amount(value: object, context: str) -> Decimal:
    """Parse an API decimal amount without relying on float arithmetic."""
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ClientTestError(f"{context} did not return a valid amount") from exc


def _rpc_string(value: object, context: str) -> str:
    """Read an RPC result expected to be a non-empty string."""
    return _text(value, context)


async def check_rpc(config: Configs) -> dict[str, object]:
    """Confirm regtest RPC, configured wallet access, and wallet balance access."""
    adapter = BitcoinCoreAdapter(config)
    chain_info = _object(
        await adapter.call_node("getblockchaininfo"),
        "getblockchaininfo",
    )
    if chain_info.get("chain") != "regtest":
        raise ClientTestError(
            f"Expected regtest, but Bitcoin Core reports {chain_info.get('chain')!r}"
        )

    wallet_info = _object(await adapter.call("getwalletinfo"), "getwalletinfo")
    balances = await adapter.get_balance_summary()
    return {
        "rpc": "reachable",
        "chain": chain_info["chain"],
        "wallet": wallet_info.get("walletname", config.BITCOIN_RPC_WALLET),
        "wallet_balances_btc": {
            key: str(value) for key, value in balances.items()
        },
    }


async def _ensure_test_wallet(
    adapter: BitcoinCoreAdapter,
    wallet_name: str,
) -> None:
    """Create the separate faucet wallet or load it if it already exists."""
    wallet_directory = _object(
        await adapter.call_node("listwalletdir"),
        "listwalletdir",
    )
    saved_wallets = _array(wallet_directory.get("wallets"), "listwalletdir.wallets")
    saved_names: set[str] = set()
    for item in saved_wallets:
        if isinstance(item, dict):
            name = cast(dict[str, object], item).get("name")
            if isinstance(name, str):
                saved_names.add(name)
    if wallet_name not in saved_names:
        await adapter.call_node("createwallet", wallet_name)

    loaded_wallets = _array(await adapter.call_node("listwallets"), "listwallets")
    loaded_names = {item for item in loaded_wallets if isinstance(item, str)}
    if wallet_name not in loaded_names:
        await adapter.call_node("loadwallet", wallet_name)


def _api_health(api: ApiClient, config: Configs) -> None:
    """Check API reachability and matching development/regtest configuration."""
    health = _object(api.request("GET", "/api/health"), "/api/health")
    if health.get("status") != "ok":
        raise ClientTestError(f"API health check failed: {health}")
    if health.get("environment") != "development":
        raise ClientTestError(
            f"API environment mismatch: expected development, got "
            f"{health.get('environment')!r}"
        )
    if health.get("bitcoin_network") != "regtest":
        raise ClientTestError(
            f"API Bitcoin network mismatch: expected regtest, got "
            f"{health.get('bitcoin_network')!r}"
        )
    if health.get("bitcoin_broadcast_enabled") != config.BITCOIN_BROADCAST_ENABLED:
        raise ClientTestError(
            "API broadcast setting differs from the local test process "
            "environment"
        )


def _create_user(api: ApiClient, run_id: str, index: int) -> dict[str, str]:
    """Register, authenticate, and create one BTC account and deposit address."""
    handle = f"ct_{run_id}_{index}"
    email = f"{handle}@example.test"
    password = secrets.token_urlsafe(24)
    user = _object(
        api.request(
            "POST",
            "/api/auth/register",
            body={"handle": handle, "email": email, "password": password},
        ),
        "user registration",
    )
    token_response = _object(
        api.request(
            "POST",
            "/api/auth/token",
            body={"email": email, "password": password},
        ),
        "user login",
    )
    token = _text(token_response.get("access_token"), "user login")
    account = _object(
        api.request(
            "POST",
            "/api/accounts",
            body={"asset": "BTC"},
            token=token,
        ),
        "account creation",
    )
    account_id = _text(account.get("id"), "account creation")
    listed_accounts = _array(
        api.request("GET", "/api/accounts", token=token),
        "account listing after creation",
    )
    if not any(
        isinstance(item, dict) and item.get("id") == account_id
        for item in listed_accounts
    ):
        raise ClientTestError(
            f"Created account {account_id} was not visible to its authenticated "
            f"user {handle}"
        )
    address = _object(
        api.request(
            "POST",
            "/api/crypto/deposit-addresses",
            body={"account_id": account_id},
            token=token,
        ),
        "deposit address creation",
    )
    return {
        "handle": handle,
        "user_id": _text(user.get("id"), "user registration"),
        "token": token,
        "account_id": account_id,
        "deposit_address": _text(address.get("address"), "deposit address creation"),
    }


def _sync_deposit(api: ApiClient, user: dict[str, str]) -> None:
    """Sync one user's confirmed output and assert a repeat sync is idempotent."""
    response = _object(
        api.request(
            "POST",
            "/api/crypto/deposits/sync?asset=BTC",
            token=user["token"],
        ),
        "deposit sync",
    )
    if response.get("credited") != 1:
        raise ClientTestError(
            f"Expected one confirmed deposit for {user['handle']}; got {response}"
        )

    repeated = _object(
        api.request(
            "POST",
            "/api/crypto/deposits/sync?asset=BTC",
            token=user["token"],
        ),
        "repeat deposit sync",
    )
    if repeated.get("credited") != 0:
        raise ClientTestError(
            f"Repeated deposit sync credited an output again: {repeated}"
        )


def _transfer_between_users(api: ApiClient, users: list[dict[str, str]]) -> None:
    """Transfer BTC in a ring so every test user sends to another account."""
    for index, sender in enumerate(users):
        recipient = users[(index + 1) % len(users)]
        result = _object(
            api.request(
                "POST",
                "/api/crypto/transfers",
                body={
                    "source_account_id": sender["account_id"],
                    "destination_account_id": recipient["account_id"],
                    "amount": str(TRANSFER_AMOUNT),
                },
                token=sender["token"],
            ),
            "internal transfer",
        )
        if result.get("status") != "completed":
            raise ClientTestError(f"Internal transfer did not complete: {result}")


async def _withdraw_from_each_user(
    api: ApiClient,
    adapter: BitcoinCoreAdapter,
    config: Configs,
    users: list[dict[str, str]],
    destination_wallet: str,
) -> list[str]:
    """Broadcast one small regtest withdrawal per user and test idempotent retry."""
    txids: list[str] = []
    for index, user in enumerate(users):
        destination = _rpc_string(
            await adapter.call_wallet(destination_wallet, "getnewaddress"),
            "faucet getnewaddress",
        )
        idempotency_key = f"client-test-{secrets.token_hex(12)}-{index}"
        body = {
            "account_id": user["account_id"],
            "amount": str(WITHDRAWAL_AMOUNT),
            "destination": destination,
        }
        headers = {"Idempotency-Key": idempotency_key}
        result = _object(
            api.request(
                "POST",
                "/api/crypto/withdrawals",
                body=body,
                token=user["token"],
                headers=headers,
            ),
            "regtest withdrawal",
        )
        txid = _text(result.get("blockchain_tx_hash"), "regtest withdrawal")
        if result.get("status") != "broadcast":
            raise ClientTestError(f"Withdrawal did not broadcast: {result}")

        retry = _object(
            api.request(
                "POST",
                "/api/crypto/withdrawals",
                body=body,
                token=user["token"],
                headers=headers,
            ),
            "idempotent withdrawal retry",
        )
        if retry.get("id") != result.get("id"):
            raise ClientTestError("Withdrawal retry created a second transaction")
        txids.append(txid)

    miner_address = _rpc_string(
        await adapter.call_wallet(destination_wallet, "getnewaddress"),
        "faucet getnewaddress",
    )
    await adapter.call_node(
        "generatetoaddress",
        config.BITCOIN_MIN_CONFIRMATIONS,
        miner_address,
    )
    for txid in txids:
        transaction = _object(
            await adapter.call("gettransaction", txid),
            "vault gettransaction",
        )
        confirmations = transaction.get("confirmations")
        if (
            not isinstance(confirmations, int)
            or confirmations < config.BITCOIN_MIN_CONFIRMATIONS
        ):
            raise ClientTestError(
                f"Withdrawal {txid} did not reach the confirmation threshold"
            )
    return txids


def _assert_balances(
    api: ApiClient,
    users: list[dict[str, str]],
    expected_balance: Decimal,
) -> list[dict[str, str]]:
    """Check each user's visible account balance after all test operations."""
    summaries: list[dict[str, str]] = []
    for user in users:
        accounts = _array(
            api.request("GET", "/api/accounts", token=user["token"]),
            "account listing",
        )
        matching = [
            _object(item, "account listing")
            for item in accounts
            if isinstance(item, dict)
            and item.get("id") == user["account_id"]
        ]
        if len(matching) != 1:
            raise ClientTestError(
                f"Could not find exactly one account for {user['handle']}"
            )
        actual = _amount(matching[0].get("balance_cache"), "account balance")
        if actual != expected_balance:
            raise ClientTestError(
                f"{user['handle']} balance was {actual}, expected {expected_balance}"
            )
        summaries.append(
            {
                "handle": user["handle"],
                "account_id": user["account_id"],
                "balance_btc": str(actual),
            }
        )
    return summaries


async def run_lifecycle(
    config: Configs,
    api_url: str,
    *,
    with_withdrawals: bool,
    admin_token: str | None,
) -> dict[str, object]:
    """Run the bounded five-user, serial regtest lifecycle against the API."""
    validate_test_target(config, api_url)
    if with_withdrawals and not config.BITCOIN_BROADCAST_ENABLED:
        raise ClientTestError(
            "Withdrawals require BITCOIN_BROADCAST_ENABLED=true in the API and test process"
        )

    api = ApiClient(api_url)
    _api_health(api, config)
    adapter = BitcoinCoreAdapter(config)
    rpc_result = await check_rpc(config)
    faucet_wallet = config.BITCOIN_CLIENT_TEST_WALLET
    await _ensure_test_wallet(adapter, faucet_wallet)

    run_id = secrets.token_hex(4)
    users = [_create_user(api, run_id, index) for index in range(1, USER_COUNT + 1)]
    faucet_address = _rpc_string(
        await adapter.call_wallet(faucet_wallet, "getnewaddress"),
        "test faucet getnewaddress",
    )
    await adapter.call_node("generatetoaddress", 101, faucet_address)
    for user in users:
        await adapter.call_wallet(
            faucet_wallet,
            "sendtoaddress",
            user["deposit_address"],
            float(DEPOSIT_AMOUNT),
        )
    await adapter.call_node(
        "generatetoaddress",
        config.BITCOIN_MIN_CONFIRMATIONS,
        faucet_address,
    )

    for user in users:
        _sync_deposit(api, user)
    _transfer_between_users(api, users)

    withdrawal_txids: list[str] = []
    expected_balance = DEPOSIT_AMOUNT
    if with_withdrawals:
        withdrawal_txids = await _withdraw_from_each_user(
            api,
            adapter,
            config,
            users,
            faucet_wallet,
        )
        expected_balance -= WITHDRAWAL_AMOUNT

    account_summaries = _assert_balances(api, users, expected_balance)
    reconciliation: object | None = None
    if admin_token:
        reconciliation = api.request(
            "POST",
            "/api/crypto/reconciliation",
            body={"asset": "BTC"},
            token=admin_token,
        )

    return {
        "result": "passed",
        "network": config.BITCOIN_NETWORK,
        "rpc": rpc_result,
        "users_created": USER_COUNT,
        "deposits_per_user_btc": str(DEPOSIT_AMOUNT),
        "internal_transfer_per_user_btc": str(TRANSFER_AMOUNT),
        "withdrawals_per_user_btc": (
            str(WITHDRAWAL_AMOUNT) if with_withdrawals else "not_run"
        ),
        "withdrawal_txids": withdrawal_txids,
        "accounts": account_summaries,
        "reconciliation": reconciliation,
    }


def main() -> int:
    """Parse the selected manual test mode and report failures explicitly."""
    parser = argparse.ArgumentParser(
        description="Local Bitcoin regtest connectivity and five-user lifecycle checks."
    )
    parser.add_argument(
        "mode",
        choices=("rpc-check", "lifecycle"),
        help="Check node and configured wallet RPC, or run the five-user API scenario.",
    )
    parser.add_argument(
        "--api-url",
        default="http://127.0.0.1:8000",
        help="Loopback base URL for the local FastAPI app.",
    )
    parser.add_argument(
        "--with-withdrawals",
        action="store_true",
        help="Also broadcast small regtest withdrawals; requires broadcast enabled.",
    )
    args = parser.parse_args()

    try:
        config = get_config()
        validate_test_target(config, args.api_url)
        if args.mode == "rpc-check":
            result = asyncio.run(check_rpc(config))
        else:
            result = asyncio.run(
                run_lifecycle(
                    config,
                    args.api_url,
                    with_withdrawals=args.with_withdrawals,
                    admin_token=os.environ.get("CLIENT_TEST_ADMIN_TOKEN"),
                )
            )
    except (BitcoinBackendError, ClientTestError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    except ValidationError as exc:
        fields = sorted(
            {
                ".".join(str(part) for part in error["loc"])
                for error in exc.errors()
            }
        )
        print(
            "FAILED: Invalid environment configuration in "
            + ", ".join(fields),
            file=sys.stderr,
        )
        return 1

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

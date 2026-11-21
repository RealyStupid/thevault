"""Safety checks for the manual regtest client-test utility."""

import unittest

from client_test import ClientTestError, validate_test_target
from core.config import Configs
from core.security import hash_password


class ClientTestSafetyTests(unittest.TestCase):
    """Ensure mutating test runs are restricted to local development regtest."""

    def test_allows_loopback_development_regtest(self) -> None:
        config = Configs(
            _env_file=None,
            ENVIRONMENT="development",
            BITCOIN_NETWORK="regtest",
            BITCOIN_RPC_URL="http://127.0.0.1:18443",
            BITCOIN_RPC_WALLET="vault",
            BITCOIN_CLIENT_TEST_WALLET="client-test-faucet",
        )

        validate_test_target(config, "http://127.0.0.1:8000")

    def test_rejects_non_regtest_network(self) -> None:
        config = Configs(
            _env_file=None,
            ENVIRONMENT="development",
            BITCOIN_NETWORK="testnet",
            BITCOIN_RPC_URL="http://127.0.0.1:18332",
        )

        with self.assertRaisesRegex(ClientTestError, "BITCOIN_NETWORK=regtest"):
            validate_test_target(config, "http://127.0.0.1:8000")

    def test_rejects_non_loopback_api(self) -> None:
        config = Configs(
            _env_file=None,
            ENVIRONMENT="development",
            BITCOIN_NETWORK="regtest",
            BITCOIN_RPC_URL="http://127.0.0.1:18443",
        )

        with self.assertRaisesRegex(ClientTestError, "loopback"):
            validate_test_target(config, "http://example.test:8000")

    def test_rejects_same_faucet_and_vault_wallet(self) -> None:
        config = Configs(
            _env_file=None,
            ENVIRONMENT="development",
            BITCOIN_NETWORK="regtest",
            BITCOIN_RPC_URL="http://127.0.0.1:18443",
            BITCOIN_RPC_WALLET="vault",
            BITCOIN_CLIENT_TEST_WALLET="vault",
        )

        with self.assertRaisesRegex(ClientTestError, "must differ"):
            validate_test_target(config, "http://127.0.0.1:8000")


class LoginVerificationTests(unittest.TestCase):
    """Verify that the exact password used for registration is accepted."""

    def test_password_round_trip(self) -> None:
        password = "test-generated-token_abc-123"
        hashed = hash_password(password)
        from core.security import verify_password

        self.assertTrue(verify_password(password, hashed))


if __name__ == "__main__":
    unittest.main()

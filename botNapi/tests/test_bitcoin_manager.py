"""Tests for the local Bitcoin Core manager's input validation and monitoring."""

import json
import os
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import crypto.bitcoin.bitcoin_manager as bitcoin_manager
from crypto.bitcoin.bitcoin_manager import (
    BitcoinManager,
    ManagerError,
    daily_transaction_totals,
    normalize_network,
    validate_chain_name,
)


class BitcoinManagerTests(unittest.TestCase):
    def test_manager_runtime_and_gpg_paths_stay_under_botnapi(self) -> None:
        for path in (
            bitcoin_manager.CORE_ROOT,
            bitcoin_manager.CHAIN_ROOT,
            bitcoin_manager.CHAIN_FILE,
            bitcoin_manager.GPG_ROOT,
            bitcoin_manager.GPG_HOME,
            bitcoin_manager.GPG_KEYS_ROOT,
            bitcoin_manager.GPG_TEMP_ROOT,
        ):
            with self.subTest(path=path):
                self.assertTrue(path.resolve().is_relative_to(bitcoin_manager.BOTNAPI_ROOT))

        with patch.dict(
            os.environ,
            {"GNUPGHOME": "/tmp/other-gnupg", "TMPDIR": "/tmp"},
        ):
            environment = BitcoinManager._gpg_environment()
        self.assertEqual(environment["GNUPGHOME"], str(bitcoin_manager.GPG_HOME))
        self.assertEqual(environment["TMPDIR"], str(bitcoin_manager.GPG_TEMP_ROOT))

    def test_manager_refuses_external_installer_paths(self) -> None:
        with self.assertRaises(ManagerError):
            BitcoinManager._require_botnapi_path(Path("/tmp/outside"))

    def test_signature_validation_requires_the_pinned_primary_or_subkey(self) -> None:
        self.assertTrue(
            BitcoinManager._has_trusted_valid_signature(
                "[GNUPG:] VALIDSIG "
                "CFB16E21C950F67FA95E558F2EEB9F5CC09526C1 "
                "2026-10-27 1793109535 0 4 0 1 8 00 "
                "E777299FC265DD04793070EB944D35F9AC3DB76A"
            )
        )
        self.assertFalse(
            BitcoinManager._has_trusted_valid_signature(
                "[GNUPG:] VALIDSIG "
                "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA "
                "2026-10-27 1793109535 0 4 0 1 8 00 "
                "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
            )
        )
        self.assertFalse(
            BitcoinManager._has_trusted_valid_signature(
                "[GNUPG:] BADSIG E777299FC265DD04793070EB944D35F9AC3DB76A"
            )
        )

    def test_normalizes_network_aliases_for_bitcoin_core(self) -> None:
        self.assertEqual(normalize_network("mainnet"), "main")
        self.assertEqual(normalize_network("testnet"), "test")
        self.assertEqual(normalize_network("regtest"), "regtest")

    def test_rejects_unknown_network_and_path_like_chain_names(self) -> None:
        with self.assertRaises(ManagerError):
            normalize_network("production")
        for name in ("../outside", "/tmp/chain", "", "."):
            with self.subTest(name=name), self.assertRaises(ManagerError):
                validate_chain_name(name)

    def test_daily_totals_separate_received_and_sent_wallet_activity(self) -> None:
        today = date(2026, 11, 21)
        timestamp = datetime(2026, 11, 21, 12, tzinfo=timezone.utc).timestamp()
        totals = daily_transaction_totals(
            [
                {"category": "receive", "amount": 0.25, "time": timestamp},
                {"category": "send", "amount": -0.1, "timereceived": timestamp},
                {"category": "immature", "amount": 50, "time": timestamp},
            ],
            today=today,
        )
        self.assertEqual(totals[today], (0.25, 0.1))
        self.assertEqual(len(totals), 14)

    def test_multiple_chains_get_distinct_local_ports_and_configs(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch.object(bitcoin_manager, "ROOT", root),
                patch.object(bitcoin_manager, "BOTNAPI_ROOT", root),
                patch.object(bitcoin_manager, "CHAIN_ROOT", root / "chain"),
                patch.object(bitcoin_manager, "CHAIN_FILE", root / "chains.json"),
            ):
                manager = BitcoinManager()
                with patch.object(manager, "_port_available", return_value=True):
                    first = manager.create_chain("first", "regtest")
                    second = manager.create_chain("second", "regtest")

                self.assertEqual(first["rpc_port"], "18443")
                self.assertNotEqual(first["rpc_port"], second["rpc_port"])
                self.assertNotEqual(first["p2p_port"], second["p2p_port"])
                config = Path(first["datadir"]) / "bitcoin.conf"
                self.assertIn("rpcport=18443", config.read_text())

    def test_chain_deletion_requires_confirmation_and_removes_only_that_chain(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch.object(bitcoin_manager, "ROOT", root),
                patch.object(bitcoin_manager, "BOTNAPI_ROOT", root),
                patch.object(bitcoin_manager, "CHAIN_ROOT", root / "chain"),
                patch.object(bitcoin_manager, "CHAIN_FILE", root / "chains.json"),
            ):
                manager = BitcoinManager()
                with patch.object(manager, "_port_available", return_value=True):
                    chain = manager.create_chain("remove-me", "regtest")
                    other = manager.create_chain("keep-me", "regtest")
                datadir = Path(chain["datadir"])
                config = datadir / "bitcoin.conf"
                original_config = config.read_text()
                wallet_file = datadir / "regtest" / "wallets" / "test" / "wallet.dat"
                wallet_file.parent.mkdir(parents=True)
                wallet_file.write_text("test wallet")

                with (
                    patch.object(manager, "_local_port_is_active", return_value=False),
                    patch("builtins.input", return_value="remove-me"),
                    self.assertRaises(ManagerError),
                ):
                    manager.delete_chain("remove-me")
                self.assertEqual(config.read_text(), original_config)
                self.assertIn("remove-me", manager.chains)

                with (
                    patch.object(manager, "_local_port_is_active", return_value=True),
                    patch(
                        "builtins.input",
                        side_effect=AssertionError("unexpected prompt"),
                    ),
                    self.assertRaisesRegex(ManagerError, "appears to be running"),
                ):
                    manager.delete_chain("remove-me")
                self.assertTrue(datadir.is_dir())

                with (
                    patch.object(manager, "_local_port_is_active", return_value=False),
                    patch("builtins.input", return_value="DELETE remove-me"),
                ):
                    manager.delete_chain("remove-me")

                self.assertFalse(datadir.exists())
                self.assertNotIn("remove-me", manager.chains)
                self.assertIn("keep-me", manager.chains)
                self.assertEqual(
                    [
                        entry["name"]
                        for entry in json.loads(
                            (root / "chains.json").read_text()
                        )["chains"]
                    ],
                    ["keep-me"],
                )
                self.assertTrue(Path(other["datadir"]).is_dir())


if __name__ == "__main__":
    unittest.main()

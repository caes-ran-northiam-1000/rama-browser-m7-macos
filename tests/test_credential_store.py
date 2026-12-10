"""Tests for benchmark-only read-only credential storage."""
import os
import unittest
from unittest import mock

from rama.credential_store import (
    CredentialWriteDenied, delete_password, set_password,
)


class CredentialStoreTests(unittest.TestCase):
    def test_read_only_policy_rejects_set_and_delete_before_backend(self):
        backend = mock.Mock()
        env = {
            "RAMA_BENCHMARK_TRACE_STARTUP": "1",
            "RAMA_BENCHMARK_READ_ONLY_CREDENTIALS": "1",
        }
        with mock.patch.dict(os.environ, env), \
                mock.patch("rama.credential_store.trace") as trace:
            with self.assertRaises(CredentialWriteDenied):
                set_password(
                    backend, "service", "account", "secret",
                    operation="test.set")
            with self.assertRaises(CredentialWriteDenied):
                delete_password(
                    backend, "service", "account",
                    operation="test.delete")

        backend.set_password.assert_not_called()
        backend.delete_password.assert_not_called()
        self.assertEqual(trace.call_count, 2)
        self.assertEqual(
            trace.call_args_list[0].args[0],
            "credential_store.write.rejected")
        self.assertEqual(
            trace.call_args_list[0].kwargs["operation"], "test.set")
        self.assertEqual(
            trace.call_args_list[1].kwargs["operation"], "test.delete")
        self.assertNotIn(
            "secret",
            repr([call.kwargs for call in trace.call_args_list]))

    def test_normal_mode_still_calls_credential_backend(self):
        backend = mock.Mock()
        env = {
            "RAMA_BENCHMARK_TRACE_STARTUP": "0",
            "RAMA_BENCHMARK_READ_ONLY_CREDENTIALS": "0",
        }
        with mock.patch.dict(os.environ, env):
            set_password(
                backend, "service", "account", "secret",
                operation="test.set")
            delete_password(
                backend, "service", "account", operation="test.delete")

        backend.set_password.assert_called_once_with(
            "service", "account", "secret")
        backend.delete_password.assert_called_once_with(
            "service", "account")


if __name__ == "__main__":
    unittest.main()

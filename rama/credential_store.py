"""Guarded access to the platform credential backend."""
import os

from .startup_trace import timed_stage, trace


class CredentialWriteDenied(PermissionError):
    """A benchmark read-only policy rejected a credential mutation."""


def _read_only():
    return (
        os.environ.get("RAMA_BENCHMARK_TRACE_STARTUP") == "1"
        and os.environ.get("RAMA_BENCHMARK_READ_ONLY_CREDENTIALS") == "1"
    )


def ensure_write_allowed(action, operation, backend):
    if not _read_only():
        return
    backend_type = (
        f"{type(backend).__module__}.{type(backend).__name__}"
        if backend is not None else None
    )
    trace(
        "credential_store.write.rejected",
        action=action,
        operation=operation,
        backend=backend_type,
    )
    raise CredentialWriteDenied(
        f"Credential {action} is disabled in benchmark read-only mode "
        f"({operation}).")


def set_password(backend, service, account, password, *, operation):
    ensure_write_allowed("set", operation, backend)
    with timed_stage(
            "credential_store.set_password",
            operation=operation, backend=type(backend).__name__):
        backend.set_password(service, account, password)


def delete_password(backend, service, account, *, operation):
    ensure_write_allowed("delete", operation, backend)
    with timed_stage(
            "credential_store.delete_password",
            operation=operation, backend=type(backend).__name__):
        backend.delete_password(service, account)

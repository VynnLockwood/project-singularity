"""Imports every module that registers a long action, so the web process and the child process know them all."""
from approvals import jobs as _approvals  # noqa: F401
from duplicates import jobs as _duplicates  # noqa: F401
from search import jobs as _search  # noqa: F401

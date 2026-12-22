"""Connector registry for Personal Life API."""

from connectors.base import BaseConnector, SyncResult
from connectors.github import GitHubConnector

__all__ = ["BaseConnector", "SyncResult", "GitHubConnector"]

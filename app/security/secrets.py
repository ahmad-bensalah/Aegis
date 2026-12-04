"""Secret lookup behind one interface.

``EnvSecretProvider`` reads environment variables. ``KeyVaultSecretProvider`` reads Azure
Key Vault with ``DefaultAzureCredential`` (managed identity in Azure, ``az login`` locally).
Key Vault secret names cannot contain ``_``, so ``AEGIS_LLM_KEY`` maps to ``aegis-llm-key``.
"""

from __future__ import annotations

import os
from typing import Protocol

from app.core.exceptions import ConfigurationError


class SecretProvider(Protocol):
    name: str

    def get(self, key: str) -> str | None: ...


class EnvSecretProvider:
    name = "env"

    def get(self, key: str) -> str | None:
        value = os.environ.get(key)
        return value or None


class KeyVaultSecretProvider:
    name = "keyvault"

    def __init__(self, vault_url: str):
        try:
            from azure.identity import DefaultAzureCredential
            from azure.keyvault.secrets import SecretClient
        except ImportError as exc:  # pragma: no cover - depends on optional extra
            raise ConfigurationError(
                "Key Vault support needs the 'azure' extra: pip install '.[azure]'"
            ) from exc
        self._client = SecretClient(vault_url=vault_url, credential=DefaultAzureCredential())
        self._cache: dict[str, str | None] = {}

    @staticmethod
    def vault_name(key: str) -> str:
        return key.lower().replace("_", "-")

    def get(self, key: str) -> str | None:
        if key in self._cache:
            return self._cache[key]
        from azure.core.exceptions import ResourceNotFoundError

        try:
            value = self._client.get_secret(self.vault_name(key)).value
        except ResourceNotFoundError:
            value = None
        self._cache[key] = value
        return value


def build_secret_provider(kind: str, vault_url: str | None) -> SecretProvider:
    if kind == "keyvault":
        if not vault_url:
            raise ConfigurationError("AEGIS_KEY_VAULT_URL is required when AEGIS_SECRET_PROVIDER=keyvault")
        return KeyVaultSecretProvider(vault_url)
    return EnvSecretProvider()

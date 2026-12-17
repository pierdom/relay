"""The read-only configuration view: every server setting, grouped, with where
its value came from — ``GET /config``, the Relay panel's Configuration tab.

Relay is configured only through the environment (``.env``), and the settings
had grown past forty. This answers "what is this relay actually running with"
without a shell on the host. It changes nothing.

``CATALOGUE`` is the one place a setting gets its group and its secret flag;
``tests/test_config_view.py`` fails when a field of ``config.Settings`` is in
neither ``CATALOGUE`` nor ``HIDDEN``, so a new setting can't go missing here.

**Secrets never leave the process.** A secret reports only whether it is set;
``RELAY_API_KEYS`` reports its key names (``name:key`` — the key is the secret).
The view is still full-access only: the sign-in allowlist, redirect hosts and
key names are not for a restricted key.
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import STARTUP_FIELDS_SET, STARTUP_VALUES, Settings, settings
from .identity import Actor
from .models import ConfigGroup, ConfigResponse, ConfigSetting
from .service._common import _require_full_access


@dataclass(frozen=True)
class Spec:
    group: str
    secret: bool = False


# Group order is display order; within a group, CATALOGUE order is row order.
GROUPS = (
    "Vault organisation",
    "Vault and features",
    "Semantic search",
    "Attachments",
    "API keys",
    "Browser sign-in",
    "MCP",
)

CATALOGUE: dict[str, Spec] = {
    # How the vault is organised — the settings a Settings page will edit first.
    "relay_domains": Spec("Vault organisation"),
    "relay_folder_fallbacks": Spec("Vault organisation"),
    "default_ttl_hours": Spec("Vault organisation"),
    "cleanup_interval_minutes": Spec("Vault organisation"),
    "vault_path": Spec("Vault and features"),
    "relay_base_url": Spec("Vault and features"),
    "history_enabled": Spec("Vault and features"),
    "watch_enabled": Spec("Vault and features"),
    "api_docs": Spec("Vault and features"),
    "embedding_enabled": Spec("Semantic search"),
    "embedding_provider": Spec("Semantic search"),
    "embedding_model": Spec("Semantic search"),
    "embedding_dimensions": Spec("Semantic search"),
    "embedding_api_base": Spec("Semantic search"),
    "embedding_api_key": Spec("Semantic search", secret=True),
    "embedding_query_prefix": Spec("Semantic search"),
    "embedding_document_prefix": Spec("Semantic search"),
    "embedding_batch_size": Spec("Semantic search"),
    "embedding_timeout_seconds": Spec("Semantic search"),
    "embedding_threads": Spec("Semantic search"),
    "embedding_idle_unload_seconds": Spec("Semantic search"),
    "attachment_max_mb": Spec("Attachments"),
    "attachment_upload_ttl_seconds": Spec("Attachments"),
    "attachment_fetch_timeout_seconds": Spec("Attachments"),
    "fetch_allow_private": Spec("Attachments"),
    "api_key": Spec("API keys", secret=True),
    "api_keys": Spec("API keys", secret=True),  # names shown, keys never (_value)
    "api_key_scopes": Spec("API keys"),
    "oidc_issuer": Spec("Browser sign-in"),
    "oidc_client_id": Spec("Browser sign-in"),
    "oidc_client_secret": Spec("Browser sign-in", secret=True),
    "oidc_allowed_subs": Spec("Browser sign-in"),
    "oidc_allowed_emails": Spec("Browser sign-in"),
    "session_secret": Spec("Browser sign-in", secret=True),
    "session_max_age_hours": Spec("Browser sign-in"),
    "secure_cookies": Spec("Browser sign-in"),
    "mcp_oauth_enabled": Spec("MCP"),
    "mcp_required_scopes": Spec("MCP"),
    "mcp_allowed_redirect_hosts": Spec("MCP"),
    "mcp_oauth_allow_dcr": Spec("MCP"),
}

# Settings the server holds but doesn't use: the terminal UI reads these on its
# own machine, so the server's copy would only mislead.
HIDDEN = frozenset({"relay_palette", "relay_transparent"})


def env_name(field: str) -> str:
    """The variable a setting is read from: its first alias, else its name in
    capitals (pydantic-settings matches either case)."""
    alias = Settings.model_fields[field].validation_alias
    choices = getattr(alias, "choices", None)
    if choices:
        return str(choices[0])
    if isinstance(alias, str):
        return alias
    return field.upper()


def _value(field: str, value: object) -> str | int | float | bool | None:
    if field == "api_keys":
        # The names are the identities in commits and `updated_by`; the keys stay here.
        return ", ".join(settings.named_api_keys) or None
    if CATALOGUE[field].secret:
        return None
    return value  # type: ignore[return-value]


def _setting(field: str) -> ConfigSetting:
    spec = CATALOGUE[field]
    current = getattr(settings, field)
    default = Settings.model_fields[field].default
    return ConfigSetting(
        name=env_name(field),
        value=_value(field, current),
        default=None if spec.secret else default,
        secret=spec.secret,
        is_set=bool(current) if spec.secret else current not in ("", None),
        source="env" if field in STARTUP_FIELDS_SET else "default",
        changed_at_runtime=current != STARTUP_VALUES.get(field, current),
    )


def build(*, actor: Actor | None = None) -> ConfigResponse:
    """``GET /config``. Full access only, like every vault-wide operation."""
    _require_full_access(actor)
    groups = [
        ConfigGroup(name=g, settings=[_setting(f) for f, spec in CATALOGUE.items() if spec.group == g])
        for g in GROUPS
    ]
    return ConfigResponse(groups=groups)

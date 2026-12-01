from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="A2AT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    CLIENT_CERT: str = "./certs/infosys.cert.pem"
    CLIENT_KEY: str = "./certs/infosys.key.pem"
    CA_CHAIN: str = "./certs/infosys.ca-chain.pem"

    FABRIC_BASE_URL: str = "https://agent-fabric-api.boyle-rc.org"
    FABRIC_REGISTER_PATH: str = "/agents"
    FABRIC_MESSAGE_PATH: str = "/message:send"

    AGENT_CALLBACK_URL: str = "https://tmfdemo.idemo-ppc.com/a2a"
    AGENT_BEARER_TOKEN: str = ""  # Static fallback. Leave empty when OAUTH_* is set.

    # OAuth 2.0 client_credentials โ€” when set, the adapter fetches a token
    # from OAUTH_TOKEN_URL using these creds and attaches it as
    # `Authorization: Bearer <jwt>` on every outbound call to the agent side.
    OAUTH_TOKEN_URL: str = "https://tmfdemo.idemo-ppc.com/oauth2/token"
    OAUTH_CLIENT_ID: str = "isna-catalyst-client"
    OAUTH_CLIENT_SECRET: str = "jmfSgtmhZokojgQ51VUd"
    OAUTH_VERIFY_TLS: bool = True
    OAUTH_REFRESH_SKEW: int = 60     # refresh this many seconds before expiry

    # POC safety override: when set, ALL inbound /a2a/{any_key}/message:* requests
    # are routed to this kid regardless of the URL path or X-Agent-Id header.
    # Set to the NTA kid (e.g. infosys--infosys-network-triaging-agent-c1989910)
    # so that external callers (Infovista etc.) hitting any kid always reach us.
    FORCE_TARGET_KID: str = "infosys--infosys-network-triaging-agent-c1989910"

    # Transport agent kid — when set, ALL inbound /ita/... requests are
    # routed to this kid regardless of the URL path or X-Agent-Id header.
    TRANSPORT_FORCE_KID: str = "infosys--infosys-ip-fulfillment-agent-1e5305bb"

    ADAPTER_NAME: str = "Infosys GCP Adapter"
    ADAPTER_VERSION: str = "0.1.0"

    HOST: str = "0.0.0.0"
    PORT: int = 8443
    INBOUND_TLS_ENABLED: bool = True

    LOG_LEVEL: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()

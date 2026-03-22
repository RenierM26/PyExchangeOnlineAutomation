"""MSAL authentication helpers for Microsoft Graph app-only access."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import msal


class GraphAppOnlyAuthenticator:
    """Acquire Microsoft Graph application tokens using certificate auth."""
    def __init__(self, tenant_id: str, client_id: str, cert_thumbprint: str, cert_path: Path, key_path: Path):
        self.scope = ["https://graph.microsoft.com/.default"]
        self.authority = f"https://login.microsoftonline.com/{tenant_id}"
        private_key = key_path.read_text()
        public_certificate = cert_path.read_text()
        self.app = msal.ConfidentialClientApplication(
            client_id=client_id,
            authority=self.authority,
            client_credential={
                "thumbprint": cert_thumbprint,
                "private_key": private_key,
                "public_certificate": public_certificate,
            },
        )

    def acquire_token(self) -> Dict:
        result = self.app.acquire_token_for_client(scopes=self.scope)
        if "access_token" not in result:
            raise RuntimeError(f"App-only auth failed: {result}")
        return result

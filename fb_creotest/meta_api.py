from __future__ import annotations

import json
import mimetypes
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib import request
from urllib.error import HTTPError, URLError


@dataclass(frozen=True)
class MetaConfig:
    access_token: str
    ad_account_id: str
    api_version: str = "v23.0"

    @classmethod
    def from_env(cls) -> "MetaConfig | None":
        token = os.getenv("META_ACCESS_TOKEN", "").strip()
        account_id = os.getenv("META_AD_ACCOUNT_ID", "").strip()
        version = os.getenv("META_API_VERSION", "v23.0").strip() or "v23.0"
        if not token or not account_id:
            return None
        if not account_id.startswith("act_"):
            account_id = f"act_{account_id}"
        return cls(access_token=token, ad_account_id=account_id, api_version=version)


class MetaApiError(RuntimeError):
    pass


class MetaVideoLibrary:
    def __init__(self, config: MetaConfig | None = None):
        self.config = config if config is not None else MetaConfig.from_env()

    def is_configured(self) -> bool:
        return self.config is not None

    def upload_video(self, path: Path, title: str | None = None) -> dict[str, Any]:
        if self.config is None:
            return {
                "ok": False,
                "dry_run": True,
                "status": "missing_meta_credentials",
                "message": "Set META_ACCESS_TOKEN and META_AD_ACCOUNT_ID to upload videos.",
            }
        if not path.exists():
            raise MetaApiError(f"Video file not found: {path}")

        url = (
            f"https://graph.facebook.com/{self.config.api_version}/"
            f"{self.config.ad_account_id}/advideos"
        )
        fields = {
            "access_token": self.config.access_token,
            "title": title or path.stem,
        }
        body, content_type = self._multipart_body(fields, "source", path)
        req = request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": content_type, "Content-Length": str(len(body))},
        )
        try:
            with request.urlopen(req, timeout=120) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise MetaApiError(f"Meta upload failed: HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise MetaApiError(f"Meta upload failed: {exc.reason}") from exc

        data = json.loads(raw)
        return {
            "ok": True,
            "dry_run": False,
            "status": "uploaded",
            "id": data.get("id"),
            "response": data,
        }

    def _multipart_body(
        self,
        fields: dict[str, str],
        file_field: str,
        path: Path,
    ) -> tuple[bytes, str]:
        boundary = f"----codex-creotest-{uuid.uuid4().hex}"
        chunks: list[bytes] = []
        for name, value in fields.items():
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                    str(value).encode(),
                    b"\r\n",
                ]
            )
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                (
                    f'Content-Disposition: form-data; name="{file_field}"; '
                    f'filename="{path.name}"\r\n'
                ).encode(),
                f"Content-Type: {mime}\r\n\r\n".encode(),
                path.read_bytes(),
                b"\r\n",
                f"--{boundary}--\r\n".encode(),
            ]
        )
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"

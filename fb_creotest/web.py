from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .analytics import build_results_analytics
from .algorithms import FORMAT_CONFIGS, VIDEO_EXTENSIONS, budget_defaults, evaluate_metrics
from .csv_exports import export_test_csv, export_winners_csv
from .meta_api import MetaApiError, MetaVideoLibrary
from .meta_sync import MetaSyncScheduler, MetaSyncService
from .storage import VIDEO_DIR, Database, ensure_data_dirs


META_SYNC_SERVICE = MetaSyncService()
META_SYNC_SCHEDULER = MetaSyncScheduler(META_SYNC_SERVICE)


def json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def safe_filename(filename: str) -> str:
    name = Path(filename).name.strip()
    name = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ._ -]+", "_", name)
    name = name.strip(" .")
    return name or "creative.mp4"


class AdminHandler(BaseHTTPRequestHandler):
    db = Database()

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/":
                self.send_html(APP_HTML)
            elif path == "/api/formats":
                self.send_json(self.formats_payload())
            elif path == "/api/videos":
                self.send_json({"videos": self.db.scan_video_folder()})
            elif path == "/api/tests":
                self.send_json({"tests": self.db.list_tests()})
            elif path == "/api/meta-settings":
                settings = self.db.get_meta_settings()
                self.send_json(
                    {
                        "settings": {
                            "api_version": settings.get("api_version", "v23.0"),
                            "ad_account_ids": settings.get("ad_account_ids", ""),
                            "access_token_set": bool(settings.get("access_token")),
                        }
                    }
                )
            elif path == "/api/meta-sync-status":
                test_id = None
                query = urlparse(self.path).query
                if query:
                    for part in query.split("&"):
                        key, _, value = part.partition("=")
                        if key == "test_id" and value.isdigit():
                            test_id = int(value)
                self.send_json(
                    {
                        "scheduler": META_SYNC_SCHEDULER.status(),
                        "logs": self.db.latest_meta_sync_runs(test_id, limit=8),
                    }
                )
            elif path.startswith("/api/tests/") and path.endswith("/export-test.csv"):
                test_id = int(path.split("/")[3])
                self.send_download(export_test_csv(self.db, test_id))
            elif path.startswith("/api/tests/") and path.endswith("/export-winners.csv"):
                test_id = int(path.split("/")[3])
                test = self.require_test(test_id)
                metrics = self.db.latest_metrics(test_id)
                recommendations = evaluate_metrics(
                    test["format_key"],
                    float(test["target_cpa"]),
                    metrics,
                    int(test["test_days"]),
                )
                self.send_download(export_winners_csv(self.db, test_id, recommendations["winners"]))
            elif path.startswith("/api/tests/") and path.endswith("/recommendations"):
                test_id = int(path.split("/")[3])
                test = self.require_test(test_id)
                metrics = self.db.latest_metrics(test_id)
                self.send_json(
                    {
                        "recommendations": evaluate_metrics(
                            test["format_key"],
                            float(test["target_cpa"]),
                            metrics,
                            int(test["test_days"]),
                        ),
                        "metrics_count": len(metrics),
                    }
                )
            elif path.startswith("/api/tests/") and path.endswith("/analytics"):
                test_id = int(path.split("/")[3])
                test = self.require_test(test_id)
                metrics = self.db.latest_metrics(test_id)
                self.send_json(
                    {
                        "test": test,
                        "analytics": build_results_analytics(
                            test["format_key"],
                            float(test["target_cpa"]),
                            int(test["test_days"]),
                            metrics,
                            str(test.get("created_at") or ""),
                        ),
                    }
                )
            elif path.startswith("/api/tests/") and path.endswith("/meta-binding"):
                test_id = int(path.split("/")[3])
                self.require_test(test_id)
                self.send_json({"binding": self.db.get_test_meta_binding(test_id)})
            elif path.startswith("/api/tests/"):
                test_id = int(path.split("/")[3])
                test = self.require_test(test_id)
                self.send_json(
                    {
                        "test": test,
                        "creatives": self.db.get_test_creatives(test_id),
                        "metrics": self.db.latest_metrics(test_id),
                    }
                )
            elif path.startswith("/videos/"):
                self.send_video(path.removeprefix("/videos/"))
            else:
                self.send_error_json(HTTPStatus.NOT_FOUND, "Not found")
        except Exception as exc:
            self.send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/videos/upload":
                self.handle_video_upload()
            elif path == "/api/videos/meta-upload":
                self.handle_meta_upload()
            elif path == "/api/meta-settings":
                settings = self.db.save_meta_settings(self.read_json())
                self.send_json(
                    {
                        "ok": True,
                        "settings": {
                            "api_version": settings.get("api_version", "v23.0"),
                            "ad_account_ids": settings.get("ad_account_ids", ""),
                            "access_token_set": bool(settings.get("access_token")),
                        },
                    }
                )
            elif path.startswith("/api/videos/") and path.endswith("/concept"):
                video_id = int(path.split("/")[3])
                payload = self.read_json()
                self.db.update_video_concept(video_id, str(payload.get("concept") or "General"))
                self.send_json({"ok": True, "videos": self.db.list_videos()})
            elif path == "/api/tests":
                test_id = self.db.create_test_run(self.read_json())
                self.send_json({"ok": True, "test_id": test_id})
            elif path.startswith("/api/tests/") and path.endswith("/meta-binding"):
                test_id = int(path.split("/")[3])
                binding = self.db.save_test_meta_binding(test_id, self.read_json())
                self.send_json({"ok": True, "binding": binding})
            elif path.startswith("/api/tests/") and path.endswith("/sync-meta"):
                test_id = int(path.split("/")[3])
                self.send_json(self.handle_meta_sync(test_id))
            elif path.startswith("/api/tests/") and path.endswith("/metrics-upload"):
                test_id = int(path.split("/")[3])
                rows, filename = self.read_csv_upload()
                count = self.db.save_metrics(test_id, rows, filename)
                self.send_json({"ok": True, "rows": count})
            else:
                self.send_error_json(HTTPStatus.NOT_FOUND, "Not found")
        except ValueError as exc:
            self.send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self.send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

    def formats_payload(self) -> dict[str, Any]:
        formats = []
        for config in FORMAT_CONFIGS.values():
            sample_cpa = 10.0
            budgets = budget_defaults(config.key, sample_cpa)
            formats.append(
                {
                    **config.__dict__,
                    "sample_budget": budgets.__dict__,
                }
            )
        return {"formats": formats}

    def require_test(self, test_id: int) -> dict[str, Any]:
        test = self.db.get_test(test_id)
        if not test:
            raise ValueError(f"Test {test_id} not found")
        return test

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def handle_video_upload(self) -> None:
        parts = self.parse_multipart()
        saved = []
        ensure_data_dirs()
        for part in parts:
            filename = part.get("filename")
            if not filename:
                continue
            clean = safe_filename(filename)
            suffix = Path(clean).suffix.lower()
            if suffix not in VIDEO_EXTENSIONS:
                raise ValueError(f"Unsupported video extension: {suffix}")
            destination = VIDEO_DIR / clean
            if destination.exists():
                stem = destination.stem
                suffix = destination.suffix
                counter = 2
                while destination.exists():
                    destination = VIDEO_DIR / f"{stem}-{counter}{suffix}"
                    counter += 1
            destination.write_bytes(part["content"])
            saved.append(destination.name)
        self.send_json({"ok": True, "saved": saved, "videos": self.db.scan_video_folder()})

    def handle_meta_upload(self) -> None:
        payload = self.read_json()
        ids = [int(item) for item in payload.get("ids", [])]
        videos = self.db.get_videos(ids)
        library = MetaVideoLibrary()
        results = []
        for video in videos:
            try:
                result = library.upload_video(Path(video["path"]), title=Path(video["filename"]).stem)
                if result.get("ok"):
                    self.db.update_video_meta(
                        int(video["id"]),
                        meta_status="uploaded",
                        meta_video_id=str(result.get("id") or ""),
                        meta_response=result.get("response") or result,
                    )
                else:
                    self.db.update_video_meta(
                        int(video["id"]),
                        meta_status=str(result.get("status") or "not_uploaded"),
                        meta_response=result,
                    )
                results.append({"video_id": video["id"], "filename": video["filename"], **result})
            except MetaApiError as exc:
                error = {"ok": False, "status": "error", "message": str(exc)}
                self.db.update_video_meta(int(video["id"]), meta_status="error", meta_response=error)
                results.append({"video_id": video["id"], "filename": video["filename"], **error})
        self.send_json({"ok": True, "configured": library.is_configured(), "results": results})

    def handle_meta_sync(self, test_id: int) -> dict[str, Any]:
        result = META_SYNC_SERVICE.sync_test(test_id, trigger_type="manual")
        return {
            "ok": result.ok,
            "status": result.status,
            "message": result.message,
            "rows": result.rows,
            "details": result.details or {},
        }

    def read_csv_upload(self) -> tuple[list[dict[str, Any]], str | None]:
        parts = self.parse_multipart()
        csv_part = next((part for part in parts if part.get("filename")), None)
        if not csv_part:
            raise ValueError("CSV file is required")
        raw = csv_part["content"]
        for encoding in ("utf-8-sig", "utf-8", "cp1251"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", errors="replace")
        sample = text[:2048]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        rows = [dict(row) for row in reader if any(value for value in row.values())]
        return rows, str(csv_part.get("filename") or "")

    def parse_multipart(self) -> list[dict[str, Any]]:
        content_type = self.headers.get("Content-Type", "")
        match = re.search(r"boundary=(.+)", content_type)
        if not match:
            raise ValueError("multipart boundary is missing")
        boundary = match.group(1).strip().strip('"').encode("utf-8")
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        parts = []
        marker = b"--" + boundary
        for raw_part in body.split(marker):
            if not raw_part:
                continue
            if raw_part.startswith(b"--"):
                continue
            if raw_part.startswith(b"\r\n"):
                raw_part = raw_part[2:]
            if raw_part.endswith(b"--"):
                raw_part = raw_part[:-2]
            if raw_part.endswith(b"\r\n"):
                raw_part = raw_part[:-2]
            if b"\r\n\r\n" not in raw_part:
                continue
            header_blob, content = raw_part.split(b"\r\n\r\n", 1)
            headers = header_blob.decode("utf-8", errors="replace").split("\r\n")
            disposition = next(
                (line for line in headers if line.lower().startswith("content-disposition:")),
                "",
            )
            name = self._disposition_value(disposition, "name")
            filename = self._disposition_value(disposition, "filename")
            if content.endswith(b"\r\n"):
                content = content[:-2]
            parts.append({"name": name, "filename": filename, "content": content})
        return parts

    def _disposition_value(self, disposition: str, key: str) -> str:
        match = re.search(rf'{key}="([^"]*)"', disposition)
        return unquote(match.group(1)) if match else ""

    def send_json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, status: HTTPStatus, message: str) -> None:
        self.send_json({"ok": False, "error": message}, status)

    def send_download(self, path: Path) -> None:
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def send_video(self, encoded_filename: str) -> None:
        filename = safe_filename(unquote(encoded_filename))
        path = VIDEO_DIR / filename
        if not path.exists() or not path.is_file():
            self.send_error_json(HTTPStatus.NOT_FOUND, "Video not found")
            return
        data = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def run_server(host: str = "127.0.0.1", port: int = 8765) -> None:
    ensure_data_dirs()
    server = ThreadingHTTPServer((host, port), AdminHandler)
    META_SYNC_SCHEDULER.start()
    print(f"FB CreoTest admin: http://{host}:{port}")
    try:
        server.serve_forever()
    finally:
        META_SYNC_SCHEDULER.stop()


APP_HTML = r"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>FB CreoTest Admin</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #eef1f5;
      --surface: #ffffff;
      --surface-soft: #f8fafc;
      --surface-strong: #111827;
      --line: #d5dbe5;
      --line-strong: #b7c0cf;
      --text: #172033;
      --text-strong: #0b1220;
      --muted: #667085;
      --muted-strong: #475467;
      --blue: #1f5eff;
      --blue-dark: #174bd2;
      --green: #087443;
      --red: #b42318;
      --amber: #b54708;
      --shadow: 0 10px 32px rgba(15, 23, 42, .08);
      --shadow-soft: 0 1px 2px rgba(15, 23, 42, .08);
      --radius: 8px;
      --radius-sm: 6px;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font: 14px/1.45 Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      min-width: 320px;
    }
    header {
      background: rgba(255, 255, 255, .94);
      border-bottom: 1px solid rgba(213, 219, 229, .86);
      box-shadow: 0 1px 0 rgba(15, 23, 42, .02);
      backdrop-filter: blur(14px);
      padding: 14px 28px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      position: sticky;
      top: 0;
      z-index: 5;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
      min-width: 210px;
    }
    .brand-mark {
      width: 34px;
      height: 34px;
      border-radius: 8px;
      display: grid;
      place-items: center;
      background: var(--surface-strong);
      color: #fff;
      font-weight: 800;
      letter-spacing: 0;
      box-shadow: var(--shadow-soft);
    }
    .brand-title { display: grid; gap: 1px; }
    h1 {
      font-size: 16px;
      line-height: 1.1;
      margin: 0;
      color: var(--text-strong);
      letter-spacing: 0;
    }
    .brand-subtitle {
      color: var(--muted);
      font-size: 12px;
      white-space: nowrap;
    }
    .top-meta {
      color: var(--muted-strong);
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 12px;
      white-space: nowrap;
    }
    .system-dot {
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: var(--green);
      box-shadow: 0 0 0 4px rgba(8, 116, 67, .12);
    }
    h2 {
      font-size: 17px;
      line-height: 1.2;
      margin: 0;
      color: var(--text-strong);
      letter-spacing: 0;
    }
    main {
      max-width: 1320px;
      margin: 0 auto;
      padding: 28px;
    }
    nav {
      display: inline-flex;
      gap: 4px;
      padding: 4px;
      border: 1px solid var(--line);
      border-radius: 10px;
      background: #f3f5f8;
      flex-wrap: nowrap;
    }
    button, .button {
      border: 1px solid var(--line);
      background: var(--surface);
      color: var(--text-strong);
      min-height: 38px;
      padding: 8px 13px;
      border-radius: var(--radius-sm);
      cursor: pointer;
      font: inherit;
      font-weight: 650;
      text-decoration: none;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      box-shadow: var(--shadow-soft);
      transition: border-color .15s ease, background .15s ease, color .15s ease, transform .15s ease;
      white-space: nowrap;
    }
    button:hover, .button:hover { border-color: var(--line-strong); transform: translateY(-1px); }
    button:focus:not(:focus-visible), .button:focus:not(:focus-visible) { outline: none; }
    button:focus-visible, .button:focus-visible {
      outline: 3px solid rgba(31, 94, 255, .18);
      outline-offset: 2px;
    }
    nav button {
      border: 0;
      box-shadow: none;
      min-height: 32px;
      padding: 7px 12px;
      color: var(--muted-strong);
      background: transparent;
    }
    nav button:hover { transform: none; background: #fff; }
    button.primary { background: var(--blue); border-color: var(--blue); color: #fff; }
    button.primary:hover { background: var(--blue-dark); border-color: var(--blue-dark); }
    button.good { background: var(--green); border-color: var(--green); color: #fff; }
    button.warn { border-color: #f59e0b; color: var(--amber); }
    button.danger { border-color: #f1a29b; color: var(--red); }
    button.active {
      background: var(--surface);
      border-color: transparent;
      color: var(--text-strong);
      box-shadow: 0 1px 2px rgba(15, 23, 42, .10);
    }
    button:disabled { opacity: .5; cursor: not-allowed; }
    section { display: none; }
    section.active { display: block; }
    .page-head {
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      gap: 16px;
      margin: 0 0 18px;
    }
    .page-kicker {
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
      letter-spacing: .08em;
      text-transform: uppercase;
      margin: 0 0 6px;
    }
    .panel {
      background: transparent;
      border: 0;
      padding: 0;
      margin-bottom: 22px;
    }
    .surface {
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      box-shadow: var(--shadow);
      padding: 18px;
    }
    .grid { display: grid; grid-template-columns: repeat(12, 1fr); gap: 14px; }
    .col-3 { grid-column: span 3; }
    .col-4 { grid-column: span 4; }
    .col-6 { grid-column: span 6; }
    .col-8 { grid-column: span 8; }
    .col-12 { grid-column: span 12; }
    label {
      display: block;
      color: var(--muted-strong);
      font-size: 12px;
      font-weight: 700;
      margin-bottom: 6px;
    }
    input, select, textarea {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: var(--radius-sm);
      min-height: 40px;
      padding: 8px 10px;
      background: #fff;
      color: var(--text);
      font: inherit;
      outline: none;
      transition: border-color .15s ease, box-shadow .15s ease, background .15s ease;
    }
    input:focus, select:focus, textarea:focus {
      border-color: #84a5ff;
      box-shadow: 0 0 0 4px rgba(31, 94, 255, .12);
    }
    textarea { min-height: 78px; resize: vertical; }
    table {
      width: 100%;
      border-collapse: separate;
      border-spacing: 0;
      min-width: 760px;
    }
    th, td {
      border-bottom: 1px solid var(--line);
      padding: 11px 10px;
      text-align: left;
      vertical-align: top;
      background: var(--surface);
    }
    th {
      color: var(--muted-strong);
      font-size: 11px;
      font-weight: 800;
      letter-spacing: .06em;
      text-transform: uppercase;
      background: var(--surface-soft);
      position: sticky;
      top: 0;
    }
    tr:last-child td { border-bottom: 0; }
    .table-wrap {
      overflow: auto;
      border: 1px solid var(--line);
      border-radius: var(--radius);
      background: var(--surface);
    }
    .toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      margin-bottom: 14px;
    }
    .toolbar h2 { margin-right: 4px; }
    .muted { color: var(--muted); }
    .pill {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--line);
      background: var(--surface-soft);
      font-size: 12px;
      font-weight: 700;
      white-space: nowrap;
    }
    .pill.good { color: var(--green); border-color: #86efac; background: #f0fdf4; }
    .pill.warn { color: var(--amber); border-color: #fed7aa; background: #fffbeb; }
    .pill.danger { color: var(--red); border-color: #fecaca; background: #fff1f2; }
    .cards {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 12px;
    }
    .item {
      border: 1px solid var(--line);
      border-radius: var(--radius);
      padding: 14px;
      background: var(--surface);
      box-shadow: var(--shadow-soft);
    }
    .item h3 {
      margin: 0 0 8px;
      font-size: 13px;
      color: var(--text-strong);
      letter-spacing: 0;
    }
    .item strong { color: var(--text-strong); }
    .video-list {
      max-height: 430px;
      overflow: auto;
      border: 1px solid var(--line);
      border-radius: var(--radius);
      background: var(--surface);
      box-shadow: var(--shadow-soft);
    }
    .video-row {
      display: grid;
      grid-template-columns: 34px minmax(180px, 1.5fr) minmax(140px, .8fr) minmax(120px, .8fr) 110px;
      gap: 12px;
      align-items: center;
      padding: 12px 14px;
      border-bottom: 1px solid var(--line);
    }
    .video-row:hover { background: #fbfcff; }
    .video-row:last-child { border-bottom: 0; }
    .status {
      min-height: 24px;
      color: var(--muted);
      display: inline-flex;
      align-items: center;
      font-size: 12px;
      font-weight: 650;
    }
    .right { margin-left: auto; }
    .small { font-size: 12px; }
    .empty-state {
      min-height: 118px;
      display: grid;
      place-items: center;
      color: var(--muted);
      background: repeating-linear-gradient(
        -45deg,
        #ffffff,
        #ffffff 12px,
        #f8fafc 12px,
        #f8fafc 24px
      );
      border: 1px dashed var(--line-strong);
      border-radius: var(--radius);
      font-weight: 650;
      text-align: center;
      padding: 18px;
    }
    .run-card {
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      box-shadow: var(--shadow-soft);
      padding: 16px;
      margin-bottom: 12px;
    }
    .run-title {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    .run-title h3 {
      color: var(--text-strong);
      font-size: 15px;
      margin: 0;
    }
    .run-url {
      color: var(--muted);
      font-size: 12px;
      word-break: break-all;
      padding-top: 6px;
    }
    .reco-card {
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      box-shadow: var(--shadow-soft);
      padding: 14px;
      margin-bottom: 12px;
    }
    .reco-card h3 {
      margin: 0 0 12px;
      font-size: 14px;
      color: var(--text-strong);
    }
    .analytics-controls {
      display: grid;
      grid-template-columns: minmax(240px, 420px) auto;
      align-items: end;
      gap: 12px;
      margin-bottom: 16px;
    }
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 12px;
      margin-bottom: 16px;
    }
    .kpi-card {
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      box-shadow: var(--shadow-soft);
      padding: 14px;
      min-height: 94px;
    }
    .kpi-card.good { border-color: #86efac; background: #f0fdf4; }
    .kpi-card.warn { border-color: #fed7aa; background: #fffbeb; }
    .kpi-card.danger { border-color: #fecaca; background: #fff1f2; }
    .kpi-card.neutral { background: var(--surface-soft); }
    .kpi-label {
      color: var(--muted);
      font-size: 11px;
      font-weight: 800;
      letter-spacing: .06em;
      text-transform: uppercase;
      margin-bottom: 8px;
    }
    .kpi-value {
      color: var(--text-strong);
      font-size: 24px;
      font-weight: 800;
      line-height: 1.1;
      letter-spacing: 0;
    }
    .kpi-note {
      color: var(--muted);
      font-size: 12px;
      margin-top: 7px;
    }
    .analytics-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(280px, .42fr);
      gap: 14px;
      align-items: start;
    }
    .decision-hero {
      border: 1px solid var(--line);
      border-radius: var(--radius);
      background: var(--surface);
      box-shadow: var(--shadow-soft);
      padding: 18px;
      margin-bottom: 16px;
      display: grid;
      gap: 14px;
    }
    .decision-hero.good { border-color: #86efac; background: linear-gradient(180deg, #f0fdf4 0%, #fff 72%); }
    .decision-hero.warn { border-color: #fed7aa; background: linear-gradient(180deg, #fffbeb 0%, #fff 72%); }
    .decision-hero.danger { border-color: #fecaca; background: linear-gradient(180deg, #fff1f2 0%, #fff 72%); }
    .decision-hero.neutral { background: var(--surface-soft); }
    .decision-top {
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: flex-start;
      flex-wrap: wrap;
    }
    .decision-title {
      display: grid;
      gap: 6px;
      max-width: 820px;
    }
    .decision-title h3 {
      margin: 0;
      color: var(--text-strong);
      font-size: 22px;
      line-height: 1.15;
      letter-spacing: 0;
    }
    .decision-title p {
      margin: 0;
      color: var(--muted-strong);
      max-width: 760px;
    }
    .decision-meta {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }
    .progress-block {
      display: grid;
      gap: 7px;
      min-width: 220px;
    }
    .progress-row {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      color: var(--muted-strong);
      font-size: 12px;
      font-weight: 700;
    }
    .progress-track {
      height: 9px;
      border-radius: 999px;
      background: #e8edf5;
      overflow: hidden;
    }
    .progress-fill {
      height: 100%;
      border-radius: 999px;
      background: var(--blue);
    }
    .decision-list {
      display: grid;
      gap: 8px;
    }
    .decision-row {
      display: grid;
      grid-template-columns: minmax(120px, .45fr) minmax(0, 1fr);
      gap: 12px;
      align-items: start;
      border-top: 1px solid var(--line);
      padding-top: 10px;
      color: var(--muted-strong);
    }
    .decision-row strong {
      color: var(--text-strong);
      font-size: 13px;
    }
    .check-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 10px;
      margin-bottom: 16px;
    }
    .check-item {
      border: 1px solid var(--line);
      border-radius: var(--radius);
      background: var(--surface);
      padding: 12px;
      display: grid;
      gap: 4px;
      box-shadow: var(--shadow-soft);
    }
    .check-item.good { border-color: #86efac; background: #f0fdf4; }
    .check-item.warn { border-color: #fed7aa; background: #fffbeb; }
    .check-item.danger { border-color: #fecaca; background: #fff1f2; }
    .check-label {
      color: var(--muted);
      font-size: 11px;
      font-weight: 800;
      letter-spacing: .06em;
      text-transform: uppercase;
    }
    .check-value {
      color: var(--text-strong);
      font-size: 16px;
      font-weight: 800;
      line-height: 1.2;
    }
    .score-cell {
      min-width: 94px;
      display: grid;
      gap: 6px;
    }
    .score-top {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 8px;
      font-weight: 800;
      color: var(--text-strong);
    }
    .score-track {
      height: 7px;
      border-radius: 999px;
      background: #e8edf5;
      overflow: hidden;
    }
    .score-fill {
      height: 100%;
      border-radius: 999px;
      background: var(--blue);
    }
    .score-fill.good, .progress-fill.good { background: var(--green); }
    .score-fill.warn, .progress-fill.warn { background: #f59e0b; }
    .score-fill.danger, .progress-fill.danger { background: var(--red); }
    .metric-chip {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--line);
      background: var(--surface-soft);
      font-size: 12px;
      font-weight: 800;
      white-space: nowrap;
    }
    .metric-chip.good { color: var(--green); border-color: #86efac; background: #f0fdf4; }
    .metric-chip.warn { color: var(--amber); border-color: #fed7aa; background: #fffbeb; }
    .metric-chip.danger { color: var(--red); border-color: #fecaca; background: #fff1f2; }
    tr.row-good td { background: #f8fff9; }
    tr.row-danger td { background: #fff8f8; }
    tr.row-warn td { background: #fffdf5; }
    table.analytics-table { min-width: 1100px; }
    .bar-cell {
      display: grid;
      gap: 6px;
      min-width: 120px;
    }
    .bar-track {
      height: 7px;
      border-radius: 999px;
      background: #e8edf5;
      overflow: hidden;
    }
    .bar-fill {
      height: 100%;
      border-radius: 999px;
      background: var(--blue);
    }
    .status-winner { color: var(--green); }
    .status-turn_off { color: var(--red); }
    .status-no_hook { color: var(--red); }
    .status-watch { color: var(--muted-strong); }
    .notice {
      border: 1px solid var(--line);
      border-radius: var(--radius);
      background: var(--surface-soft);
      padding: 12px 14px;
      margin: 0 0 14px;
      color: var(--muted-strong);
      display: grid;
      gap: 4px;
    }
    .notice strong { color: var(--text-strong); }
    .notice.good { border-color: #86efac; background: #f0fdf4; color: var(--green); }
    .notice.warn { border-color: #fed7aa; background: #fffbeb; color: var(--amber); }
    .notice.danger { border-color: #fecaca; background: #fff1f2; color: var(--red); }
    .sync-log {
      display: grid;
      gap: 8px;
      margin: 0 0 14px;
    }
    .sync-log-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      border: 1px solid var(--line);
      border-radius: var(--radius-sm);
      background: #fff;
      padding: 9px 10px;
      color: var(--muted-strong);
      font-size: 12px;
    }
    input[type="checkbox"] {
      width: 18px;
      height: 18px;
      min-height: auto;
      accent-color: var(--blue);
      box-shadow: none;
    }
    input[type="file"] {
      max-width: 300px;
      background: var(--surface-soft);
      color: var(--muted-strong);
      padding: 7px;
    }
    @media (max-width: 780px) {
      main { padding: 16px; }
      header {
        align-items: stretch;
        flex-direction: column;
        padding: 14px 16px;
      }
      .brand { min-width: 0; }
      .top-meta { display: none; }
      nav {
        width: 100%;
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      nav button {
        width: 100%;
        padding-left: 6px;
        padding-right: 6px;
      }
      .page-head { align-items: flex-start; flex-direction: column; }
      .surface { padding: 14px; }
      .grid { grid-template-columns: 1fr; }
      .col-3, .col-4, .col-6, .col-8, .col-12 { grid-column: span 1; }
      .video-row {
        grid-template-columns: 28px minmax(0, 1fr);
        padding: 12px;
      }
      .video-row > *:nth-child(n+3) { grid-column: 2; }
      .toolbar { align-items: stretch; }
      .toolbar > button, .toolbar > .button, .toolbar > input { width: 100%; }
      .right { margin-left: 0; }
      .analytics-controls { grid-template-columns: 1fr; }
      .analytics-grid { grid-template-columns: 1fr; }
      .decision-row { grid-template-columns: 1fr; gap: 4px; }
      .decision-meta { justify-content: flex-start; }
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <div class="brand-mark">FB</div>
      <div class="brand-title">
        <h1>CreoTest Admin</h1>
        <div class="brand-subtitle">Meta Creative Ops</div>
      </div>
    </div>
    <nav>
      <button data-tab="library" class="active">Библиотека</button>
      <button data-tab="new">Новый креотест</button>
      <button data-tab="tests">Запуски</button>
      <button data-tab="analytics">Аналитика</button>
    </nav>
    <div class="top-meta"><span class="system-dot"></span><span>iOS only workspace</span></div>
  </header>
  <main>
    <section id="library" class="active">
      <div class="panel">
        <div class="page-head">
          <div>
            <div class="page-kicker">Asset Library</div>
            <h2>Видео креативы</h2>
          </div>
          <span class="status" id="libraryStatus"></span>
        </div>
        <div class="surface">
          <div class="toolbar">
            <input id="videoUpload" type="file" accept="video/*" multiple>
            <button class="primary" id="uploadVideos">Загрузить</button>
            <button id="scanVideos">Обновить папку</button>
            <button class="good" id="uploadMeta">В FB библиотеку</button>
          </div>
          <div id="libraryList" class="video-list"></div>
        </div>
      </div>
    </section>

    <section id="new">
      <div class="panel">
        <div class="page-head">
          <div>
            <div class="page-kicker">Launch Setup</div>
            <h2>Новый креотест</h2>
          </div>
        </div>
        <div class="surface">
          <div class="grid">
            <div class="col-4">
              <label>Формат</label>
              <select id="formatKey"></select>
            </div>
            <div class="col-4">
              <label>Проект</label>
              <input id="projectName" placeholder="project_name">
            </div>
            <div class="col-4">
              <label id="destinationLabel">URL</label>
              <input id="destinationUrl" placeholder="https://">
            </div>
            <div class="col-3">
              <label>Target CPA</label>
              <input id="targetCpa" type="number" min="1" step="0.01" value="15">
            </div>
            <div class="col-3">
              <label>Country</label>
              <input id="country" value="US">
            </div>
            <div class="col-3">
              <label>Gender</label>
              <select id="gender">
                <option value="all">all</option>
                <option value="male">male</option>
                <option value="female">female</option>
              </select>
            </div>
            <div class="col-3">
              <label>Age</label>
              <div class="grid" style="gap:8px">
                <input class="col-6" id="ageMin" type="number" min="18" value="18">
                <input class="col-6" id="ageMax" type="number" min="18" value="65">
              </div>
            </div>
            <div class="col-4">
              <label>Optimization Event</label>
              <input id="optimizationEvent">
            </div>
            <div class="col-4">
              <label>Videos per Ad Set</label>
              <input id="creativesPerAdset" type="number" min="5" max="7" value="5">
            </div>
            <div class="col-4">
              <label>Test Days</label>
              <input id="testDays" type="number" min="3" max="7" value="4">
            </div>
            <div class="col-12">
              <label>Notes</label>
              <textarea id="notes"></textarea>
            </div>
          </div>
        </div>
      </div>
      <div class="panel">
        <div class="page-head">
          <div>
            <div class="page-kicker">Defaults</div>
            <h2>Поля алгоритма</h2>
          </div>
          <span class="status" id="defaultsStatus"></span>
        </div>
        <div id="formatDefaults" class="cards"></div>
      </div>
      <div class="panel">
        <div class="page-head">
          <div>
            <div class="page-kicker">Selection</div>
            <h2>Креативы</h2>
          </div>
        </div>
        <div class="surface">
          <div class="toolbar">
            <button id="selectAllVideos">Выбрать все</button>
            <button id="clearVideos">Снять выбор</button>
            <button class="primary right" id="createTest">Создать креотест</button>
          </div>
          <div id="creativePicker" class="video-list"></div>
        </div>
      </div>
    </section>

    <section id="tests">
      <div class="panel">
        <div class="page-head">
          <div>
            <div class="page-kicker">Operations</div>
            <h2>Запуски</h2>
          </div>
          <button id="refreshTests">Обновить</button>
          <span class="status" id="testsStatus"></span>
        </div>
        <div id="testsList"></div>
      </div>
      <div class="panel">
        <div class="page-head">
          <div>
            <div class="page-kicker">Decisioning</div>
            <h2>Рекомендации</h2>
          </div>
        </div>
        <div id="recommendations"></div>
      </div>
    </section>

    <section id="analytics">
      <div class="panel">
        <div class="page-head">
          <div>
            <div class="page-kicker">Results Analytics</div>
            <h2>Аналитика результатов</h2>
          </div>
          <span class="status" id="analyticsStatus"></span>
        </div>
        <div class="surface">
          <div class="analytics-controls">
            <div>
              <label>Запуск</label>
              <select id="analyticsTestSelect"></select>
            </div>
            <button id="refreshAnalytics" class="primary">Обновить аналитику</button>
          </div>
          <div id="metaSyncNotice" class="notice"></div>
          <div id="metaSyncLog" class="sync-log"></div>
          <div class="grid">
            <div class="col-4">
              <label>Meta Access Token</label>
              <input id="metaAccessToken" type="password" placeholder="EAAB...">
            </div>
            <div class="col-4">
              <label>Meta API Version</label>
              <input id="metaApiVersion" value="v23.0">
            </div>
            <div class="col-4">
              <label>Ad Account IDs</label>
              <textarea id="metaAdAccountIds" placeholder="act_123456789"></textarea>
            </div>
            <div class="col-12 toolbar">
              <button id="saveMetaSettings">Сохранить Meta настройки</button>
              <button id="saveMetaBinding">Сохранить ID запуска</button>
              <button id="syncMetaInsights" class="good">Выгрузить из FB</button>
            </div>
            <div class="col-4">
              <label>Campaign IDs</label>
              <textarea id="metaCampaignIds"></textarea>
            </div>
            <div class="col-4">
              <label>Ad Set IDs</label>
              <textarea id="metaAdsetIds"></textarea>
            </div>
            <div class="col-4">
              <label>Ad IDs</label>
              <textarea id="metaAdIds"></textarea>
            </div>
            <div class="col-3">
              <label>Since</label>
              <input id="metaSince" type="date">
            </div>
            <div class="col-3">
              <label>Until</label>
              <input id="metaUntil" type="date">
            </div>
            <div class="col-6">
              <label>Conversion Action Types</label>
              <textarea id="metaConversionTypes"></textarea>
            </div>
          </div>
          <div id="analyticsBody">
            <div class="empty-state">Выберите запуск с импортированными метриками</div>
          </div>
        </div>
      </div>
    </section>
  </main>

  <script>
    const state = {
      formats: [],
      videos: [],
      tests: [],
      selectedTestId: null,
      analyticsTestId: null,
      metaSettings: null,
      metaBinding: null
    };
    const $ = (id) => document.getElementById(id);

    async function api(path, options = {}) {
      const response = await fetch(path, options);
      const contentType = response.headers.get('content-type') || '';
      if (!response.ok) {
        if (contentType.includes('application/json')) {
          const data = await response.json();
          throw new Error(data.error || response.statusText);
        }
        throw new Error(response.statusText);
      }
      return response.json();
    }

    function fmtMoney(value) {
      const num = Number(value || 0);
      return '$' + num.toFixed(2);
    }

    function fmtNumber(value) {
      return Number(value || 0).toLocaleString('en-US', { maximumFractionDigits: 0 });
    }

    function fmtPercent(value) {
      return Number(value || 0).toFixed(2) + '%';
    }

    function statusLabel(status) {
      return {
        winner: 'Победитель',
        turn_off: 'Выключить',
        no_hook: 'Нет зацепа',
        watch: 'Наблюдать'
      }[status] || status;
    }

    function statusKind(status) {
      return {
        winner: 'good',
        turn_off: 'danger',
        no_hook: 'danger',
        watch: 'warn'
      }[status] || '';
    }

    function kindClass(kind) {
      return ['good', 'warn', 'danger', 'neutral'].includes(kind) ? kind : '';
    }

    function scoreCell(score, kind = '') {
      const safeScore = Math.max(0, Math.min(100, Number(score || 0)));
      const klass = kindClass(kind);
      return `
        <div class="score-cell">
          <div class="score-top"><span>${safeScore}</span><span class="muted small">/100</span></div>
          <div class="score-track"><div class="score-fill ${klass}" style="width:${safeScore}%"></div></div>
        </div>
      `;
    }

    function metricChip(value, kind, formatter) {
      return `<span class="metric-chip ${kindClass(kind)}">${formatter(value)}</span>`;
    }

    function sizeLabel(bytes) {
      const value = Number(bytes || 0);
      if (value > 1024 * 1024) return (value / 1024 / 1024).toFixed(1) + ' MB';
      if (value > 1024) return (value / 1024).toFixed(1) + ' KB';
      return value + ' B';
    }

    function escapeHtml(value) {
      return String(value ?? '').replace(/[&<>"']/g, (char) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;'
      }[char]));
    }

    function currentFormat() {
      return state.formats.find((item) => item.key === $('formatKey').value) || state.formats[0];
    }

    function renderFormats() {
      $('formatKey').innerHTML = state.formats.map((format) =>
        `<option value="${format.key}">${escapeHtml(format.label)}</option>`
      ).join('');
      updateFormatDefaults();
    }

    function updateFormatDefaults() {
      const format = currentFormat();
      if (!format) return;
      const cpa = Number($('targetCpa').value || 0);
      const adsetBudget = cpa * 3;
      const weeklyBattle = cpa * 50;
      $('destinationLabel').textContent = format.destination_label;
      $('optimizationEvent').value = $('optimizationEvent').value || format.default_optimization_event;
      $('testDays').value = format.default_test_days;
      $('formatDefaults').innerHTML = `
        <div class="item">
          <h3>Кампания</h3>
          <strong>${escapeHtml(format.test_campaign_type)}</strong>
          <div class="muted small">${escapeHtml(format.campaign_objective)} / ${escapeHtml(format.conversion_location)}</div>
        </div>
        <div class="item">
          <h3>Бюджет теста</h3>
          <strong>${fmtMoney(adsetBudget)} в день на группу</strong>
          <div class="muted small">3 x Target CPA</div>
        </div>
        <div class="item">
          <h3>Окно</h3>
          <strong>${escapeHtml(format.final_window_label)}</strong>
          <div class="muted small">early hook: ${format.early_hook_hours}h</div>
        </div>
        <div class="item">
          <h3>Перенос</h3>
          <strong>${escapeHtml(format.battle_campaign_type)}</strong>
          <div class="muted small">минимум ${fmtMoney(weeklyBattle)} в неделю</div>
        </div>
        <div class="item">
          <h3>Трекинг</h3>
          <div class="small">${escapeHtml(format.tracking_parameters || 'n/a')}</div>
        </div>
        <div class="item">
          <h3>Девайсы</h3>
          <div>iPhone only</div>
          <div class="muted small">без Android, desktop, tablet, TV</div>
        </div>
      `;
    }

    function renderVideoRows(targetId, picker = false) {
      const selected = new Set(Array.from(document.querySelectorAll('.creative-check:checked')).map((item) => item.value));
      const rows = state.videos.map((video) => {
        const checkClass = picker ? 'creative-check' : 'library-check';
        const checked = picker && selected.has(String(video.id)) ? 'checked' : '';
        const meta = video.meta_video_id
          ? `<span class="pill good">${escapeHtml(video.meta_video_id)}</span>`
          : `<span class="pill">${escapeHtml(video.meta_status || 'local')}</span>`;
        const conceptControl = picker
          ? `<span class="pill">${escapeHtml(video.concept)}</span>`
          : `<input data-concept-id="${video.id}" value="${escapeHtml(video.concept)}">`;
        return `
          <div class="video-row">
            <input type="checkbox" class="${checkClass}" value="${video.id}" ${checked}>
            <div>
              <strong>${escapeHtml(video.filename)}</strong>
              <div class="muted small">${sizeLabel(video.size_bytes)}</div>
            </div>
            <div>${conceptControl}</div>
            <div>${meta}</div>
            <div><a class="button" href="/videos/${encodeURIComponent(video.filename)}" target="_blank">Открыть</a></div>
          </div>
        `;
      }).join('');
      $(targetId).innerHTML = rows || '<div class="empty-state">Видео не найдены</div>';
    }

    function renderVideos() {
      renderVideoRows('libraryList', false);
      renderVideoRows('creativePicker', true);
      document.querySelectorAll('[data-concept-id]').forEach((input) => {
        input.addEventListener('change', async () => {
          await api(`/api/videos/${input.dataset.conceptId}/concept`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ concept: input.value })
          });
          await loadVideos();
        });
      });
    }

    function renderTests() {
      const html = state.tests.map((test) => `
        <div class="run-card">
          <div class="toolbar">
            <div class="run-title">
              <h3>${escapeHtml(test.project_name)} <span class="muted">#${test.id}</span></h3>
            </div>
            <span class="pill">${escapeHtml(test.format_key)}</span>
            <span class="pill">${test.creative_count || 0} creatives</span>
            <span class="pill">${test.group_count || 0} groups</span>
            <span class="right muted small">${escapeHtml(test.created_at)}</span>
          </div>
          <div class="toolbar">
            <a class="button primary" href="/api/tests/${test.id}/export-test.csv">CSV теста</a>
            <label class="button">
              Импорт метрик
              <input type="file" accept=".csv,.tsv,text/csv" style="display:none" data-metrics="${test.id}">
            </label>
            <button data-reco="${test.id}">Победители / выключить</button>
            <a class="button good" href="/api/tests/${test.id}/export-winners.csv">CSV победителей</a>
          </div>
          <div class="run-url">${escapeHtml(test.destination_url)}</div>
        </div>
      `).join('');
      $('testsList').innerHTML = html || '<div class="empty-state">Запуски не созданы</div>';
      document.querySelectorAll('[data-metrics]').forEach((input) => {
        input.addEventListener('change', async () => {
          const testId = input.dataset.metrics;
          const file = input.files[0];
          if (!file) return;
          const form = new FormData();
          form.append('metrics', file);
          $('testsStatus').textContent = 'Импорт метрик...';
          const result = await api(`/api/tests/${testId}/metrics-upload`, { method: 'POST', body: form });
          $('testsStatus').textContent = `Импортировано строк: ${result.rows}`;
          state.analyticsTestId = String(testId);
          renderAnalyticsTestPicker();
          await showRecommendations(testId);
        });
      });
      document.querySelectorAll('[data-reco]').forEach((button) => {
        button.addEventListener('click', () => showRecommendations(button.dataset.reco));
      });
      renderAnalyticsTestPicker();
    }

    function renderAnalyticsTestPicker() {
      const select = $('analyticsTestSelect');
      if (!select) return;
      select.innerHTML = state.tests.map((test) =>
        `<option value="${test.id}">#${test.id} ${escapeHtml(test.project_name)} · ${escapeHtml(test.format_key)}</option>`
      ).join('');
      if (!state.analyticsTestId && state.tests.length) {
        state.analyticsTestId = String(state.tests[0].id);
      }
      if (state.analyticsTestId) {
        select.value = state.analyticsTestId;
      }
      $('analyticsBody').innerHTML = state.tests.length
        ? $('analyticsBody').innerHTML
        : '<div class="empty-state">Сначала создайте запуск и импортируйте метрики</div>';
    }

    function currentAnalyticsTestId() {
      return $('analyticsTestSelect').value || state.analyticsTestId;
    }

    function renderMetaSettings(settings) {
      state.metaSettings = settings;
      $('metaApiVersion').value = settings.api_version || 'v23.0';
      $('metaAdAccountIds').value = settings.ad_account_ids || '';
      $('metaAccessToken').value = '';
      $('metaAccessToken').placeholder = settings.access_token_set ? 'token saved' : 'EAAB...';
    }

    function renderMetaBinding(binding) {
      state.metaBinding = binding;
      $('metaAdAccountIds').value = binding.ad_account_ids || state.metaSettings?.ad_account_ids || '';
      $('metaCampaignIds').value = binding.campaign_ids || '';
      $('metaAdsetIds').value = binding.adset_ids || '';
      $('metaAdIds').value = binding.ad_ids || '';
      $('metaSince').value = binding.since || '';
      $('metaUntil').value = binding.until || '';
      $('metaConversionTypes').value = binding.conversion_action_types || '';
    }

    function noticeClass(status) {
      if (status === 'success') return 'notice good';
      if (status === 'error') return 'notice danger';
      if (status === 'skipped') return 'notice warn';
      return 'notice';
    }

    function renderMetaSyncStatus(payload) {
      const scheduler = payload.scheduler || {};
      const logs = payload.logs || [];
      const latest = logs[0];
      const baseText = `Автообновление: каждые ${scheduler.interval_minutes || 30} минут, ${scheduler.window || '08:00-21:00'} ${scheduler.timezone || 'Europe/Nicosia'}.`;
      const nextText = scheduler.next_sync ? `Следующая попытка: ${scheduler.next_sync}.` : '';
      const message = latest ? latest.message : 'Последних попыток выгрузки пока нет.';
      $('metaSyncNotice').className = noticeClass(latest?.status);
      $('metaSyncNotice').innerHTML = `
        <strong>${escapeHtml(baseText)}</strong>
        <span>${escapeHtml(nextText)}</span>
        <span>${escapeHtml(message)}</span>
      `;
      $('metaSyncLog').innerHTML = logs.map((log) => `
        <div class="sync-log-row">
          <span><strong>${escapeHtml(log.status)}</strong> · ${escapeHtml(log.trigger_type)} · ${escapeHtml(log.message)}</span>
          <span>${escapeHtml(log.finished_at || log.started_at || '')}</span>
        </div>
      `).join('');
    }

    function showMetaNotice(status, message) {
      $('metaSyncNotice').className = noticeClass(status);
      $('metaSyncNotice').innerHTML = `<strong>${escapeHtml(message)}</strong>`;
    }

    async function loadMetaSyncStatus(testId = null) {
      const selected = testId || currentAnalyticsTestId();
      const suffix = selected ? `?test_id=${encodeURIComponent(selected)}` : '';
      const data = await api(`/api/meta-sync-status${suffix}`);
      renderMetaSyncStatus(data);
    }

    async function loadMetaSettings() {
      const data = await api('/api/meta-settings');
      renderMetaSettings(data.settings);
    }

    async function loadMetaBinding(testId = null) {
      const selected = testId || currentAnalyticsTestId();
      if (!selected) return;
      const data = await api(`/api/tests/${selected}/meta-binding`);
      renderMetaBinding(data.binding);
    }

    async function saveMetaSettings() {
      const payload = {
        api_version: $('metaApiVersion').value,
        ad_account_ids: $('metaAdAccountIds').value
      };
      if ($('metaAccessToken').value.trim()) {
        payload.access_token = $('metaAccessToken').value.trim();
      }
      const data = await api('/api/meta-settings', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      renderMetaSettings(data.settings);
      $('analyticsStatus').textContent = 'Meta настройки сохранены';
    }

    async function saveMetaBinding() {
      const selected = currentAnalyticsTestId();
      if (!selected) return;
      const payload = {
        ad_account_ids: $('metaAdAccountIds').value,
        campaign_ids: $('metaCampaignIds').value,
        adset_ids: $('metaAdsetIds').value,
        ad_ids: $('metaAdIds').value,
        since: $('metaSince').value,
        until: $('metaUntil').value,
        conversion_action_types: $('metaConversionTypes').value
      };
      const data = await api(`/api/tests/${selected}/meta-binding`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      renderMetaBinding(data.binding);
      $('analyticsStatus').textContent = 'ID запуска сохранены';
    }

    async function syncMetaInsights() {
      const selected = currentAnalyticsTestId();
      if (!selected) {
        showMetaNotice('skipped', 'Сначала выберите запуск для аналитики.');
        return;
      }
      await saveMetaSettings();
      await saveMetaBinding();
      $('analyticsStatus').textContent = 'Выгрузка из FB...';
      const result = await api(`/api/tests/${selected}/sync-meta`, { method: 'POST' });
      if (!result.ok) {
        $('analyticsStatus').textContent = result.message || 'FB выгрузка не выполнена';
        showMetaNotice(result.status || 'error', result.message || 'FB выгрузка не выполнена');
        await loadMetaSyncStatus(selected);
        return;
      }
      $('analyticsStatus').textContent = result.message || `FB выгрузка: ${result.rows} строк`;
      showMetaNotice('success', result.message || `FB выгрузка: ${result.rows} строк`);
      await loadAnalytics(selected);
    }

    function recoTable(title, items, kind) {
      const klass = kind === 'good' ? 'good' : kind === 'danger' ? 'danger' : kind === 'warn' ? 'warn' : '';
      const rows = items.map((item) => `
        <tr>
          <td><span class="pill ${klass}">${escapeHtml(item.name || item.ad_name || item.adset_name || item.campaign_name)}</span></td>
          <td>${Number(item.spend || 0).toFixed(2)}</td>
          <td>${Number(item.conversions || 0).toFixed(0)}</td>
          <td>${Number(item.cpa || 0).toFixed(2)}</td>
          <td>${Number(item.ctr || 0).toFixed(2)}%</td>
          <td>${Number(item.hook_rate || 0).toFixed(2)}%</td>
          <td>${escapeHtml(item.reason || '')}</td>
        </tr>
      `).join('');
      return `
        <div class="reco-card">
          <h3>${title} (${items.length})</h3>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Entity</th><th>Spend</th><th>Conv</th><th>CPA</th><th>CTR</th><th>Hook</th><th>Reason</th></tr></thead>
              <tbody>${rows || '<tr><td colspan="7" class="muted">Нет данных</td></tr>'}</tbody>
            </table>
          </div>
        </div>
      `;
    }

    async function showRecommendations(testId) {
      state.selectedTestId = testId;
      const data = await api(`/api/tests/${testId}/recommendations`);
      const reco = data.recommendations;
      $('recommendations').innerHTML = `
        ${recoTable('Победители', reco.winners, 'good')}
        ${recoTable('Отсутствие зацепа', reco.no_hook, 'warn')}
        ${recoTable('Точно выключить', reco.turn_off, 'danger')}
        ${recoTable('Наблюдать', reco.watch, '')}
      `;
      document.querySelector('[data-tab="tests"]').click();
    }

    function kpiCard(label, value, note = '', kind = '') {
      return `
        <div class="kpi-card ${kindClass(kind)}">
          <div class="kpi-label">${escapeHtml(label)}</div>
          <div class="kpi-value">${escapeHtml(value)}</div>
          <div class="kpi-note">${escapeHtml(note)}</div>
        </div>
      `;
    }

    function decisionHero(analytics) {
      const verdict = analytics.verdict || {};
      const summary = analytics.summary || {};
      const rules = analytics.rule_context || {};
      const progress = Math.max(0, Math.min(100, Number(summary.test_progress_pct || 0)));
      const progressKind = verdict.kind === 'danger' ? 'danger' : progress >= 100 ? 'good' : progress >= 25 ? 'warn' : '';
      return `
        <div class="decision-hero ${kindClass(verdict.kind)}">
          <div class="decision-top">
            <div class="decision-title">
              <span class="pill ${kindClass(verdict.kind)}">${escapeHtml(verdict.title || 'Вердикт')}</span>
              <h3>${escapeHtml(verdict.summary || '')}</h3>
              <p>${escapeHtml(verdict.next_step || '')}</p>
            </div>
            <div class="decision-meta">
              <span class="pill">Target CPA ${fmtMoney(summary.target_cpa)}</span>
              <span class="pill">8h hook-check</span>
              <span class="pill">${escapeHtml(rules.final_window_label || '')}</span>
            </div>
          </div>
          <div class="progress-block">
            <div class="progress-row">
              <span>Зрелость теста</span>
              <span>${Number(summary.max_hours || 0).toFixed(1)}h / ${Number(summary.final_hours || 0).toFixed(0)}h</span>
            </div>
            <div class="progress-track"><div class="progress-fill ${progressKind}" style="width:${progress}%"></div></div>
          </div>
          <div class="decision-list">
            <div class="decision-row">
              <strong>Лучший креатив</strong>
              <span>${summary.best_creative ? `${escapeHtml(summary.best_creative)} · score ${Number(summary.best_creative_score || 0)}/100` : 'Пока нет данных'}</span>
            </div>
            <div class="decision-row">
              <strong>Правило бюджета</strong>
              <span>Тестовая группа: ${fmtMoney(rules.adset_daily_budget || 0)} в день, то есть 3x target CPA. Боевая кампания: минимум ${fmtMoney(rules.battle_weekly_minimum || 0)} в неделю.</span>
            </div>
          </div>
        </div>
      `;
    }

    function qualityChecks(checks) {
      return `
        <div class="check-grid">
          ${(checks || []).map((check) => `
            <div class="check-item ${kindClass(check.kind)}">
              <div class="check-label">${escapeHtml(check.label)}</div>
              <div class="check-value">${escapeHtml(check.value)}</div>
              <div class="muted small">${escapeHtml(check.note || '')}</div>
            </div>
          `).join('')}
        </div>
      `;
    }

    function analyticsGroupRows(groups) {
      return groups.map((group) => `
        <tr class="row-${statusKind(group.status)}">
          <td><span class="pill ${statusKind(group.status)}">${escapeHtml(group.name)}</span></td>
          <td>${escapeHtml(statusLabel(group.status))}</td>
          <td>${group.entities}</td>
          <td>
            <div class="bar-cell">
              <strong>${fmtMoney(group.spend)}</strong>
              <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, Number(group.spend_share || 0))}%"></div></div>
            </div>
          </td>
          <td>${fmtNumber(group.conversions)}</td>
          <td>${fmtMoney(group.cpa)}</td>
          <td>${fmtPercent(group.ctr)}</td>
          <td>${fmtPercent(group.hook_rate)}</td>
        </tr>
      `).join('');
    }

    function analyticsEntityRows(entities) {
      return entities.map((entity) => `
        <tr class="row-${kindClass(entity.signal_kind || statusKind(entity.status))}">
          <td>
            <strong>#${entity.rank} ${escapeHtml(entity.name)}</strong>
            <div class="muted small">${escapeHtml(entity.group_name)}</div>
          </td>
          <td><span class="pill ${statusKind(entity.status)}">${escapeHtml(statusLabel(entity.status))}</span></td>
          <td>${scoreCell(entity.score, entity.signal_kind)}</td>
          <td>${fmtMoney(entity.spend)}</td>
          <td>${fmtNumber(entity.conversions)}</td>
          <td>${metricChip(entity.cpa, entity.cpa_kind, fmtMoney)}</td>
          <td>${metricChip(entity.ctr, entity.ctr_kind, fmtPercent)}</td>
          <td>${metricChip(entity.hook_rate, entity.hook_kind, fmtPercent)}</td>
          <td>
            <span class="pill ${kindClass(entity.signal_kind)}">${escapeHtml(entity.signal_label || '')}</span>
            <div class="muted small">${Number(entity.confidence || 0)}% уверенность · ${escapeHtml(entity.maturity_label || '')}</div>
          </td>
          <td>
            <strong>${escapeHtml(entity.buyer_action || '')}</strong>
            <div class="muted small">${escapeHtml(entity.reason || '')}</div>
          </td>
        </tr>
      `).join('');
    }

    function analyticsDecisionCards(decisionMix) {
      return `
        <div class="decision-list">
          ${decisionMix.map((item) => `
            <div class="decision-row">
              <strong><span class="pill ${statusKind(item.key)}">${escapeHtml(item.label)}</span></strong>
              <span>${item.count} шт. · ${fmtMoney(item.spend)} spend · ${fmtNumber(item.conversions)} conv · CPA ${fmtMoney(item.cpa)}</span>
            </div>
          `).join('')}
        </div>
      `;
    }

    function compactEntityList(items) {
      return `
        <div class="decision-list">
          ${(items || []).map((item) => `
            <div class="decision-row">
              <strong>#${item.rank} ${escapeHtml(item.name)}</strong>
              <span>
                <span class="pill ${kindClass(item.signal_kind)}">${escapeHtml(item.signal_label || statusLabel(item.status))}</span>
                ${fmtMoney(item.spend)} spend · ${fmtNumber(item.conversions)} conv · CPA ${fmtMoney(item.cpa)}
              </span>
            </div>
          `).join('') || '<div class="empty-state">Нет данных</div>'}
        </div>
      `;
    }

    function renderAnalytics(data) {
      const analytics = data.analytics;
      const summary = analytics.summary;
      if (!summary.raw_rows) {
        $('analyticsBody').innerHTML = '<div class="empty-state">По этому запуску еще нет импортированных метрик</div>';
        return;
      }
      const cpaNote = summary.cpa
        ? `${summary.cpa_vs_target_pct > 0 ? '+' : ''}${summary.cpa_vs_target_pct.toFixed(2)}% к target CPA`
        : `target ${fmtMoney(summary.target_cpa)}`;
      const cpaKind = !summary.cpa ? 'neutral' : summary.cpa <= summary.target_cpa ? 'good' : summary.cpa <= summary.target_cpa * 1.2 ? 'warn' : 'danger';
      const hookKind = summary.hook_rate >= 25 ? 'good' : summary.hook_rate >= 15 ? 'warn' : summary.hook_rate > 0 ? 'danger' : 'neutral';
      const ctrKind = summary.ctr >= 1 ? 'good' : summary.ctr >= 0.65 ? 'warn' : 'danger';
      const conversionKind = summary.conversions >= 3 ? 'good' : summary.conversions >= 1 ? 'warn' : 'danger';
      $('analyticsBody').innerHTML = `
        ${decisionHero(analytics)}
        ${qualityChecks(analytics.quality_checks)}
        <div class="kpi-grid">
          ${kpiCard('Spend', fmtMoney(summary.spend), `${summary.entities} сущностей · ${summary.raw_rows} строк`, 'neutral')}
          ${kpiCard('Conversions', fmtNumber(summary.conversions), `CVR click->conv ${fmtPercent(summary.click_to_conversion)}`, conversionKind)}
          ${kpiCard('CPA', fmtMoney(summary.cpa), cpaNote, cpaKind)}
          ${kpiCard('CTR', fmtPercent(summary.ctr), `${fmtNumber(summary.impressions)} impressions`, ctrKind)}
          ${kpiCard('Hook Rate', fmtPercent(summary.hook_rate), `${fmtNumber(summary.clicks)} clicks`, hookKind)}
          ${kpiCard('ROAS', String(summary.roas.toFixed(2)), `${fmtMoney(summary.revenue)} revenue`)}
        </div>
        <div class="analytics-grid">
          <div>
            <div class="reco-card">
              <h3>Группы</h3>
              <div class="table-wrap">
                <table>
                  <thead><tr><th>Группа</th><th>Статус</th><th>Ads</th><th>Spend</th><th>Conv</th><th>CPA</th><th>CTR</th><th>Hook</th></tr></thead>
                  <tbody>${analyticsGroupRows(analytics.groups) || '<tr><td colspan="8" class="muted">Нет данных</td></tr>'}</tbody>
                </table>
              </div>
            </div>
            <div class="reco-card">
              <h3>Креативы и решение</h3>
              <div class="table-wrap">
                <table class="analytics-table">
                  <thead><tr><th>Креатив</th><th>Решение</th><th>Score</th><th>Spend</th><th>Conv</th><th>CPA</th><th>CTR</th><th>Hook</th><th>Сигнал</th><th>Что делать</th></tr></thead>
                  <tbody>${analyticsEntityRows(analytics.entities) || '<tr><td colspan="10" class="muted">Нет данных</td></tr>'}</tbody>
                </table>
              </div>
            </div>
          </div>
          <div>
            <div class="reco-card">
              <h3>Decision Mix</h3>
              ${analyticsDecisionCards(analytics.decision_mix)}
            </div>
            <div class="reco-card">
              <h3>Топ по силе сигнала</h3>
              ${compactEntityList(analytics.leaderboard.slice(0, 5))}
            </div>
            <div class="reco-card">
              <h3>Топ по расходу</h3>
              ${compactEntityList(analytics.top_spend)}
            </div>
          </div>
        </div>
      `;
    }

    async function loadAnalytics(testId = null) {
      const selected = testId || $('analyticsTestSelect').value || state.analyticsTestId;
      if (!selected) {
        $('analyticsBody').innerHTML = '<div class="empty-state">Сначала создайте запуск и импортируйте метрики</div>';
        return;
      }
      state.analyticsTestId = String(selected);
      $('analyticsStatus').textContent = 'Обновление...';
      if (!state.metaSettings) {
        await loadMetaSettings();
      }
      await loadMetaBinding(selected);
      await loadMetaSyncStatus(selected);
      const data = await api(`/api/tests/${selected}/analytics`);
      renderAnalytics(data);
      $('analyticsStatus').textContent = `Обновлено: #${selected}`;
    }

    async function loadFormats() {
      const data = await api('/api/formats');
      state.formats = data.formats;
      renderFormats();
    }

    async function loadVideos() {
      const data = await api('/api/videos');
      state.videos = data.videos;
      renderVideos();
    }

    async function loadTests() {
      const data = await api('/api/tests');
      state.tests = data.tests;
      renderTests();
      renderAnalyticsTestPicker();
    }

    document.querySelectorAll('nav button').forEach((button) => {
      button.addEventListener('click', () => {
        document.querySelectorAll('nav button').forEach((item) => item.classList.remove('active'));
        document.querySelectorAll('main section').forEach((item) => item.classList.remove('active'));
        button.classList.add('active');
        $(button.dataset.tab).classList.add('active');
        if (button.dataset.tab === 'analytics') {
          loadAnalytics().catch((error) => {
            $('analyticsStatus').textContent = error.message;
          });
        }
      });
    });

    $('formatKey').addEventListener('change', () => {
      $('optimizationEvent').value = currentFormat().default_optimization_event;
      updateFormatDefaults();
    });
    $('targetCpa').addEventListener('input', updateFormatDefaults);
    $('scanVideos').addEventListener('click', loadVideos);
    $('refreshTests').addEventListener('click', loadTests);
    $('refreshAnalytics').addEventListener('click', () => {
      syncMetaInsights().catch((error) => {
        $('analyticsStatus').textContent = error.message;
        showMetaNotice('error', error.message);
      });
    });
    $('analyticsTestSelect').addEventListener('change', () => loadAnalytics($('analyticsTestSelect').value));
    $('saveMetaSettings').addEventListener('click', saveMetaSettings);
    $('saveMetaBinding').addEventListener('click', saveMetaBinding);
    $('syncMetaInsights').addEventListener('click', () => {
      syncMetaInsights().catch((error) => {
        $('analyticsStatus').textContent = error.message;
        showMetaNotice('error', error.message);
      });
    });
    $('selectAllVideos').addEventListener('click', () => {
      document.querySelectorAll('.creative-check').forEach((item) => item.checked = true);
    });
    $('clearVideos').addEventListener('click', () => {
      document.querySelectorAll('.creative-check').forEach((item) => item.checked = false);
    });
    $('uploadVideos').addEventListener('click', async () => {
      const files = $('videoUpload').files;
      if (!files.length) return;
      const form = new FormData();
      Array.from(files).forEach((file) => form.append('videos', file));
      $('libraryStatus').textContent = 'Загрузка...';
      const data = await api('/api/videos/upload', { method: 'POST', body: form });
      state.videos = data.videos;
      renderVideos();
      $('libraryStatus').textContent = `Загружено: ${data.saved.length}`;
    });
    $('uploadMeta').addEventListener('click', async () => {
      const ids = Array.from(document.querySelectorAll('.library-check:checked')).map((item) => Number(item.value));
      if (!ids.length) return;
      $('libraryStatus').textContent = 'Отправка в Meta...';
      const result = await api('/api/videos/meta-upload', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ ids })
      });
      await loadVideos();
      const dry = result.configured ? '' : ' токены не заданы';
      $('libraryStatus').textContent = `Готово:${dry}`;
    });
    $('createTest').addEventListener('click', async () => {
      const ids = Array.from(document.querySelectorAll('.creative-check:checked')).map((item) => Number(item.value));
      const payload = {
        format_key: $('formatKey').value,
        project_name: $('projectName').value,
        destination_url: $('destinationUrl').value,
        target_cpa: Number($('targetCpa').value),
        country: $('country').value,
        gender: $('gender').value,
        age_min: Number($('ageMin').value),
        age_max: Number($('ageMax').value),
        optimization_event: $('optimizationEvent').value,
        creatives_per_adset: Number($('creativesPerAdset').value),
        test_days: Number($('testDays').value),
        notes: $('notes').value,
        video_ids: ids
      };
      const data = await api('/api/tests', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      await loadTests();
      document.querySelector('[data-tab="tests"]').click();
      $('testsStatus').textContent = `Креотест #${data.test_id} создан`;
    });

    Promise.all([loadFormats(), loadVideos(), loadTests(), loadMetaSettings()]).catch((error) => {
      alert(error.message);
    });
  </script>
</body>
</html>
"""

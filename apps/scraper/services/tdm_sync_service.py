"""Background TDM sync service for single-prospect on-demand scraping.

Reuses sync_prospect() and BROWSER_ARGS from the sync_tdm_docs management command.
Status is tracked in-process via a thread-safe dict keyed by prospect PK.
"""
import os
import threading
from datetime import datetime


_lock = threading.Lock()
_status: dict[int, dict] = {}  # prospect_pk -> status dict

# Per-document view (no DB write) and download (saves to DB) state
_view_status: dict[tuple, dict] = {}   # (prospect_pk, tdm_doc_pk) -> status
_view_cache:  dict[tuple, bytes] = {}  # (prospect_pk, tdm_doc_pk) -> pdf bytes (one-time)
_dl_status:   dict[tuple, dict] = {}   # (prospect_pk, tdm_doc_pk) -> status

DEFAULT_CFG = {
    "dry_run": False,
    "headless": True,
    "retry_failed": True,
    "force_validate_downloaded": True,
}


def get_sync_status(prospect_pk: int) -> dict:
    """Return a copy of the current sync status for this prospect."""
    with _lock:
        return dict(_status.get(prospect_pk, {"state": "idle"}))


def start_tdm_sync(prospect_pk: int, cfg: dict | None = None) -> bool:
    """Start a background TDM sync for one prospect.

    Returns False if a sync is already running for this prospect, True otherwise.
    """
    with _lock:
        if _status.get(prospect_pk, {}).get("state") == "running":
            return False
        _status[prospect_pk] = {
            "state": "running",
            "started_at": datetime.now().isoformat(),
        }
    thread = threading.Thread(
        target=_run_sync,
        args=(prospect_pk, cfg or DEFAULT_CFG),
        daemon=True,
    )
    thread.start()
    return True


def _run_sync(prospect_pk: int, cfg: dict) -> None:
    """Thread target: run Playwright, call sync_prospect(), store result."""
    # sync_playwright() creates an asyncio event loop internally; this env var
    # prevents Django's async_unsafe guard from raising inside the thread.
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    try:
        from playwright.sync_api import sync_playwright
        from apps.prospects.models import Prospect
        from apps.scraper.management.commands.sync_tdm_docs import (
            sync_prospect,
            BROWSER_ARGS,
        )

        prospect = Prospect.objects.select_related(
            "county", "county__state"
        ).get(pk=prospect_pk)

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=cfg.get("headless", True))
            context = browser.new_context(**BROWSER_ARGS)
            page = context.new_page()
            try:
                result = sync_prospect(page, context, prospect, cfg)
            finally:
                context.close()
                browser.close()

        with _lock:
            _status[prospect_pk] = {
                "state": "completed",
                "result": result,
                "finished_at": datetime.now().isoformat(),
            }
    except Exception as exc:
        with _lock:
            _status[prospect_pk] = {
                "state": "failed",
                "error": str(exc),
                "finished_at": datetime.now().isoformat(),
            }


# ---------------------------------------------------------------------------
# Per-document helpers
# ---------------------------------------------------------------------------

def _fetch_pdf_bytes(page, context, prospect, tdm_doc):
    """Navigate to the TDM document and return (bytes, error_str).

    Tries three strategies (same as _download_pending in sync_tdm_docs.py):
    1. New tab capture
    2. PDF response in same tab
    3. Current page URL fallback
    Then downloads via context.request.get() or Playwright browser download.
    Returns (pdf_bytes, "") on success, (None, error_message) on failure.
    """
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from tdm.download_surplus_affidavit_headless import (
        navigate_to_documents_tab,
        find_and_click_view_button,
    )
    from apps.scraper.management.commands.sync_tdm_docs import _looks_like_pdf

    if not navigate_to_documents_tab(page, prospect.case_number, tdm_doc.case_id):
        return None, "Navigation to Documents tab failed"

    pdf_url = None

    # Strategy 1: new tab
    try:
        with context.expect_page(timeout=10_000) as new_page_info:
            if not find_and_click_view_button(page, prospect.case_number, tdm_doc.document_id):
                return None, "View button not found"
        pdf_tab = new_page_info.value
        pdf_tab.wait_for_load_state("domcontentloaded", timeout=30_000)
        pdf_url = pdf_tab.url
        pdf_tab.close()
    except PlaywrightTimeoutError:
        # Strategy 2: PDF response in same tab
        try:
            def is_pdf_response(resp):
                try:
                    ct = (resp.headers.get("content-type") or "").lower()
                except Exception:
                    ct = ""
                return "pdf" in ct or resp.url.lower().endswith(".pdf")

            with page.expect_response(is_pdf_response, timeout=15_000) as resp_info:
                if not find_and_click_view_button(page, prospect.case_number, tdm_doc.document_id):
                    return None, "View button not found"
            pdf_url = resp_info.value.url
        except PlaywrightTimeoutError:
            # Strategy 3: current page URL
            if page.url and page.url != "https://miamidade.realtdm.com/public/cases/List":
                pdf_url = page.url

    if not pdf_url:
        return None, "No PDF URL captured"

    api_resp = context.request.get(pdf_url, timeout=30_000)
    if not api_resp.ok:
        return None, f"HTTP {api_resp.status}"

    body = api_resp.body()
    if _looks_like_pdf(body):
        return body, ""

    # Fallback: browser-managed download
    from apps.scraper.management.commands.sync_tdm_docs import _try_playwright_download
    import tempfile
    import pathlib
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = pathlib.Path(tmp.name)
    ok, msg = _try_playwright_download(page, prospect, tdm_doc, tmp_path)
    if ok:
        data = tmp_path.read_bytes()
        try:
            tmp_path.unlink()
        except Exception:
            pass
        return data, ""
    try:
        tmp_path.unlink()
    except Exception:
        pass
    ct = (api_resp.headers.get("content-type") or "unknown content-type").lower()
    return None, f"Non-PDF response ({ct}); fallback failed: {msg}"


# ---------------------------------------------------------------------------
# View-only (no DB write)
# ---------------------------------------------------------------------------

def start_single_doc_view(prospect_pk: int, tdm_doc_pk: int) -> bool:
    """Start a background job to fetch a TDM doc for inline viewing (no DB write).

    Returns False if already running for this doc.
    """
    key = (prospect_pk, tdm_doc_pk)
    with _lock:
        if _view_status.get(key, {}).get("state") == "running":
            return False
        _view_status[key] = {"state": "running", "started_at": datetime.now().isoformat()}
    thread = threading.Thread(
        target=_run_single_doc_view,
        args=(prospect_pk, tdm_doc_pk),
        daemon=True,
    )
    thread.start()
    return True


def get_single_doc_view_status(prospect_pk: int, tdm_doc_pk: int) -> dict:
    """Return a copy of the current view status for this document."""
    key = (prospect_pk, tdm_doc_pk)
    with _lock:
        return dict(_view_status.get(key, {"state": "idle"}))


def pop_single_doc_view_bytes(prospect_pk: int, tdm_doc_pk: int):
    """Pop and return cached PDF bytes (one-time serve). Returns None if not ready."""
    key = (prospect_pk, tdm_doc_pk)
    with _lock:
        return _view_cache.pop(key, None)


def _run_single_doc_view(prospect_pk: int, tdm_doc_pk: int) -> None:
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    key = (prospect_pk, tdm_doc_pk)
    try:
        from playwright.sync_api import sync_playwright
        from apps.prospects.models import Prospect, ProspectTDMDocument
        from apps.scraper.management.commands.sync_tdm_docs import BROWSER_ARGS

        prospect = Prospect.objects.select_related("county", "county__state").get(pk=prospect_pk)
        tdm_doc = ProspectTDMDocument.objects.get(pk=tdm_doc_pk, prospect=prospect)

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(**BROWSER_ARGS)
            page = context.new_page()
            try:
                pdf_bytes, error = _fetch_pdf_bytes(page, context, prospect, tdm_doc)
            finally:
                context.close()
                browser.close()

        if pdf_bytes:
            with _lock:
                _view_cache[key] = pdf_bytes
                _view_status[key] = {"state": "ready", "finished_at": datetime.now().isoformat()}
        else:
            with _lock:
                _view_status[key] = {
                    "state": "failed",
                    "error": error,
                    "finished_at": datetime.now().isoformat(),
                }
    except Exception as exc:
        with _lock:
            _view_status[key] = {
                "state": "failed",
                "error": str(exc),
                "finished_at": datetime.now().isoformat(),
            }


# ---------------------------------------------------------------------------
# Download (saves to disk + DB)
# ---------------------------------------------------------------------------

def start_single_doc_download(prospect_pk: int, tdm_doc_pk: int) -> bool:
    """Start a background job to download a TDM doc and save it to DB.

    Returns False if already running for this doc.
    """
    key = (prospect_pk, tdm_doc_pk)
    with _lock:
        if _dl_status.get(key, {}).get("state") == "running":
            return False
        _dl_status[key] = {"state": "running", "started_at": datetime.now().isoformat()}
    thread = threading.Thread(
        target=_run_single_doc_download,
        args=(prospect_pk, tdm_doc_pk),
        daemon=True,
    )
    thread.start()
    return True


def get_single_doc_download_status(prospect_pk: int, tdm_doc_pk: int) -> dict:
    """Return a copy of the current download status for this document."""
    key = (prospect_pk, tdm_doc_pk)
    with _lock:
        return dict(_dl_status.get(key, {"state": "idle"}))


def _run_single_doc_download(prospect_pk: int, tdm_doc_pk: int) -> None:
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    key = (prospect_pk, tdm_doc_pk)
    try:
        from pathlib import Path
        from django.conf import settings
        from playwright.sync_api import sync_playwright
        from apps.prospects.models import Prospect, ProspectTDMDocument
        from apps.scraper.management.commands.sync_tdm_docs import (
            BROWSER_ARGS,
            MEDIA_ROOT,
            safe_relative_path,
            safe_filename,
        )

        prospect = Prospect.objects.select_related("county", "county__state").get(pk=prospect_pk)
        tdm_doc = ProspectTDMDocument.objects.get(pk=tdm_doc_pk, prospect=prospect)

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(**BROWSER_ARGS)
            page = context.new_page()
            try:
                pdf_bytes, error = _fetch_pdf_bytes(page, context, prospect, tdm_doc)
            finally:
                context.close()
                browser.close()

        if not pdf_bytes:
            tdm_doc.download_error = error
            tdm_doc.save(update_fields=["download_error", "last_checked_at"])
            with _lock:
                _dl_status[key] = {
                    "state": "failed",
                    "error": error,
                    "finished_at": datetime.now().isoformat(),
                }
            return

        dest_dir = Path(MEDIA_ROOT) / "prospects" / str(prospect.pk) / "tdm"
        dest_dir.mkdir(parents=True, exist_ok=True)
        fname = safe_filename(tdm_doc.filename or tdm_doc.title)
        if not fname.lower().endswith(".pdf"):
            fname += ".pdf"
        dest = dest_dir / fname
        dest.write_bytes(pdf_bytes)

        tdm_doc.is_downloaded = True
        tdm_doc.downloaded_at = datetime.now()
        tdm_doc.local_path = safe_relative_path(dest)
        tdm_doc.download_error = ""
        tdm_doc.save(update_fields=["is_downloaded", "downloaded_at", "local_path", "download_error", "last_checked_at"])

        with _lock:
            _dl_status[key] = {
                "state": "completed",
                "finished_at": datetime.now().isoformat(),
            }
    except Exception as exc:
        with _lock:
            _dl_status[key] = {
                "state": "failed",
                "error": str(exc),
                "finished_at": datetime.now().isoformat(),
            }

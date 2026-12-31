"""Typed HTTP client for the ProcureAI FastAPI v1 backend."""

from __future__ import annotations

import re
from typing import Any, Literal

import httpx

_FILENAME_RE = re.compile(r'filename="?([^";]+)"?')


class APIError(Exception):
    """Structured error parsed from ProcureAI API error envelopes or network failures."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.request_id = request_id
        self.details = details or {}

    def __str__(self) -> str:
        prefix = f"[{self.status_code} {self.code}]" if self.code else f"[{self.status_code}]"
        return f"{prefix} {self.message}"


class ProcureAIAPIClient:
    """Thin, stateless client wrapping all ProcureAI `/api/v1` endpoints."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_prefix = f"{self.base_url}/api/v1"
        self.token = token
        self.timeout = timeout
        self._client = client

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
        data: dict[str, Any] | None = None,
        timeout: float | None = None,
        expect_bytes: bool = False,
    ) -> Any:
        url = f"{self.api_prefix}{path}"
        headers = self._headers()
        if expect_bytes:
            headers.pop("Accept", None)

        req_timeout = timeout if timeout is not None else self.timeout
        try:
            if self._client is not None:
                resp = self._client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    files=files,
                    data=data,
                    headers=headers,
                    timeout=req_timeout,
                )
            else:
                with httpx.Client(timeout=req_timeout) as client:
                    resp = client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        files=files,
                        data=data,
                        headers=headers,
                    )
        except httpx.RequestError as exc:
            raise APIError(
                status_code=0,
                code="NETWORK_ERROR",
                message=f"Could not reach backend at {self.base_url}: {exc}",
            ) from exc

        if resp.status_code >= 400:
            self._raise_for_error(resp)

        if expect_bytes:
            return resp
        if not resp.content:
            return None
        return resp.json()

    @staticmethod
    def _raise_for_error(resp: httpx.Response) -> None:
        code = "HTTP_ERROR"
        message = resp.text or f"Request failed with status {resp.status_code}"
        request_id = resp.headers.get("X-Request-ID")
        details: dict[str, Any] = {}
        try:
            payload = resp.json()
        except ValueError:
            payload = None

        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                code = str(err.get("code") or code)
                message = str(err.get("message") or message)
                request_id = err.get("request_id") or request_id
                if isinstance(err.get("details"), dict):
                    details = err["details"]
            elif "detail" in payload:
                detail = payload["detail"]
                message = str(detail)
                if resp.status_code == 422:
                    code = "VALIDATION_ERROR"

        raise APIError(
            status_code=resp.status_code,
            code=code,
            message=message,
            request_id=request_id,
            details=details,
        )

    # ── Health & Auth ──────────────────────────────────────────────────────

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health", timeout=5.0)

    def login(self, email: str, password: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/auth/login",
            json_body={"email": email.strip(), "password": password},
        )

    def get_me(self) -> dict[str, Any]:
        return self._request("GET", "/auth/me")

    def list_users(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        return self._request("GET", "/auth/users", params={"limit": limit, "offset": offset})

    def create_user(
        self,
        *,
        email: str,
        full_name: str,
        password: str,
        role: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/auth/users",
            json_body={
                "email": email.strip(),
                "full_name": full_name.strip(),
                "password": password,
                "role": role,
            },
        )

    def update_user(
        self,
        user_id: str,
        *,
        full_name: str | None = None,
        role: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if full_name is not None:
            body["full_name"] = full_name
        if role is not None:
            body["role"] = role
        if is_active is not None:
            body["is_active"] = is_active
        return self._request("PATCH", f"/auth/users/{user_id}", json_body=body)

    # ── Procurement Requests (RFQs) ────────────────────────────────────────

    def create_procurement_request(
        self,
        *,
        title: str,
        user_query: str,
        item_category: str | None = None,
        requested_quantity: int | None = None,
        budget_amount: float | None = None,
        currency: str = "INR",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "title": title.strip(),
            "user_query": user_query.strip(),
            "currency": currency.upper(),
        }
        if item_category:
            body["item_category"] = item_category.strip()
        if requested_quantity is not None:
            body["requested_quantity"] = requested_quantity
        if budget_amount is not None:
            body["budget_amount"] = budget_amount
        return self._request("POST", "/procurement-requests", json_body=body)

    def list_procurement_requests(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if status:
            params["status"] = status
        return self._request("GET", "/procurement-requests", params=params)

    def get_procurement_request(self, request_id: str) -> dict[str, Any]:
        return self._request("GET", f"/procurement-requests/{request_id}")

    def extract_request(self, request_id: str, *, force: bool = False) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/procurement-requests/{request_id}/extract",
            params={"force": str(force).lower()},
            timeout=120.0,
        )

    # ── Quotations ─────────────────────────────────────────────────────────

    def upload_quotations(
        self,
        *,
        files: list[tuple[str, bytes, str]],
        request_id: str | None = None,
        user_query: str | None = None,
    ) -> dict[str, Any]:
        multipart = [("files", (name, content, mime)) for name, content, mime in files]
        data: dict[str, Any] = {}
        if request_id:
            data["request_id"] = request_id
        if user_query:
            data["user_query"] = user_query
        return self._request(
            "POST",
            "/quotations/upload",
            files=multipart,
            data=data or None,
            timeout=60.0,
        )

    def list_quotations(
        self,
        *,
        request_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if request_id:
            params["request_id"] = request_id
        return self._request("GET", "/quotations", params=params)

    # ── Vendors & Purchase History ─────────────────────────────────────────

    def list_vendors(
        self,
        *,
        category: str | None = None,
        is_active: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if category:
            params["category"] = category
        if is_active is not None:
            params["is_active"] = is_active
        return self._request("GET", "/vendors", params=params)

    def get_vendor_purchase_history(
        self,
        vendor_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/vendors/{vendor_id}/purchase-history",
            params={"limit": limit, "offset": offset},
        )

    # ── RAG Retrieval ──────────────────────────────────────────────────────

    def search_rag(
        self,
        *,
        query: str,
        scope: Literal["policies", "vendor_history", "both"] = "both",
        top_k: int = 5,
        category: str | None = None,
        vendor_code: str | None = None,
        only_active: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "query": query.strip(),
            "scope": scope,
            "top_k": top_k,
            "only_active": only_active,
        }
        if category:
            body["category"] = category.strip()
        if vendor_code:
            body["vendor_code"] = vendor_code.strip()
        return self._request("POST", "/retrieval/search", json_body=body, timeout=60.0)

    def reindex_rag(self) -> dict[str, Any]:
        return self._request("POST", "/retrieval/reindex", timeout=180.0)

    # ── Procurement Analysis, HITL & Reports ───────────────────────────────

    def start_analysis(
        self,
        *,
        request_id: str,
        user_query: str | None = None,
        weights: dict[str, float] | None = None,
        force_extract: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "request_id": request_id,
            "force_extract": force_extract,
        }
        if user_query and user_query.strip():
            body["user_query"] = user_query.strip()
        if weights:
            body["weights"] = weights
        return self._request("POST", "/procurement/analyze", json_body=body)

    def get_run_status(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/procurement/{run_id}/status")

    def get_run_result(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/procurement/{run_id}/result")

    def list_rfq_runs(self, request_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/procurement-requests/{request_id}/runs")

    def approve_run(
        self,
        run_id: str,
        *,
        comment: str | None = None,
        override_warnings: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"override_warnings": override_warnings}
        if comment and comment.strip():
            body["comment"] = comment.strip()
        return self._request("POST", f"/procurement/{run_id}/approve", json_body=body, timeout=60.0)

    def reject_run(self, run_id: str, *, comment: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/procurement/{run_id}/reject",
            json_body={"comment": comment.strip()},
            timeout=60.0,
        )

    def request_changes(self, run_id: str, *, feedback: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/procurement/{run_id}/request-changes",
            json_body={"feedback": feedback.strip()},
            timeout=60.0,
        )

    def retry_run(self, run_id: str) -> dict[str, Any]:
        return self._request("POST", f"/procurement/{run_id}/retry", timeout=60.0)

    def download_report(
        self,
        run_id: str,
        *,
        fmt: Literal["pdf", "md"] = "pdf",
    ) -> tuple[bytes, str]:
        resp = self._request(
            "GET",
            f"/procurement/{run_id}/report",
            params={"format": fmt},
            timeout=60.0,
            expect_bytes=True,
        )
        cd = resp.headers.get("content-disposition", "")
        match = _FILENAME_RE.search(cd)
        default_ext = "pdf" if fmt == "pdf" else "md"
        filename = match.group(1) if match else f"procureai-report-{run_id}.{default_ext}"
        return resp.content, filename

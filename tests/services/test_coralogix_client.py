"""Direct unit tests for app/services/coralogix/client.py.

Covers the client return envelopes directly rather than through tool wrappers.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.integrations.models import CoralogixIntegrationConfig
from app.services.coralogix.client import (
    CoralogixClient,
    _ensure_limit_clause,
    _escape_query_value,
    build_coralogix_logs_query,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_URL = "https://api.coralogix.com"
_API_KEY = "cx_test_key"


def _make_client(
    api_key: str = _API_KEY,
    base_url: str = _BASE_URL,
) -> CoralogixClient:
    config = CoralogixIntegrationConfig(api_key=api_key, base_url=base_url)
    return CoralogixClient(config)


def _http_error(status_code: int, body: str = "error") -> httpx.HTTPStatusError:
    response = MagicMock(spec=httpx.Response)
    response.status_code = status_code
    response.text = body
    request = MagicMock(spec=httpx.Request)
    return httpx.HTTPStatusError(message="error", request=request, response=response)


# ---------------------------------------------------------------------------
# _escape_query_value
# ---------------------------------------------------------------------------


class TestEscapeQueryValue:
    def test_no_special_chars(self) -> None:
        assert _escape_query_value("hello world") == "hello world"

    def test_escapes_single_quote(self) -> None:
        assert _escape_query_value("it's") == "it\\'s"

    def test_escapes_backslash(self) -> None:
        assert _escape_query_value("a\\b") == "a\\\\b"

    def test_escapes_both(self) -> None:
        assert _escape_query_value("a\\'b") == "a\\\\\\'b"


# ---------------------------------------------------------------------------
# _ensure_limit_clause
# ---------------------------------------------------------------------------


class TestEnsureLimitClause:
    def test_appends_limit_when_absent(self) -> None:
        result = _ensure_limit_clause("source logs", 25)
        assert result == "source logs | limit 25"

    def test_leaves_existing_limit_intact(self) -> None:
        result = _ensure_limit_clause("source logs | limit 10", 50)
        assert result == "source logs | limit 10"

    def test_case_insensitive_limit_detection(self) -> None:
        result = _ensure_limit_clause("source logs | LIMIT 5", 100)
        assert result == "source logs | LIMIT 5"

    def test_minimum_limit_of_one(self) -> None:
        result = _ensure_limit_clause("source logs", 0)
        assert result == "source logs | limit 1"

    def test_strips_whitespace(self) -> None:
        result = _ensure_limit_clause("  source logs  ", 10)
        assert result == "source logs | limit 10"


# ---------------------------------------------------------------------------
# build_coralogix_logs_query
# ---------------------------------------------------------------------------


class TestBuildCoralogixLogsQuery:
    def test_raw_query_returned_with_limit(self) -> None:
        result = build_coralogix_logs_query(raw_query="source logs | filter $d.level == 'error'", limit=5)
        assert result == "source logs | filter $d.level == 'error' | limit 5"

    def test_raw_query_with_existing_limit_unchanged(self) -> None:
        result = build_coralogix_logs_query(raw_query="source logs | limit 3")
        assert result == "source logs | limit 3"

    def test_no_filters_produces_minimal_query(self) -> None:
        result = build_coralogix_logs_query(limit=20)
        assert result == "source logs | limit 20"

    def test_application_name_filter(self) -> None:
        result = build_coralogix_logs_query(application_name="payments", limit=10)
        assert "$l.applicationname == 'payments'" in result
        assert "limit 10" in result

    def test_subsystem_name_filter(self) -> None:
        result = build_coralogix_logs_query(subsystem_name="worker", limit=10)
        assert "$l.subsystemname == 'worker'" in result

    def test_trace_id_filter(self) -> None:
        result = build_coralogix_logs_query(trace_id="abc-123", limit=10)
        assert "$d.trace_id == 'abc-123'" in result

    def test_text_query_filter(self) -> None:
        result = build_coralogix_logs_query(text_query="pipeline failed", limit=10)
        assert "$d.message.contains('pipeline failed')" in result

    def test_multiple_filters_combined(self) -> None:
        result = build_coralogix_logs_query(
            application_name="svc",
            subsystem_name="api",
            limit=5,
        )
        assert "$l.applicationname == 'svc'" in result
        assert "$l.subsystemname == 'api'" in result
        assert "limit 5" in result

    def test_values_are_escaped(self) -> None:
        result = build_coralogix_logs_query(application_name="it's", limit=1)
        assert "it\\'s" in result


# ---------------------------------------------------------------------------
# CoralogixClient -- properties
# ---------------------------------------------------------------------------


class TestClientProperties:
    def test_is_configured_true(self) -> None:
        assert _make_client().is_configured is True

    def test_is_configured_false_no_api_key(self) -> None:
        client = _make_client(api_key="")
        assert client.is_configured is False

    def test_query_url(self) -> None:
        client = _make_client(base_url="https://api.coralogix.com")
        assert client.query_url == "https://api.coralogix.com/api/v1/dataprime/query"

    def test_request_headers(self) -> None:
        client = _make_client(api_key="cx_secret")
        headers = client._request_headers()
        assert headers["Authorization"] == "Bearer cx_secret"
        assert headers["Content-Type"] == "application/json"
        assert headers["Accept"] == "application/json"


# ---------------------------------------------------------------------------
# CoralogixClient._items_to_dict
# ---------------------------------------------------------------------------


class TestItemsToDict:
    def test_valid_key_value_list(self) -> None:
        items = [{"key": "foo", "value": "bar"}, {"key": "baz", "value": 42}]
        result = CoralogixClient._items_to_dict(items)
        assert result == {"foo": "bar", "baz": 42}

    def test_non_list_returns_empty(self) -> None:
        assert CoralogixClient._items_to_dict(None) == {}
        assert CoralogixClient._items_to_dict("str") == {}

    def test_items_without_key_are_skipped(self) -> None:
        items = [{"value": "no_key"}, {"key": "k", "value": "v"}]
        result = CoralogixClient._items_to_dict(items)
        assert result == {"k": "v"}

    def test_non_dict_items_skipped(self) -> None:
        result = CoralogixClient._items_to_dict(["not_a_dict"])
        assert result == {}


# ---------------------------------------------------------------------------
# CoralogixClient._parse_user_data
# ---------------------------------------------------------------------------


class TestParseUserData:
    def test_dict_passthrough(self) -> None:
        data = {"message": "hello"}
        assert CoralogixClient._parse_user_data(data) == data

    def test_valid_json_string(self) -> None:
        s = json.dumps({"level": "error", "msg": "oops"})
        result = CoralogixClient._parse_user_data(s)
        assert result == {"level": "error", "msg": "oops"}

    def test_invalid_json_string_returns_empty(self) -> None:
        assert CoralogixClient._parse_user_data("{not json}") == {}

    def test_empty_string_returns_empty(self) -> None:
        assert CoralogixClient._parse_user_data("") == {}

    def test_non_dict_json_returns_empty(self) -> None:
        assert CoralogixClient._parse_user_data("[1,2,3]") == {}

    def test_none_returns_empty(self) -> None:
        assert CoralogixClient._parse_user_data(None) == {}


# ---------------------------------------------------------------------------
# CoralogixClient._parse_ndjson
# ---------------------------------------------------------------------------


class TestParseNdjson:
    def _client(self) -> CoralogixClient:
        return _make_client()

    def test_empty_response(self) -> None:
        result = self._client()._parse_ndjson("")
        assert result == {"query_ids": [], "warnings": [], "rows": []}

    def test_blank_lines_skipped(self) -> None:
        result = self._client()._parse_ndjson("\n\n  \n")
        assert result == {"query_ids": [], "warnings": [], "rows": []}

    def test_invalid_json_lines_skipped(self) -> None:
        result = self._client()._parse_ndjson("not-json\nalso{bad}")
        assert result == {"query_ids": [], "warnings": [], "rows": []}

    def test_extracts_string_query_id(self) -> None:
        line = json.dumps({"queryId": "qid-abc"})
        result = self._client()._parse_ndjson(line)
        assert result["query_ids"] == ["qid-abc"]

    def test_extracts_nested_query_id(self) -> None:
        line = json.dumps({"queryId": {"queryId": "qid-nested"}})
        result = self._client()._parse_ndjson(line)
        assert result["query_ids"] == ["qid-nested"]

    def test_extracts_warning(self) -> None:
        line = json.dumps({"warning": "scan limit reached"})
        result = self._client()._parse_ndjson(line)
        assert result["warnings"] == ["scan limit reached"]

    def test_extracts_rows_from_direct_result(self) -> None:
        row = {"metadata": [], "labels": [], "userData": "{}"}
        line = json.dumps({"result": {"results": [row]}})
        result = self._client()._parse_ndjson(line)
        assert len(result["rows"]) == 1

    def test_extracts_rows_from_background_response(self) -> None:
        row = {"metadata": [], "labels": [], "userData": "{}"}
        line = json.dumps({"response": {"results": {"results": [row]}}})
        result = self._client()._parse_ndjson(line)
        assert len(result["rows"]) == 1

    def test_multiple_lines_aggregated(self) -> None:
        row1 = {"metadata": [], "labels": [], "userData": "{}"}
        row2 = {"metadata": [], "labels": [], "userData": "{}"}
        lines = "\n".join([
            json.dumps({"result": {"results": [row1]}}),
            json.dumps({"result": {"results": [row2]}}),
        ])
        result = self._client()._parse_ndjson(lines)
        assert len(result["rows"]) == 2


# ---------------------------------------------------------------------------
# CoralogixClient._normalize_row
# ---------------------------------------------------------------------------


class TestNormalizeRow:
    def _client(self) -> CoralogixClient:
        return _make_client()

    def _make_row(
        self,
        *,
        metadata: list | None = None,
        labels: list | None = None,
        user_data: str | dict | None = None,
    ) -> dict:
        return {
            "metadata": metadata or [],
            "labels": labels or [],
            "userData": user_data or "{}",
        }

    def test_extracts_message_from_user_data(self) -> None:
        row = self._make_row(user_data=json.dumps({"message": "hello"}))
        result = self._client()._normalize_row(row)
        assert result["message"] == "hello"

    def test_extracts_level_from_user_data(self) -> None:
        row = self._make_row(user_data=json.dumps({"level": "ERROR"}))
        result = self._client()._normalize_row(row)
        assert result["level"] == "ERROR"

    def test_extracts_trace_id_from_user_data(self) -> None:
        row = self._make_row(user_data=json.dumps({"trace_id": "t-123"}))
        result = self._client()._normalize_row(row)
        assert result["trace_id"] == "t-123"

    def test_extracts_application_name_from_labels(self) -> None:
        labels = [{"key": "applicationname", "value": "payments"}]
        row = self._make_row(labels=labels)
        result = self._client()._normalize_row(row)
        assert result["application_name"] == "payments"

    def test_extracts_subsystem_name_from_labels(self) -> None:
        labels = [{"key": "subsystemname", "value": "worker"}]
        row = self._make_row(labels=labels)
        result = self._client()._normalize_row(row)
        assert result["subsystem_name"] == "worker"

    def test_returns_all_expected_keys(self) -> None:
        result = self._client()._normalize_row(self._make_row())
        expected_keys = {
            "timestamp", "message", "level", "trace_id",
            "application_name", "subsystem_name", "labels", "metadata", "user_data",
        }
        assert set(result.keys()) == expected_keys

    def test_empty_row_returns_empty_strings(self) -> None:
        result = self._client()._normalize_row(self._make_row())
        assert result["message"] == ""
        assert result["level"] == ""
        assert result["trace_id"] == ""
        assert result["application_name"] == ""


# ---------------------------------------------------------------------------
# CoralogixClient.query_logs
# ---------------------------------------------------------------------------


class TestQueryLogs:
    def _client(self) -> CoralogixClient:
        return _make_client()

    def _ndjson_response(self, rows: list[dict]) -> str:
        return json.dumps({"result": {"results": rows}})

    def test_success_returns_envelope(self) -> None:
        mock_resp = MagicMock()
        mock_resp.text = self._ndjson_response([])
        mock_resp.raise_for_status.return_value = None
        with patch("httpx.post", return_value=mock_resp):
            result = self._client().query_logs("source logs | limit 5")
        assert result["success"] is True
        assert "logs" in result
        assert "total" in result
        assert "query" in result
        assert "query_ids" in result
        assert "warnings" in result

    def test_success_with_rows_normalizes_logs(self) -> None:
        row = {"metadata": [], "labels": [], "userData": json.dumps({"message": "boom"})}
        mock_resp = MagicMock()
        mock_resp.text = self._ndjson_response([row])
        mock_resp.raise_for_status.return_value = None
        with patch("httpx.post", return_value=mock_resp):
            result = self._client().query_logs("source logs | limit 1")
        assert result["success"] is True
        assert result["total"] == 1
        assert result["logs"][0]["message"] == "boom"

    def test_limit_appended_to_query(self) -> None:
        mock_resp = MagicMock()
        mock_resp.text = self._ndjson_response([])
        mock_resp.raise_for_status.return_value = None
        captured: list[dict] = []
        def fake_post(url, *, headers, json, timeout):  # noqa: ANN001
            captured.append(json)
            return mock_resp
        with patch("httpx.post", side_effect=fake_post):
            self._client().query_logs("source logs", limit=7)
        assert captured[0]["query"] == "source logs | limit 7"

    def test_http_status_error_returns_failure(self) -> None:
        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = _http_error(429, "rate limited")
        with patch("httpx.post", return_value=mock_resp):
            result = self._client().query_logs("source logs | limit 1")
        assert result["success"] is False
        assert "429" in result["error"]

    def test_network_exception_returns_failure(self) -> None:
        with patch("httpx.post", side_effect=Exception("connection refused")):
            result = self._client().query_logs("source logs | limit 1")
        assert result["success"] is False
        assert "connection refused" in result["error"]

    def test_time_range_affects_metadata_dates(self) -> None:
        mock_resp = MagicMock()
        mock_resp.text = self._ndjson_response([])
        mock_resp.raise_for_status.return_value = None
        captured: list[dict] = []
        def fake_post(url, *, headers, json, timeout):  # noqa: ANN001
            captured.append(json)
            return mock_resp
        with patch("httpx.post", side_effect=fake_post):
            self._client().query_logs("source logs | limit 1", time_range_minutes=120)
        meta = captured[0]["metadata"]
        assert "startDate" in meta
        assert "endDate" in meta


# ---------------------------------------------------------------------------
# CoralogixClient.validate_access
# ---------------------------------------------------------------------------


class TestValidateAccess:
    def _client(self) -> CoralogixClient:
        return _make_client()

    def test_success_returns_trimmed_envelope(self) -> None:
        with patch.object(
            self._client().__class__,
            "query_logs",
            return_value={"success": True, "total": 1, "warnings": []},
        ):
            client = self._client()
            client.query_logs = MagicMock(
                return_value={"success": True, "total": 1, "warnings": []}
            )
            result = client.validate_access()
        assert result["success"] is True
        assert result["total"] == 1
        assert result["warnings"] == []
        assert "logs" not in result
        assert "query" not in result

    def test_failure_passes_error_through(self) -> None:
        client = self._client()
        client.query_logs = MagicMock(
            return_value={"success": False, "error": "HTTP 401: unauthorized"}
        )
        result = client.validate_access()
        assert result["success"] is False
        assert "401" in result["error"]

    def test_calls_query_logs_with_lightweight_query(self) -> None:
        client = self._client()
        client.query_logs = MagicMock(
            return_value={"success": True, "total": 0, "warnings": []}
        )
        client.validate_access()
        client.query_logs.assert_called_once_with(
            "source logs | limit 1", time_range_minutes=15, limit=1
        )

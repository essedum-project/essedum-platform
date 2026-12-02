"""Interoperability tests: Graceful degradation with standard A2A clients.

Tests that A2A-T agents work correctly with clients unaware of extensions.
"""

import pytest

from a2a_telecom.extension import (
    TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI,
    ALL_EXTENSION_URIS,
    get_active_extensions, parse_extension_metadata, set_extension_metadata,
    build_extensions_header,
)
from a2a_telecom.task_t import TelecomTask, serialize_telecom_task


class TestGracefulDegradation:
    def test_no_extension_header(self):
        """Standard A2A client sends no A2A-Extensions header."""
        headers = {"Content-Type": "application/json"}
        active = get_active_extensions(headers)
        assert active == set()

    def test_empty_extension_header(self):
        """Empty A2A-Extensions header."""
        headers = {"A2A-Extensions": ""}
        active = get_active_extensions(headers)
        assert active == set()

    def test_no_metadata_in_part(self):
        """Standard A2A message part without metadata."""
        part = {"text": "Hello agent"}
        result = parse_extension_metadata(part, TASK_T_NL_URI)
        assert result is None

    def test_empty_metadata(self):
        """Part with empty metadata dict."""
        part = {"text": "Hello", "metadata": {}}
        result = parse_extension_metadata(part, TASK_T_NL_URI)
        assert result is None


class TestSelectiveActivation:
    def test_activate_task_t_only(self):
        """Client activates Task-T but not Event-T or Negotiation-T."""
        headers = {"A2A-Extensions": TASK_T_NL_URI}
        active = get_active_extensions(headers)
        assert active == {TASK_T_NL_URI}
        assert EVENT_T_NL_URI not in active
        assert NEGOTIATION_T_NL_URI not in active

    def test_activate_multiple(self):
        """Client activates Task-T and Negotiation-T."""
        header = build_extensions_header({TASK_T_NL_URI, NEGOTIATION_T_NL_URI})
        active = get_active_extensions({"A2A-Extensions": header})
        assert active == {TASK_T_NL_URI, NEGOTIATION_T_NL_URI}
        assert EVENT_T_NL_URI not in active


class TestMultipleExtensionsCoexist:
    def test_multiple_extensions_in_same_part(self):
        """Multiple extension metadata in the same message part."""
        part = {"text": "Multi-extension message"}

        task = TelecomTask(task_description="test task")
        set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))
        set_extension_metadata(part, NEGOTIATION_T_NL_URI, {"negotiationType": "TARGET"})

        # Both extension data present and independent
        task_data = parse_extension_metadata(part, TASK_T_NL_URI)
        neg_data = parse_extension_metadata(part, NEGOTIATION_T_NL_URI)
        assert task_data is not None
        assert neg_data is not None
        assert task_data["taskDescription"] == "test task"
        assert neg_data["negotiationType"] == "TARGET"


class TestUnknownExtensions:
    def test_unknown_uri_ignored(self):
        """Unknown extension URI in header is filtered out."""
        headers = {
            "A2A-Extensions": f"{TASK_T_NL_URI}, https://example.com/unknown-ext/v1"
        }
        active = get_active_extensions(headers)
        assert active == {TASK_T_NL_URI}

    def test_all_unknown_returns_empty(self):
        """All unknown URIs returns empty set."""
        headers = {"A2A-Extensions": "https://example.com/ext1, https://example.com/ext2"}
        active = get_active_extensions(headers)
        assert active == set()

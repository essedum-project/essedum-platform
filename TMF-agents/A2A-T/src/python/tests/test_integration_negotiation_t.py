"""Integration test: Multi-round negotiation lifecycle.

Tests a multi-round Negotiation-T flow between requester and executor.
"""

import pytest

from a2a_telecom.negotiation_t import (
    Negotiation, NegotiationType, NegotiationState,
    TargetNegotiation, NegotiationManager,
    serialize_negotiation, deserialize_negotiation,
)
from a2a_telecom.extension import (
    NEGOTIATION_T_NL_URI, set_extension_metadata, parse_extension_metadata,
    build_extensions_header, get_active_extensions,
)


class TestNegotiationLifecycle:
    def test_multi_round_target_negotiation(self):
        """Full flow: ambiguous task -> clarification -> confirmation -> proceed."""
        mgr = NegotiationManager()

        # Round 1: Executor asks for clarification
        round1 = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(
                objective_confirmation="Please confirm diagnosis scope",
                original_objective="Diagnose fault on DUB-RAN-042",
                objective_recognition="Fault diagnosis on cell site DUB-RAN-042",
                follow_up_information="Should I check neighboring sites?",
            ),
        )

        # Executor sends negotiation in A2A message
        part1 = {"text": "Please clarify the scope"}
        set_extension_metadata(part1, NEGOTIATION_T_NL_URI, serialize_negotiation(round1))

        # Server starts negotiation session
        session_id = mgr.start_negotiation(NegotiationType.TARGET, round1)
        assert mgr.get_negotiation_state(session_id) == NegotiationState.IN_PROGRESS

        # Round 2: Requester responds with clarification
        round2_data = parse_extension_metadata(part1, NEGOTIATION_T_NL_URI)
        round2_neg = deserialize_negotiation(round2_data)
        assert round2_neg.negotiation_type == NegotiationType.TARGET

        response = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(
                objective_confirmation="Confirmed: DUB-RAN-042 only, no neighbors",
            ),
        )

        # Serialize response and process
        resp_part = {"text": "Confirmed scope"}
        set_extension_metadata(resp_part, NEGOTIATION_T_NL_URI, serialize_negotiation(response))

        resp_data = parse_extension_metadata(resp_part, NEGOTIATION_T_NL_URI)
        resp_neg = deserialize_negotiation(resp_data)
        mgr.process_negotiation_response(session_id, resp_neg)

        # Verify session state
        session = mgr.get_session(session_id)
        assert len(session.rounds) == 2
        assert session.state == NegotiationState.IN_PROGRESS

        # Complete negotiation
        mgr.complete_negotiation(session_id)
        assert mgr.get_negotiation_state(session_id) == NegotiationState.COMPLETED

    def test_negotiation_with_a2a_input_required(self):
        """Negotiation integrates with A2A INPUT_REQUIRED task state."""
        # Simulate task entering INPUT_REQUIRED during negotiation
        task_status = {"state": "TASK_STATE_INPUT_REQUIRED"}

        neg = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(
                objective_confirmation="Need clarification",
            ),
        )

        # Task response includes negotiation metadata and INPUT_REQUIRED
        response = {
            "task": {
                "id": "task-001",
                "status": task_status,
            },
        }

        part = {"text": "Please clarify"}
        set_extension_metadata(part, NEGOTIATION_T_NL_URI, serialize_negotiation(neg))

        # Client sees INPUT_REQUIRED and reads negotiation metadata
        neg_data = parse_extension_metadata(part, NEGOTIATION_T_NL_URI)
        assert neg_data is not None
        parsed = deserialize_negotiation(neg_data)
        assert parsed.negotiation_type == NegotiationType.TARGET

    def test_extensions_header_for_negotiation(self):
        """Verify A2A-Extensions header works for Negotiation-T."""
        headers = {"A2A-Extensions": build_extensions_header({NEGOTIATION_T_NL_URI})}
        active = get_active_extensions(headers)
        assert NEGOTIATION_T_NL_URI in active

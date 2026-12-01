"""Unit tests for the Negotiation-T profile handler."""

import pytest

from a2a_telecom.negotiation_t import (
    Negotiation, NegotiationType, NegotiationState,
    TargetNegotiation, FeasibilityNegotiation, InformationNegotiation,
    NegotiationManager,
    serialize_negotiation, deserialize_negotiation,
)
from a2a_telecom.extension import NEGOTIATION_T_NL_URI, set_extension_metadata, parse_extension_metadata


class TestTargetNegotiationRoundTrip:
    def test_full_target(self):
        neg = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(
                objective_confirmation="Please confirm scope",
                original_objective="Diagnose fault",
                objective_recognition="Fault diagnosis on DUB-RAN-042",
                follow_up_information="Check neighbors?",
            ),
        )
        data = serialize_negotiation(neg)
        assert data["negotiationType"] == "NEGOTIATION_TYPE_TARGET"
        assert "targetNegotiation" in data
        assert "feasibilityNegotiation" not in data
        assert "informationNegotiation" not in data

        neg2 = deserialize_negotiation(data)
        assert neg2.negotiation_type == NegotiationType.TARGET
        assert neg2.target_negotiation.objective_confirmation == "Please confirm scope"
        assert neg2.target_negotiation.follow_up_information == "Check neighbors?"


class TestFeasibilityNegotiationRoundTrip:
    def test_full_feasibility(self):
        neg = Negotiation(
            negotiation_type=NegotiationType.FEASIBILITY,
            feasibility_negotiation=FeasibilityNegotiation(
                feasibility_confirmation="Can you handle this?",
                task_information="Cross-domain diagnosis",
                constraints="Within 2 hours",
                output_format="Yes/no with rationale",
            ),
        )
        data = serialize_negotiation(neg)
        assert data["negotiationType"] == "NEGOTIATION_TYPE_FEASIBILITY"
        assert "feasibilityNegotiation" in data
        assert "targetNegotiation" not in data

        neg2 = deserialize_negotiation(data)
        assert neg2.negotiation_type == NegotiationType.FEASIBILITY
        assert neg2.feasibility_negotiation.task_information == "Cross-domain diagnosis"


class TestInformationNegotiationRoundTrip:
    def test_full_information(self):
        neg = Negotiation(
            negotiation_type=NegotiationType.INFORMATION,
            information_negotiation=InformationNegotiation(
                information_supplement_request="Need topology data",
                required_information_items=["link capacities", "routing tables"],
                output_format_specification="JSON",
            ),
        )
        data = serialize_negotiation(neg)
        assert data["negotiationType"] == "NEGOTIATION_TYPE_INFORMATION"
        assert "informationNegotiation" in data

        neg2 = deserialize_negotiation(data)
        assert neg2.information_negotiation.information_supplement_request == "Need topology data"
        assert len(neg2.information_negotiation.required_information_items) == 2

    def test_rejection_flow(self):
        neg = Negotiation(
            negotiation_type=NegotiationType.INFORMATION,
            information_negotiation=InformationNegotiation(
                information_supplement_request="Need data",
                data_request_rejection="Cannot provide",
                reason_for_rejection="Security policy",
                alternative_solution_proposal="Anonymized summary instead",
            ),
        )
        data = serialize_negotiation(neg)
        neg2 = deserialize_negotiation(data)
        assert neg2.information_negotiation.data_request_rejection == "Cannot provide"
        assert neg2.information_negotiation.reason_for_rejection == "Security policy"
        assert neg2.information_negotiation.alternative_solution_proposal == "Anonymized summary instead"


class TestNegotiationEnvelope:
    @pytest.mark.parametrize("neg_type", list(NegotiationType))
    def test_enum_values(self, neg_type):
        assert neg_type.value.startswith("NEGOTIATION_TYPE_")

    def test_oneof_only_active_field(self):
        neg = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(objective_confirmation="test"),
            feasibility_negotiation=FeasibilityNegotiation(feasibility_confirmation="test"),
        )
        data = serialize_negotiation(neg)
        assert "targetNegotiation" in data
        assert "feasibilityNegotiation" not in data


class TestNegotiationStateMachine:
    def test_start_and_complete(self):
        mgr = NegotiationManager()
        neg = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(objective_confirmation="test"),
        )
        sid = mgr.start_negotiation(NegotiationType.TARGET, neg)
        assert mgr.get_negotiation_state(sid) == NegotiationState.IN_PROGRESS

        mgr.complete_negotiation(sid)
        assert mgr.get_negotiation_state(sid) == NegotiationState.COMPLETED

    def test_multi_round(self):
        mgr = NegotiationManager()
        round1 = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(objective_confirmation="Clarify?"),
        )
        sid = mgr.start_negotiation(NegotiationType.TARGET, round1)

        round2 = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(objective_confirmation="Confirmed"),
        )
        mgr.process_negotiation_response(sid, round2)

        session = mgr.get_session(sid)
        assert len(session.rounds) == 2
        assert session.state == NegotiationState.IN_PROGRESS

        mgr.complete_negotiation(sid)
        assert session.state == NegotiationState.COMPLETED

    def test_rejection(self):
        mgr = NegotiationManager()
        neg = Negotiation(
            negotiation_type=NegotiationType.FEASIBILITY,
            feasibility_negotiation=FeasibilityNegotiation(feasibility_confirmation="test"),
        )
        sid = mgr.start_negotiation(NegotiationType.FEASIBILITY, neg)
        mgr.reject_negotiation(sid)
        assert mgr.get_negotiation_state(sid) == NegotiationState.REJECTED

    def test_respond_to_completed_raises(self):
        mgr = NegotiationManager()
        neg = Negotiation(negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(objective_confirmation="test"))
        sid = mgr.start_negotiation(NegotiationType.TARGET, neg)
        mgr.complete_negotiation(sid)

        with pytest.raises(ValueError, match="not IN_PROGRESS"):
            mgr.process_negotiation_response(sid, neg)

    def test_nonexistent_session_raises(self):
        mgr = NegotiationManager()
        with pytest.raises(KeyError):
            mgr.get_negotiation_state("nonexistent")
        with pytest.raises(KeyError):
            mgr.complete_negotiation("nonexistent")

    def test_get_session(self):
        mgr = NegotiationManager()
        assert mgr.get_session("nonexistent") is None


class TestMetadataNamespacing:
    def test_negotiation_t_uri_as_key(self):
        neg = Negotiation(
            negotiation_type=NegotiationType.TARGET,
            target_negotiation=TargetNegotiation(objective_confirmation="test"),
        )
        part = {"text": "negotiate"}
        set_extension_metadata(part, NEGOTIATION_T_NL_URI, serialize_negotiation(neg))
        retrieved = parse_extension_metadata(part, NEGOTIATION_T_NL_URI)
        assert retrieved["negotiationType"] == "NEGOTIATION_TYPE_TARGET"

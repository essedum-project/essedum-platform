"""Negotiation-T profile handler for multi-round task negotiation.

Provides data models and state machine for the Negotiation-T extension
profile, which supports target clarification, feasibility assessment,
and information supplementation between telecom agents.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from a2a_telecom.task_t import _serialize, _find_enum, _strip_defaults


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class NegotiationType(str, Enum):
    """Types of negotiation in the A2A-T protocol."""
    UNSPECIFIED = "NEGOTIATION_TYPE_UNSPECIFIED"
    TARGET = "NEGOTIATION_TYPE_TARGET"
    FEASIBILITY = "NEGOTIATION_TYPE_FEASIBILITY"
    INFORMATION = "NEGOTIATION_TYPE_INFORMATION"


class NegotiationState(str, Enum):
    """Internal state of a negotiation session (not in proto, runtime only)."""
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"


# ---------------------------------------------------------------------------
# Data models (matching a2a_telecom.proto messages)
# ---------------------------------------------------------------------------

@dataclass
class TargetNegotiation:
    """Target/intent negotiation: clarifying and confirming task goals."""
    objective_confirmation: str = ""
    original_objective: str = ""
    objective_recognition: str = ""
    follow_up_information: str = ""


@dataclass
class FeasibilityNegotiation:
    """Feasibility negotiation: assessing whether a task can be executed."""
    feasibility_confirmation: str = ""
    task_information: str = ""
    constraints: str = ""
    output_format: str = ""


@dataclass
class InformationNegotiation:
    """Information negotiation: supplementary data exchange during execution."""
    information_supplement_request: str = ""
    required_information_items: list[str] = field(default_factory=list)
    output_format_specification: str = ""
    data_return_confirmation: str = ""
    data_request_rejection: str = ""
    reason_for_rejection: str = ""
    alternative_solution_proposal: str = ""


@dataclass
class Negotiation:
    """Envelope for all negotiation types."""
    negotiation_type: NegotiationType = NegotiationType.UNSPECIFIED
    target_negotiation: TargetNegotiation | None = None
    feasibility_negotiation: FeasibilityNegotiation | None = None
    information_negotiation: InformationNegotiation | None = None


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def serialize_negotiation(neg: Negotiation) -> dict[str, Any]:
    """Serialize a ``Negotiation`` to ProtoJSON dict.

    Only the active negotiation payload (matching negotiation_type) is
    included, following the proto oneof convention.
    """
    result = _serialize(neg)
    # Ensure only the relevant oneof field is present
    type_to_field = {
        "NEGOTIATION_TYPE_TARGET": "targetNegotiation",
        "NEGOTIATION_TYPE_FEASIBILITY": "feasibilityNegotiation",
        "NEGOTIATION_TYPE_INFORMATION": "informationNegotiation",
    }
    active_field = type_to_field.get(
        result.get("negotiationType", "")
    )
    for fld in ("targetNegotiation", "feasibilityNegotiation", "informationNegotiation"):
        if fld != active_field and fld in result:
            del result[fld]
    return result


# ---------------------------------------------------------------------------
# Deserialization
# ---------------------------------------------------------------------------

def _deserialize_target(data: dict[str, Any] | None) -> TargetNegotiation | None:
    if not data:
        return None
    return TargetNegotiation(
        objective_confirmation=data.get("objectiveConfirmation", ""),
        original_objective=data.get("originalObjective", ""),
        objective_recognition=data.get("objectiveRecognition", ""),
        follow_up_information=data.get("followUpInformation", ""),
    )


def _deserialize_feasibility(data: dict[str, Any] | None) -> FeasibilityNegotiation | None:
    if not data:
        return None
    return FeasibilityNegotiation(
        feasibility_confirmation=data.get("feasibilityConfirmation", ""),
        task_information=data.get("taskInformation", ""),
        constraints=data.get("constraints", ""),
        output_format=data.get("outputFormat", ""),
    )


def _deserialize_information(data: dict[str, Any] | None) -> InformationNegotiation | None:
    if not data:
        return None
    return InformationNegotiation(
        information_supplement_request=data.get("informationSupplementRequest", ""),
        required_information_items=data.get("requiredInformationItems", []),
        output_format_specification=data.get("outputFormatSpecification", ""),
        data_return_confirmation=data.get("dataReturnConfirmation", ""),
        data_request_rejection=data.get("dataRequestRejection", ""),
        reason_for_rejection=data.get("reasonForRejection", ""),
        alternative_solution_proposal=data.get("alternativeSolutionProposal", ""),
    )


def deserialize_negotiation(data: dict[str, Any]) -> Negotiation:
    """Deserialize a ProtoJSON dict into a ``Negotiation``."""
    return Negotiation(
        negotiation_type=_find_enum(
            NegotiationType, data.get("negotiationType", "")
        ),
        target_negotiation=_deserialize_target(
            data.get("targetNegotiation")
        ),
        feasibility_negotiation=_deserialize_feasibility(
            data.get("feasibilityNegotiation")
        ),
        information_negotiation=_deserialize_information(
            data.get("informationNegotiation")
        ),
    )


# ---------------------------------------------------------------------------
# Negotiation state machine
# ---------------------------------------------------------------------------

@dataclass
class NegotiationSession:
    """Tracks a multi-round negotiation session."""
    session_id: str = ""
    negotiation_type: NegotiationType = NegotiationType.UNSPECIFIED
    state: NegotiationState = NegotiationState.PENDING
    rounds: list[Negotiation] = field(default_factory=list)


class NegotiationManager:
    """Manages multi-round negotiation sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, NegotiationSession] = {}

    def start_negotiation(
        self,
        negotiation_type: NegotiationType,
        initial_data: Negotiation,
    ) -> str:
        """Start a new negotiation. Returns the session ID."""
        session_id = str(uuid.uuid4())
        session = NegotiationSession(
            session_id=session_id,
            negotiation_type=negotiation_type,
            state=NegotiationState.IN_PROGRESS,
            rounds=[initial_data],
        )
        self._sessions[session_id] = session
        return session_id

    def process_negotiation_response(
        self,
        session_id: str,
        response: Negotiation,
    ) -> None:
        """Process a response in an ongoing negotiation."""
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Negotiation session {session_id} not found")
        if session.state != NegotiationState.IN_PROGRESS:
            raise ValueError(
                f"Session {session_id} is {session.state.value}, not IN_PROGRESS"
            )
        session.rounds.append(response)

    def complete_negotiation(self, session_id: str) -> None:
        """Mark a negotiation as completed (agreement reached)."""
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Negotiation session {session_id} not found")
        session.state = NegotiationState.COMPLETED

    def reject_negotiation(self, session_id: str) -> None:
        """Mark a negotiation as rejected."""
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Negotiation session {session_id} not found")
        session.state = NegotiationState.REJECTED

    def get_negotiation_state(
        self, session_id: str,
    ) -> NegotiationState:
        """Query the state of a negotiation session."""
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Negotiation session {session_id} not found")
        return session.state

    def get_session(self, session_id: str) -> NegotiationSession | None:
        """Get a negotiation session by ID."""
        return self._sessions.get(session_id)

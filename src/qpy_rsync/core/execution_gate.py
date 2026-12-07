from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ExecutionGateState(StrEnum):
    NO_COMPARISON = "no_comparison"
    COMPARISON_OUTDATED = "comparison_outdated"
    SELECTION_READY = "selection_ready"
    VERIFYING = "verifying"
    VERIFIED = "verified"
    CONFIRMING = "confirming"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True, frozen=True)
class ExecutionGateView:
    state: ExecutionGateState
    can_compare: bool
    can_verify: bool
    can_confirm: bool
    can_execute: bool
    can_swap: bool
    message: str


class InvalidGateTransition(ValueError):
    pass


class ExecutionGate:
    """Pure state machine guarding verification, confirmation, and execution."""

    def __init__(self) -> None:
        self._state = ExecutionGateState.NO_COMPARISON
        self._before_confirmation = ExecutionGateState.SELECTION_READY
        self._verifying_from_confirmation = False
        self._verified_in_confirmation = False

    @property
    def state(self) -> ExecutionGateState:
        return self._state

    def comparison_ready(self, *, included: int) -> None:
        self._state = (
            ExecutionGateState.SELECTION_READY
            if included > 0
            else ExecutionGateState.NO_COMPARISON
        )

    def invalidate(self) -> None:
        self._state = ExecutionGateState.COMPARISON_OUTDATED

    def selection_changed(self, *, included: int) -> None:
        self.comparison_ready(included=included)

    def verification_started(self) -> None:
        # Verifying again after a successful verification is allowed, as is
        # verifying from inside the confirmation dialog (CONFIRMING).
        self._require_any(
            ExecutionGateState.SELECTION_READY,
            ExecutionGateState.VERIFIED,
            ExecutionGateState.CONFIRMING,
        )
        self._verifying_from_confirmation = (
            self._state is ExecutionGateState.CONFIRMING
        )
        self._state = ExecutionGateState.VERIFYING

    def verification_succeeded(self) -> None:
        self._require(ExecutionGateState.VERIFYING)
        if self._verifying_from_confirmation:
            self._verified_in_confirmation = True
            self._state = ExecutionGateState.CONFIRMING
        else:
            self._state = ExecutionGateState.VERIFIED
        self._verifying_from_confirmation = False

    def verification_failed(self) -> None:
        self._require(ExecutionGateState.VERIFYING)
        if self._verifying_from_confirmation:
            self._state = ExecutionGateState.CONFIRMING
            self._verifying_from_confirmation = False
        else:
            self._state = ExecutionGateState.SELECTION_READY

    def confirmation_opened(self) -> None:
        # Verification is optional; a selection is enough to review and sync.
        self._require_any(
            ExecutionGateState.SELECTION_READY,
            ExecutionGateState.VERIFIED,
        )
        self._before_confirmation = self._state
        self._verified_in_confirmation = False
        self._verifying_from_confirmation = False
        self._state = ExecutionGateState.CONFIRMING

    def confirmation_cancelled(self) -> None:
        self._require(ExecutionGateState.CONFIRMING)
        if getattr(self, "_verified_in_confirmation", False):
            self._state = ExecutionGateState.VERIFIED
        else:
            self._state = getattr(
                self, "_before_confirmation", ExecutionGateState.SELECTION_READY
            )
        self._verified_in_confirmation = False

    def execution_started(self) -> None:
        self._require(ExecutionGateState.CONFIRMING)
        self._state = ExecutionGateState.EXECUTING

    def execution_completed(self) -> None:
        self._require(ExecutionGateState.EXECUTING)
        self._state = ExecutionGateState.COMPLETED

    def execution_failed(self) -> None:
        self._require(ExecutionGateState.EXECUTING)
        self._state = ExecutionGateState.FAILED

    def execution_cancelled(self) -> None:
        self._require(ExecutionGateState.EXECUTING)
        self._state = ExecutionGateState.CANCELLED

    def view(self) -> ExecutionGateView:
        state = self._state
        messages = {
            ExecutionGateState.NO_COMPARISON: "Compare Source and Destination before synchronization.",
            ExecutionGateState.COMPARISON_OUTDATED: "Comparison is out of date. Compare again.",
            ExecutionGateState.SELECTION_READY: "Verify selected decisions before synchronization.",
            ExecutionGateState.VERIFYING: "Verifying selected decisions with a second dry run.",
            ExecutionGateState.VERIFIED: "Selected decisions are verified and ready for confirmation.",
            ExecutionGateState.CONFIRMING: "Review the confirmation summary before synchronization.",
            ExecutionGateState.EXECUTING: "Synchronization is running.",
            ExecutionGateState.COMPLETED: "Synchronization completed; compare again to refresh.",
            ExecutionGateState.FAILED: "Synchronization failed; review diagnostics before retrying.",
            ExecutionGateState.CANCELLED: "Synchronization was cancelled; compare again before retrying.",
        }
        return ExecutionGateView(
            state=state,
            can_compare=state not in {ExecutionGateState.VERIFYING, ExecutionGateState.EXECUTING},
            can_verify=state
            in {
                ExecutionGateState.SELECTION_READY,
                ExecutionGateState.VERIFIED,
                ExecutionGateState.CONFIRMING,
            },
            can_confirm=state is ExecutionGateState.VERIFIED,
            can_execute=state is ExecutionGateState.CONFIRMING,
            can_swap=state not in {ExecutionGateState.VERIFYING, ExecutionGateState.EXECUTING},
            message=messages[state],
        )

    def _require(self, expected: ExecutionGateState) -> None:
        self._require_any(expected)

    def _require_any(self, *expected: ExecutionGateState) -> None:
        if self._state not in expected:
            wanted = " or ".join(state.value for state in expected)
            raise InvalidGateTransition(
                f"Cannot transition from {self._state.value}; expected {wanted}."
            )

"""Domain exception hierarchy for Swanvik WhatsApp Receptionist."""


class ReceptionistError(Exception):
    """Base error for all receptionist domain failures."""


class InvalidSignatureError(ReceptionistError):
    """Raised when a Meta webhook signature fails HMAC verification."""


class UnauthorizedError(ReceptionistError):
    """Raised when an admin API key is missing or invalid."""


class WindowClosedError(ReceptionistError):
    """Raised when sending free-form text outside Meta's 24-hour window."""


class SchedulingError(ReceptionistError):
    """Raised when a requested appointment slot violates clinic rules."""


class ConfirmationError(ReceptionistError):
    """Raised when a confirmation token is missing, expired, or invalid."""


class ProviderError(ReceptionistError):
    """Raised when an upstream LLM provider call fails."""


class TransportError(ReceptionistError):
    """Raised when sending an outbound WhatsApp message fails."""

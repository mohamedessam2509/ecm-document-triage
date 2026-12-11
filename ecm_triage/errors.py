"""Exception types raised by ecm-triage."""


class TriageError(Exception):
    """Base class for every error this package raises deliberately."""


class ConfigError(TriageError):
    """The class configuration file is missing or malformed."""


class ExtractionError(TriageError):
    """The document could not be read or contained no extractable text."""


class ProviderError(TriageError):
    """The model provider rejected the request or returned unusable output."""

    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class SchemaError(TriageError):
    """The model returned JSON that does not match the agreed contract."""


class FixtureNotFound(TriageError):
    """Demo mode was asked for a document that has no recorded response."""

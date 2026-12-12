"""Everything that can go wrong when talking to Agnes. Messages are written for the user."""


class AgnesError(Exception):
    """A request to Agnes failed.

    code: the HTTP status, if Agnes answered.
    kind: "http" (Agnes said no), "network" (no usable answer) or "reply" (unreadable answer).
    """

    def __init__(self, message, code=None, kind="http"):
        super().__init__(message)
        self.code = code
        self.kind = kind


class ConfigError(AgnesError):
    """The API key is missing."""


class VideoFailed(AgnesError):
    """Agnes definitely will not produce this video, so waiting longer is pointless."""

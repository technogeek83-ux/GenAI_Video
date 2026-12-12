"""The studio's errors, in one place."""


class NotFound(Exception):
    pass


class Invalid(Exception):
    """The request is not acceptable. The message is safe to show the user."""


class Busy(Exception):
    """The same job is already queued or running."""


class Cancelled(Exception):
    """The user cancelled a job."""


class JobError(Exception):
    """A job failed. The message is written for the user."""

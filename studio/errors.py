"""The studio's errors, in one place."""


class NotFound(Exception):
    pass


class Invalid(Exception):
    """The request is not acceptable. The message is safe to show the user."""


class Busy(Exception):
    """The same job is already queued or running."""


class Stale(Exception):
    """The browser edited an older copy of the project: another window or the AI writer changed it since."""


class Cancelled(Exception):
    """The user cancelled a job."""


class JobError(Exception):
    """A job failed. The message is written for the user."""

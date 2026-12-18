"""Error taxonomy for background jobs.

* ``TransientError``  - worth retrying (timeouts, storage hiccups, injected faults); retried
  with exponential backoff until ``max_attempts``, then the job is ``dead``.
* ``PermanentError``  - retrying cannot help (corrupt / encrypted file, limits exceeded); the
  job fails immediately and the document is marked ``failed``.
* ``NotRetryable``    - raised by ``retry_failed`` when a document is not in a failed state.
"""
from __future__ import annotations


class JobError(Exception):
    permanent = False

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class TransientError(JobError):
    permanent = False


class PermanentError(JobError):
    permanent = True


class NotRetryable(Exception):
    """The document is not in a state that allows a manual retry."""

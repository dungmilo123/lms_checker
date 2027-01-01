class CheckError(Exception):
    """An expected failure.

    `code` identifies the failure: the same code twice in a row is notified once.
    `message` is shown to the owner, so it must never hold a secret, a sesskey
    or a URL with a CAS ticket.
    """

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class CredentialsRejected(CheckError):
    """CAS said in clear words that the username or password is wrong."""

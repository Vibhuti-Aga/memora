class ServiceError(Exception):
    """An expected failure with a public message safe for the client."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status

"""Exception hierarchy shared by all drivers."""


class ChatTCTError(Exception):
    """Base class for all errors raised by ChatTCT."""


class DeviceNotFound(ChatTCTError):
    """The requested instrument is not connected or not accessible."""


class DeviceError(ChatTCTError):
    """The instrument reported an error or answered unexpectedly."""


class ConfigError(ChatTCTError):
    """The configuration is invalid."""

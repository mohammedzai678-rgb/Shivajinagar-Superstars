"""Local Speech-to-Text (faster-whisper) and Text-to-Speech (Piper) modules.

All speech processing runs locally on the Base Station — zero audio is ever
transmitted to external cloud services.
"""


class SpeechUnavailable(RuntimeError):
    """Raised when optional local speech engine binaries/models are not installed."""


__all__ = ["SpeechUnavailable"]

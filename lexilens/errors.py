class LexiLensError(Exception):
    """Base error whose message is safe and useful to show in the UI."""


class DictionaryUnavailableError(LexiLensError):
    pass


class TranslationInputError(LexiLensError):
    pass


class DeepSeekError(LexiLensError):
    pass


class SecretStoreError(LexiLensError):
    pass


class OCRUnavailableError(LexiLensError):
    pass


class NeuralUnavailableError(LexiLensError):
    """The local neural translation model is missing or does not cover a pair."""


class NeuralTranslationError(LexiLensError):
    """The local neural model failed while translating."""

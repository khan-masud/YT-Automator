"""Exceptions with a meaning the pipeline acts on."""


class PipelineError(Exception):
    """Base class for expected pipeline failures."""


class ConfigError(PipelineError):
    """A setting is missing or invalid."""


class AIError(PipelineError):
    """Every configured Gemini model failed."""


class NoUniqueTopicError(PipelineError):
    """No topic was found that differs from the ones already published."""


class QualityError(PipelineError):
    """The content or the rendered video did not pass the quality gate."""


class YouTubeAuthError(PipelineError):
    """The YouTube credentials are missing, revoked or lack a permission."""


class UploadError(PipelineError):
    """The video could not be uploaded."""

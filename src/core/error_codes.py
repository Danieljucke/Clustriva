"""Stable codes for user-facing backend errors.

The English message stays in the API response (`error`), so existing clients keep working. The `code` lets the
interface show a translated explanation. Messages are matched by their fixed wording; details that vary (file names,
paths, hashes) are never used to choose text, and the UI never translates them.
"""
import re

CONFIRMATION = 'confirmation_mismatch'      # wrong or missing exact authorization phrase
INVALID = 'invalid_input'                   # a value the backend refuses to use
MISSING_DEPENDENCY = 'missing_dependency'   # a required external tool is not installed
CONFLICT = 'conflict'                       # the current state of a job, preview or output forbids the action
NOT_FOUND = 'not_found'                     # unknown job, preview or rule
OTHER = 'other'                             # not classified; the English message is shown as it is

# Ordered: the first matching rule wins.
_RULES = [
    (CONFIRMATION, re.compile(r'confirmation|phrase mismatch|must be exactly', re.I)),
    (MISSING_DEPENDENCY, re.compile(r'ffmpeg and ffprobe are required|ffprobe cannot|fpcalc', re.I)),
    (NOT_FOUND, re.compile(r'^unknown (job|preview|rule)', re.I)),
    (CONFLICT, re.compile(r'exists or overlaps|appeared during|no longer|cannot be used|cannot be cancelled|'
                          r'changed after the preview|changed since the preview|already ran|preview expired|'
                          r'rule is revoked|belongs to a different rule|operations changed|is no longer running', re.I)),
    (INVALID, re.compile(r'^invalid|must be between|must be an absolute|absolute path|expected a|choose (an|2)|'
                         r'enter absolute|too long|unknown configuration|unknown sort|request too large|'
                         r'only a completed|not a duplicate|not an audio|not an image|not a duplicate scan|'
                         r'source must|destination must|unsafe output|repeated input|video parts', re.I)),
]


def classify(message: str) -> str:
    """The stable code for an English backend message. Unknown messages get OTHER."""
    text = str(message or '').strip()
    for code, pattern in _RULES:
        if pattern.search(text):
            return code
    return OTHER

FORM_ENGINE_VERSION = "1.0"

#: Path segments under /forms that are routes, not form keys.
RESERVED_FORM_KEYS = frozenset({"spec", "files", "me", "inbox", "mine", "samples"})
FORM_KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,99}$"

#: Pillow format -> the content type stored and served for an uploaded image.
IMAGE_CONTENT_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}

#: Documents a `file` field accepts besides images, by the bytes they start with.
DOCUMENT_SIGNATURES = {
    b"%PDF-": "application/pdf",
}

#: UI components whose value is one or more uploaded files.
FILE_COMPONENTS = frozenset({"image", "file"})

#: UI components whose value is the id of another instance (a linked record).
REFERENCE_COMPONENTS = frozenset({"reference"})

#: How far up the parent chain a sub-record's visibility is inherited.
MAX_PARENT_DEPTH = 5

DEFAULT_STATES = ("draft", "submitted")
SUBMIT_ACTION = "submit"

#: Casdoor roles (case-insensitive) and the permission that let a user author forms
#: for their organisation. Casdoor administrators (`isAdmin`, role `admin`) always can.
DESIGNER_ROLES = frozenset({"form-designer", "form_designer", "designer"})
DESIGN_PERMISSION = "forms:design"

#: Casdoor organisations whose administrators manage every organisation's forms.
GLOBAL_ORGANIZATIONS = frozenset({"built-in"})

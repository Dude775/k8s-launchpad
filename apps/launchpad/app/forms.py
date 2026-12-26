"""
ServiceForm — WTForms validation schema for the onboard form (CAT-02, CAT-03).

Field set and rules are locked by D-01/D-02; every error message is
character-for-character the UI-SPEC Copywriting Contract copy — locked
strings, not placeholders. Uniqueness of `name` is deliberately NOT a form
validator: the MongoDB unique index is the enforcement boundary and
catalog.register_service() translates the race-safe DuplicateKeyError into
its own locked copy (RESEARCH Pattern 4).

repo_url is scheme-restricted to http(s) explicitly (RESEARCH Pitfall 5,
T-09-01): URL(require_tld=True) alone validates shape, not scheme, so a
javascript:/ftp: URI must additionally fail the ^https?:// Regexp below.

image is optional ("register to deploy"): when set, it must be a tagged image
in the kind local registry (localhost:5001) - the only registry the cluster
pulls from. A service with an image gets a generated ArgoCD Application on
its detail page (app/gitops.py). Because that Application names Kubernetes
objects after the service, a service with an image must also have a
deployable name: a valid DNS-1123 label that is not already used by the
platform (gitops.is_deployable_name).
"""

import re

from flask_wtf import FlaskForm
from wtforms import SelectField, StringField, TextAreaField, URLField
from wtforms.validators import URL, DataRequired, Length, Optional, Regexp, ValidationError

from app import gitops

NAME_PATTERN = re.compile(r"^[a-z0-9-]{2,40}$")
HTTP_SCHEME_PATTERN = re.compile(r"^https?://")

# Locked UI-SPEC Copywriting Contract strings.
REQUIRED_MESSAGE = "This field is required."
NAME_FORMAT_MESSAGE = "Use lowercase letters, numbers, and hyphens only (2–40 characters)."
URL_MESSAGE = "Enter a valid http:// or https:// URL."
OWNER_REQUIRED_MESSAGE = "Owner is required."
IMAGE_FORMAT_MESSAGE = (
    "Use an image from the local registry with a tag, "
    "e.g. localhost:5001/my-service:v1 (lowercase repository name)."
)
IMAGE_NAME_MESSAGE = (
    "This service name can't be deployed: it is used by the platform, or it "
    "starts or ends with a hyphen. Choose another name, or leave Image empty."
)


def _strip(value):
    """Trim surrounding whitespace from a pasted image reference."""
    return value.strip() if isinstance(value, str) else value


class ServiceForm(FlaskForm):
    """Onboard-form schema; fields in D-01 display order."""

    name = StringField(
        "Service Name",
        validators=[
            DataRequired(message=REQUIRED_MESSAGE),
            Regexp(NAME_PATTERN, message=NAME_FORMAT_MESSAGE),
        ],
    )
    repo_url = URLField(
        "Repository URL",
        validators=[
            DataRequired(message=REQUIRED_MESSAGE),
            Regexp(HTTP_SCHEME_PATTERN, message=URL_MESSAGE),
            URL(require_tld=True, message=URL_MESSAGE),
        ],
    )
    owner = StringField(
        "Owner",
        validators=[
            DataRequired(message=OWNER_REQUIRED_MESSAGE),
            Length(max=100),
        ],
    )
    description = TextAreaField("Description")  # optional — no validators
    environment = SelectField(
        "Environment",
        choices=[("dev", "dev"), ("staging", "staging"), ("prod", "prod")],
        default="dev",
        validators=[DataRequired(message=REQUIRED_MESSAGE)],
    )
    image = StringField(
        "Image",
        filters=[_strip],
        validators=[
            Optional(),  # empty = catalog-only registration, no Application
            Regexp(gitops.IMAGE_PATTERN, message=IMAGE_FORMAT_MESSAGE),
        ],
    )

    def validate_image(self, field):
        """Inline WTForms validator - only runs when an image was entered
        (Optional() stops the chain for an empty field)."""
        if not gitops.is_deployable_name(self.name.data):
            raise ValidationError(IMAGE_NAME_MESSAGE)

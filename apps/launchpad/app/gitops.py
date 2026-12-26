"""
GitOps helper: build an ArgoCD Application for a registered service.

Pure functions only - no Flask, no MongoDB, no Kubernetes client. Launchpad
never writes to the cluster: it renders the Application as YAML and the
developer applies it with kubectl. RBAC stays read-only (charts/launchpad
rbac.yaml is untouched).

The Application deploys charts/service-template from the repo's main branch
into the `default` namespace, passing the service name and image as Helm
parameters, with automated sync (prune + selfHeal).

Validation is repeated here (not only in ServiceForm) so a record written
before the image field existed, or edited by hand in MongoDB, can never
produce a manifest with an unexpected image or an invalid object name.
"""

import re

import yaml

REPO_URL = "https://github.com/Dude775/k8s-launchpad"
CHART_PATH = "charts/service-template"
TARGET_REVISION = "main"
ARGOCD_NAMESPACE = "argocd"
DESTINATION_SERVER = "https://kubernetes.default.svc"
DESTINATION_NAMESPACE = "default"

# Only images from the kind local registry, always with an explicit tag.
IMAGE_PATTERN = re.compile(r"^localhost:5001/[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+$")

# Kubernetes object names (DNS-1123 label): start and end alphanumeric.
# ServiceForm's NAME_PATTERN allows a leading/trailing hyphen, which
# Kubernetes rejects - so deployable names are checked against this too.
DNS_LABEL_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

# Names already used by the platform in the `default` namespace (Deployments,
# Services) or by the ArgoCD Applications in infra/argocd/. An Application for
# one of these would take over a platform object, and with prune + selfHeal
# ArgoCD would keep fighting over it.
RESERVED_NAMES = frozenset(
    {
        "field-guide-api",
        "field-guide-api-mongodb",
        "launchpad",
        "launchpad-mongodb",
        "kubernetes",
    }
)


def is_valid_image(image) -> bool:
    """True when `image` is a localhost:5001/<repo>:<tag> reference."""
    return isinstance(image, str) and IMAGE_PATTERN.fullmatch(image) is not None


def is_deployable_name(name) -> bool:
    """True when `name` is a valid Kubernetes object name and not reserved."""
    return (
        isinstance(name, str)
        and DNS_LABEL_PATTERN.fullmatch(name) is not None
        and name not in RESERVED_NAMES
    )


def build_application(name: str, image: str) -> dict:
    """Build the ArgoCD Application dict for one service.

    Raises ValueError for an invalid image or a non-deployable name.
    Every Helm parameter uses forceString so a tag like "1.0" stays a string.
    """
    if not is_deployable_name(name):
        raise ValueError("service name cannot be deployed")
    if not is_valid_image(image):
        raise ValueError("image must be localhost:5001/<repo>:<tag>")

    # The regex forbids "/" in the tag, so the last ":" splits repo from tag
    # (the registry host's own ":5001" stays in the repository part).
    repository, tag = image.rsplit(":", 1)

    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {
            "name": name,
            "namespace": ARGOCD_NAMESPACE,
            "labels": {"app.kubernetes.io/part-of": "k8s-launchpad"},
        },
        "spec": {
            "project": "default",
            "source": {
                "repoURL": REPO_URL,
                "targetRevision": TARGET_REVISION,
                "path": CHART_PATH,
                "helm": {
                    "releaseName": name,
                    "parameters": [
                        {"name": "name", "value": name, "forceString": True},
                        {"name": "image.repository", "value": repository, "forceString": True},
                        {"name": "image.tag", "value": tag, "forceString": True},
                    ],
                },
            },
            "destination": {
                "server": DESTINATION_SERVER,
                "namespace": DESTINATION_NAMESPACE,
            },
            "syncPolicy": {"automated": {"prune": True, "selfHeal": True}},
        },
    }


def render_application_yaml(application: dict) -> str:
    """Render an Application dict as YAML, keeping the manifest's key order."""
    return yaml.safe_dump(application, sort_keys=False, default_flow_style=False)


def application_yaml_for(service) -> str | None:
    """YAML for a stored service document, or None when it has no usable image.

    Never raises - old records without an image, or with a name/image that
    fails validation, simply have no Application.
    """
    if not service or not service.get("image"):
        return None
    try:
        return render_application_yaml(build_application(service.get("name"), service["image"]))
    except ValueError:
        return None

"""
app/gitops.py tests - the pure ArgoCD Application builder ("register to deploy").

No Flask app, no MongoDB, no cluster: gitops.py is pure functions, so these
tests call it directly. The YAML is parsed back with yaml.safe_load so the
assertions check structure, not string formatting.
"""

import pytest
import yaml

from app import gitops

NAME = "demo-svc"
IMAGE = "localhost:5001/demo-svc:v1"


def _params(app_dict):
    """Helm parameters as {name: value}."""
    return {p["name"]: p["value"] for p in app_dict["spec"]["source"]["helm"]["parameters"]}


# --- image validation --------------------------------------------------------


@pytest.mark.parametrize(
    "image",
    [
        "localhost:5001/demo:v1",
        "localhost:5001/demo-svc:1.0.0",
        "localhost:5001/team/api:latest",
        "localhost:5001/a.b_c/d-e:V1_rc.2",
        "localhost:5001/0demo:dev",
    ],
)
def test_is_valid_image_accepts_local_registry_images(image):
    assert gitops.is_valid_image(image) is True


@pytest.mark.parametrize(
    "image",
    [
        "",
        "nginx:1.27",  # Docker Hub
        "docker.io/library/nginx:1.27",
        "ghcr.io/org/app:v1",
        "localhost:5000/demo:v1",  # wrong port
        "127.0.0.1:5001/demo:v1",  # must be the localhost:5001 mirror name
        "localhost:5001/demo",  # no tag
        "localhost:5001/demo:",  # empty tag
        "localhost:5001/Demo:v1",  # uppercase repository
        "localhost:5001/-demo:v1",  # repository must start alphanumeric
        "localhost:5001/demo@sha256:abc",  # digests not supported
        "localhost:5001/demo:v1 && rm -rf /",
        "localhost:5001/demo:v1\n",  # trailing newline must not slip through
        None,
        42,
    ],
)
def test_is_valid_image_rejects_everything_else(image):
    assert gitops.is_valid_image(image) is False


# --- name validation ---------------------------------------------------------


@pytest.mark.parametrize("name", ["ab", "demo-svc", "svc1", "a" * 40])
def test_is_deployable_name_accepts_dns_labels(name):
    assert gitops.is_deployable_name(name) is True


@pytest.mark.parametrize("name", ["-demo", "demo-", "Demo", "demo_svc", "", None, 7, "a" * 64])
def test_is_deployable_name_rejects_invalid_kubernetes_names(name):
    assert gitops.is_deployable_name(name) is False


@pytest.mark.parametrize("name", sorted(gitops.RESERVED_NAMES))
def test_is_deployable_name_rejects_platform_names(name):
    assert gitops.is_deployable_name(name) is False


# --- build_application -------------------------------------------------------


def test_build_application_shape():
    app_dict = gitops.build_application(NAME, IMAGE)

    assert app_dict["apiVersion"] == "argoproj.io/v1alpha1"
    assert app_dict["kind"] == "Application"
    assert app_dict["metadata"]["name"] == NAME
    assert app_dict["metadata"]["namespace"] == "argocd"

    spec = app_dict["spec"]
    assert spec["project"] == "default"
    assert spec["source"]["repoURL"] == "https://github.com/Dude775/k8s-launchpad"
    assert spec["source"]["path"] == "charts/service-template"
    assert spec["source"]["targetRevision"] == "main"
    assert spec["source"]["helm"]["releaseName"] == NAME
    assert spec["destination"] == {
        "server": "https://kubernetes.default.svc",
        "namespace": "default",
    }
    assert spec["syncPolicy"] == {"automated": {"prune": True, "selfHeal": True}}


def test_build_application_splits_image_into_helm_parameters():
    params = _params(gitops.build_application(NAME, "localhost:5001/team/api:2.1"))

    assert params == {
        "name": NAME,
        "image.repository": "localhost:5001/team/api",  # registry port stays in the repo
        "image.tag": "2.1",
    }


def test_build_application_forces_string_helm_parameters():
    """A numeric-looking tag like 1.0 must reach Helm as a string."""
    helm = gitops.build_application(NAME, "localhost:5001/demo:1.0")["spec"]["source"]["helm"]
    assert all(p["forceString"] is True for p in helm["parameters"])


def test_build_application_rejects_invalid_image():
    with pytest.raises(ValueError):
        gitops.build_application(NAME, "nginx:latest")


@pytest.mark.parametrize("name", ["launchpad", "-bad"])
def test_build_application_rejects_non_deployable_name(name):
    with pytest.raises(ValueError):
        gitops.build_application(name, IMAGE)


def test_build_application_returns_a_fresh_dict_each_call():
    first = gitops.build_application(NAME, IMAGE)
    first["spec"]["syncPolicy"]["automated"]["prune"] = False
    assert gitops.build_application(NAME, IMAGE)["spec"]["syncPolicy"]["automated"]["prune"] is True


# --- YAML rendering ----------------------------------------------------------


def test_render_application_yaml_round_trips():
    app_dict = gitops.build_application(NAME, IMAGE)
    rendered = gitops.render_application_yaml(app_dict)

    assert yaml.safe_load(rendered) == app_dict


def test_render_application_yaml_keeps_manifest_key_order():
    rendered = gitops.render_application_yaml(gitops.build_application(NAME, IMAGE))
    assert rendered.startswith("apiVersion: argoproj.io/v1alpha1\nkind: Application\n")


def test_render_application_yaml_keeps_numeric_tag_a_string():
    rendered = gitops.render_application_yaml(
        gitops.build_application(NAME, "localhost:5001/demo:1.0")
    )
    assert _params(yaml.safe_load(rendered))["image.tag"] == "1.0"


# --- application_yaml_for (stored service documents) ------------------------


def test_application_yaml_for_service_with_image():
    rendered = gitops.application_yaml_for({"name": NAME, "image": IMAGE, "owner": "team-a"})
    assert yaml.safe_load(rendered) == gitops.build_application(NAME, IMAGE)


@pytest.mark.parametrize(
    "service",
    [
        None,
        {},
        {"name": NAME},  # record from before the image field existed
        {"name": NAME, "image": ""},
        {"name": NAME, "image": None},
    ],
)
def test_application_yaml_for_service_without_image_is_none(service):
    assert gitops.application_yaml_for(service) is None


@pytest.mark.parametrize(
    "service",
    [
        {"name": NAME, "image": "docker.io/nginx:1"},  # hand-edited bad image
        {"name": "launchpad", "image": IMAGE},  # reserved name
        {"name": "-bad", "image": IMAGE},  # invalid Kubernetes name
        {"image": IMAGE},  # no name at all
    ],
)
def test_application_yaml_for_invalid_record_is_none_not_an_error(service):
    assert gitops.application_yaml_for(service) is None

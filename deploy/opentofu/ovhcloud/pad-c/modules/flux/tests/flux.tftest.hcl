mock_provider "helm" {}
mock_provider "kubernetes" {}

variables {
  git_url        = "https://example.test/repo.git"
  git_branch     = "main"
  eso_okms_token = "test"
  kustomizations = [
    { name = "infra", path = "deploy/gitops/clusters/ovhcloud/dev/infra", wait = true },
    { name = "apps", path = "deploy/gitops/clusters/ovhcloud/dev/apps", depends_on = ["infra"] },
  ]
}

run "list_reaches_the_chart" {
  command = plan

  assert {
    condition     = yamldecode(helm_release.kustomizations.values[0]).kustomizations[1].name == "apps"
    error_message = "The second Kustomization must be apps."
  }

  assert {
    condition     = yamldecode(helm_release.kustomizations.values[0]).kustomizations[1].depends_on == ["infra"]
    error_message = "apps must depend on infra."
  }

  assert {
    condition     = yamldecode(helm_release.sync.values[0]).kustomization == null
    error_message = "flux2-sync must make no Kustomization of its own."
  }
}

run "source_controller_has_writable_tuf_root" {
  command = plan

  assert {
    condition     = contains(yamldecode(helm_release.flux.values[0]).sourceController.extraEnv, { name = "TUF_ROOT", value = "/tmp/.sigstore" })
    error_message = "source-controller needs TUF_ROOT on its writable /tmp for cosign keyless verification."
  }
}

run "token_lands_in_external_secrets" {
  command = plan

  assert {
    condition     = kubernetes_secret_v1.eso_okms_token.metadata[0].name == "ovh-okms-token"
    error_message = "The token Secret must be named ovh-okms-token."
  }

  assert {
    condition     = kubernetes_secret_v1.eso_okms_token.metadata[0].namespace == "external-secrets"
    error_message = "The token Secret must live in external-secrets."
  }

  assert {
    condition     = nonsensitive(keys(kubernetes_secret_v1.eso_okms_token.data)) == tolist(["token"])
    error_message = "The token Secret must hold only the key token."
  }
}

run "path_must_be_in_a_leaf" {
  command = plan

  variables {
    kustomizations = [
      { name = "infra", path = "deploy/gitops/platform/base" },
    ]
  }

  expect_failures = [var.kustomizations]
}

run "depends_on_must_exist" {
  command = plan

  variables {
    kustomizations = [
      { name = "apps", path = "deploy/gitops/clusters/ovhcloud/dev/apps", depends_on = ["nope"] },
    ]
  }

  expect_failures = [var.kustomizations]
}

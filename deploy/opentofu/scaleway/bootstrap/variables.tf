variable "project_id" {
  description = "ID of the Scaleway Project, set as TF_VAR_project_id from SCW_DEFAULT_PROJECT_ID."
  type        = string
}

variable "tofu_access_key" {
  description = "Access key of the IAM application that runs tofu, set as TF_VAR_tofu_access_key from SCW_ACCESS_KEY."
  type        = string
}

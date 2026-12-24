# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project, set as TF_VAR_service_name by the spike recipe."
  type        = string
}

variable "storage_region" {
  description = "Object Storage region in upper case, such as GRA."
  type        = string
  default     = "GRA"
}

variable "reader_access" {
  description = "Object patterns and list prefixes per reader. The default matches no object, until the spike knows its tables."
  type = map(object({
    objects       = list(string)
    list_prefixes = list(string)
  }))
  default = {
    default = {
      objects       = ["unset/*"]
      list_prefixes = ["unset/"]
    }
    hash = {
      objects       = ["unset/*"]
      list_prefixes = ["unset/"]
    }
  }
}

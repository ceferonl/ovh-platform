data "azurerm_resource_group" "test" {
  name = var.resource_group_name
}

# A budget needs a start date on the first day of a month, and the date must not move on later runs.
resource "time_static" "budget_start" {}

resource "azurerm_consumption_budget_resource_group" "test" {
  name              = "${var.resource_group_name}-monthly"
  resource_group_id = data.azurerm_resource_group.test.id
  amount            = var.budget_amount
  time_grain        = "Monthly"

  time_period {
    start_date = formatdate("YYYY-MM-01'T'00:00:00'Z'", time_static.budget_start.rfc3339)
  }

  notification {
    enabled        = true
    threshold      = 50
    operator       = "GreaterThan"
    threshold_type = "Actual"
    contact_emails = [var.budget_contact_email]
  }

  notification {
    enabled        = true
    threshold      = 90
    operator       = "GreaterThan"
    threshold_type = "Actual"
    contact_emails = [var.budget_contact_email]
  }

  notification {
    enabled        = true
    threshold      = 100
    operator       = "GreaterThan"
    threshold_type = "Forecasted"
    contact_emails = [var.budget_contact_email]
  }
}

// ---- Humans (web app) ----

// Users see accounts on their own desk.
@id("view_own_desk")
permit (principal, action == Bank::Action::"ViewAccount", resource)
when { principal.desk == resource.desk };

// Approvers may approve payments from accounts on their desk...
@id("approver_on_desk")
permit (principal, action == Bank::Action::"ApprovePayment", resource)
when { principal.role == "approver" && principal.desk == resource.desk };

// ...but never from an account they own (separation of duties).
@id("no_self_approval")
forbid (principal, action == Bank::Action::"ApprovePayment", resource)
when { resource.owner == principal.name };

// ---- Agents (tool gateway) ----

// Payments agents may call the payment tools, but only on accounts owned by
// the human they act for (delegation, not impersonation).
@id("agent_acts_for_owner")
permit (
    principal in Bank::AgentGroup::"payments",
    action in [Bank::Action::"GetBalance", Bank::Action::"CheckApproval", Bank::Action::"SendPayment"],
    resource
)
when { resource.owner == context.onBehalfOf };

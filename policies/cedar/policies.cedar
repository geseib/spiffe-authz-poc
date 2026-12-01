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
// Required conditions live in the permits, so a missing or stale fact
// ("unknown") means no permit matches: deny. The forbids only name the reason.

// Read tools: only on accounts owned by the person the agent acts for, while
// that person is active and their session is live, inside the task's account,
// and while the owner's standing authorization of this agent holds (SpiceDB).
@id("agent_reads_for_owner")
permit (
    principal in Bank::AgentGroup::"payments",
    action in [Bank::Action::"GetBalance", Bank::Action::"CheckApproval"],
    resource
)
when {
    resource.owner == context.onBehalfOf &&
    context.subject.status == "active" && context.subject.session == "active" &&
    context.delegation.account == context.account &&
    context.ownerAuthorized
};

// Payments: as above, and within the task the person delegated
// (same creditor, amount no more than the delegated maximum).
@id("agent_pays_within_delegation")
permit (principal in Bank::AgentGroup::"payments", action == Bank::Action::"SendPayment", resource)
when {
    resource.owner == context.onBehalfOf &&
    context.subject.status == "active" && context.subject.session == "active" &&
    context.delegation.account == context.account &&
    context.payee == context.delegation.creditor &&
    context.amount <= context.delegation.max &&
    context.ownerAuthorized
};

// Named reasons for the audit log (the permits already fail without these).
@id("revoked_session")
forbid (principal, action in [Bank::Action::"GetBalance", Bank::Action::"CheckApproval", Bank::Action::"SendPayment"], resource)
when { context.subject.session == "revoked" };

@id("agent_authorization_withdrawn")
forbid (principal, action in [Bank::Action::"GetBalance", Bank::Action::"CheckApproval", Bank::Action::"SendPayment"], resource)
when { !context.ownerAuthorized };

@id("leaver")
forbid (principal, action in [Bank::Action::"GetBalance", Bank::Action::"CheckApproval", Bank::Action::"SendPayment"], resource)
when { context.subject.status == "leaver" };

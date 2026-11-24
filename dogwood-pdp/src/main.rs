//! dogwood-pdp: a long-running decision process for the tool gateway.
//!
//! Usage: dogwood-pdp <policy.dw> <schema.cedarschema>
//!
//! Reads one JSON object per line on stdin, writes one JSON object per line on
//! stdout. Every line is an event; Dogwood folds it into per-agent history.
//!
//!   {"ts": 1732460000, "action": "SendPayment", "kind": "request",
//!    "agent": "spiffe://aws.poc.internal/ns/bank/sa/payments-agent",
//!    "requestId": "r1", "input": {...}, "gateway": {...}}
//!   -> {"decision": "Allow", "rules": [1], "errors": []}
//!
//!   {"ts": ..., "action": "CheckApproval", "kind": "response", ..., "output": {...}}
//!   -> {"recorded": true}
//!
//! The process holds history in memory only. Production use would embed the
//! Dogwood Local Engine (durable log + snapshots) instead; see the README.

use std::io::{self, BufRead, Write};

use dogwood_language::{
    Authorizer, Decision, Event, LoweredPolicySet, PolicySchema, ServiceSchema, Validator, Value,
};
use serde_json::{Map, Value as Json, json};

const NAMESPACE: &str = "Bank";
const GATEWAY: &str = "Bank::Gateway::\"tool-gateway\"";

fn to_value(j: &Json) -> Option<Value> {
    match j {
        Json::Bool(b) => Some(Value::Bool(*b)),
        Json::Number(n) => n.as_i64().map(Value::Int),
        Json::String(s) => Some(Value::String(s.clone())),
        _ => None,
    }
}

fn build_event(msg: &Map<String, Json>) -> Result<Event, String> {
    let action = msg.get("action").and_then(Json::as_str).ok_or("missing action")?;
    let kind = msg.get("kind").and_then(Json::as_str).ok_or("missing kind")?;
    let ts = msg.get("ts").and_then(Json::as_i64).ok_or("missing ts")?;
    let agent = msg.get("agent").and_then(Json::as_str).ok_or("missing agent")?;
    if agent.contains('"') || agent.contains('\\') {
        return Err("invalid agent id".into());
    }
    let principal = format!("{NAMESPACE}::Agent::\"{agent}\"");

    let mut b = Event::builder(&format!("{NAMESPACE}::Action::{action}"), kind)
        .timestamp(ts)
        .principal(&principal)
        .resource(GATEWAY);

    if let Some(rid) = msg.get("requestId").and_then(Json::as_str) {
        b = b.logged_field("requestId", Value::String(rid.to_string()));
    }
    // Tool arguments: logged (for later temporal matching) and, on requests,
    // visible to the policy as context.input.*
    if let Some(Json::Object(input)) = msg.get("input") {
        for (k, v) in input {
            let val = to_value(v).ok_or_else(|| format!("unsupported input value for {k}"))?;
            b = b.field("input", k, val.clone());
            if kind == "request" {
                b = b.request_context("input", k, val);
            }
        }
    }
    // Tool results, on response events only.
    if let Some(Json::Object(output)) = msg.get("output") {
        for (k, v) in output {
            let val = to_value(v).ok_or_else(|| format!("unsupported output value for {k}"))?;
            b = b.field("output", k, val);
        }
    }
    // Values computed by the gateway itself (never by the agent).
    if let Some(Json::Object(gw)) = msg.get("gateway") {
        for (k, v) in gw {
            let val = to_value(v).ok_or_else(|| format!("unsupported gateway value for {k}"))?;
            b = b.request_context("gateway", k, val);
        }
    }
    Ok(b.build())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 3 {
        eprintln!("usage: dogwood-pdp <policy.dw> <schema.cedarschema>");
        std::process::exit(2);
    }
    let policy_src = std::fs::read_to_string(&args[1]).expect("read policy");
    let schema_src = std::fs::read_to_string(&args[2]).expect("read schema");

    let service = ServiceSchema::defaults();
    let policy_schema = PolicySchema::from_cedarschema_str(&schema_src).expect("parse schema");
    let policies = LoweredPolicySet::from_str(&policy_src, &service, &policy_schema)
        .unwrap_or_else(|e| panic!("lower policy: {e:?}"));
    let report = Validator::new().validate(&policies);
    if !report.validation_passed() {
        eprintln!("policy failed validation: {report:?}");
        std::process::exit(1);
    }
    let mut authorizer = Authorizer::new(policies);
    eprintln!("dogwood-pdp ready");

    let stdin = io::stdin();
    let mut out = io::stdout().lock();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let reply = match serde_json::from_str::<Json>(&line) {
            Ok(Json::Object(msg)) => match build_event(&msg) {
                // Anything we can't turn into an event fails closed.
                Err(e) => json!({"decision": "Deny", "rules": [], "errors": [e]}),
                Ok(event) => match authorizer.submit(&event) {
                    Err(rej) => json!({"decision": "Deny", "rules": [], "errors": [rej.to_string()], "rejected": true}),
                    Ok(None) => json!({"recorded": true}),
                    Ok(Some(resp)) => {
                        let rules: Vec<usize> =
                            resp.diagnostics().reason().map(|r| r.rule_index).collect();
                        let errors: Vec<&str> = resp.diagnostics().errors().collect();
                        let decision = match resp.decision() {
                            Decision::Allow => "Allow",
                            Decision::Deny => "Deny",
                        };
                        json!({"decision": decision, "rules": rules, "errors": errors})
                    }
                },
            },
            _ => json!({"decision": "Deny", "rules": [], "errors": ["bad json"]}),
        };
        writeln!(out, "{reply}").ok();
        out.flush().ok();
    }
}

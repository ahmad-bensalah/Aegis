# Incident Response Runbook

## Severity levels

| Level | Meaning | Response |
|---|---|---|
| SEV1 | Production down or data at risk for many customers | Page the on-call engineer within 5 minutes |
| SEV2 | Major feature degraded, workaround exists | Respond within 30 minutes |
| SEV3 | Minor issue, single customer | Respond next business day |

## During a SEV1

1. The on-call engineer becomes incident commander until relieved.
2. Open an incident channel and post status updates every 30 minutes.
3. Customer-facing status page updates are written by the support lead.

## After the incident

A written postmortem is due within 5 business days for every SEV1 and SEV2 incident.
Postmortems are blameless and list follow-up actions with owners and dates.

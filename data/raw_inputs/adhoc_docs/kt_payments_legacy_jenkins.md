---
doc_id: DOC-KT-001
linked_jd: JD-BE-SR
linked_employee: EMP-1001
author_role: Senior Buddy
created_date: 2026-04-03
---

# Knowledge Transfer: Legacy Payment Deployment & Finance Ops Reconciliation

## Jenkins Rollback Lock File Quirk

The legacy payment deployment pipeline in Jenkins has a persistent file-lock behavior at `/var/lock/pay_deploy.lock`. When a rollback job is triggered, this lock file must be manually released if the Jenkins process crashes during a deployment rollback.

**Recovery Procedure:**
1. SSH to Jenkins agent (payments-ci-prod-1.acmecorp.internal)
2. Check lock file: `ls -la /var/lock/pay_deploy.lock`
3. If stale (>2 hours old): `rm /var/lock/pay_deploy.lock`
4. Re-trigger Jenkins "Payments Gateway Rollback" job
5. Monitor build logs for "Lock acquired successfully" message

## Tuesday Finance Ops Settlement CSV

Every Tuesday at 11:00 AM IST, Finance Ops publishes a settlement reconciliation digest with four columns:

| Column | Meaning | Example |
|--------|---------|---------|
| txn_id | Unique transaction reference | PAY-2026-001234 |
| utr_ref | UTR (bank reference) | 2026040601001 |
| settlement_amt_inr | INR amount settled | 15299.50 |
| status | Settlement state | "cleared" or "pending" |

Download from internal Confluence: [Finance Ops Settlement Digest (Tuesday 11:00 AM)](https://internal.acmecorp.example/confluence/spaces/FIN/pages/settlement-digest)

## Kafka Poison-Pill DLQ Replay

If a payment message triggers a failure in the payment-settlement-service, it lands in the Kafka DLQ topic `payments-settlement-dlq`.

**Replay Steps:**
1. Inspect the poison-pill message: `kafka-console-consumer --topic payments-settlement-dlq --from-beginning | head -1`
2. Fix the message schema/value in a temporary editor
3. Run replay script: `python /opt/acmecorp/replay_dlq.py --topic payments-settlement --dry-run`
4. Validate output against Tuesday CSV settlement amounts
5. Execute replay: `python /opt/acmecorp/replay_dlq.py --topic payments-settlement --execute`
6. Monitor settlement status updates in Finance Ops CSV next Tuesday

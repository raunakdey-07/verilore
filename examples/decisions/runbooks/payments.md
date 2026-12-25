---
status: approved
---

# Payments runbook

- A failed payment is retried 3 times, 10 minutes apart.
- Never retry a payment that the bank declined.
- Page the on-call engineer when the payment queue holds more than 500 jobs.

---
status: approved
---
# Systems
- Orders are stored in PostgreSQL 17.
- Sessions live in Redis and expire after 12 hours.
- Logs are kept for 14 days, and audit logs for a year.
- Secrets come from Vault. Never put one in an environment file.
- Internal calls time out after 2 seconds and are tried again twice.
- Nightly jobs start at 02:00 UTC.

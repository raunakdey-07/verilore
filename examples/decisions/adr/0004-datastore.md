# 4. Use PostgreSQL for orders

## Status

Accepted

## Decision

- Orders are stored in PostgreSQL 16.
- A request to the orders database times out after 30 seconds.
- Never use "SELECT *" in application code.

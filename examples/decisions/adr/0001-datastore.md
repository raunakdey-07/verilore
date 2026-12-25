# 1. Use MySQL for orders

## Status

Superseded by [4. Use PostgreSQL for orders](0004-datastore.md)

## Decision

- Orders are stored in MySQL 8.
- A request to the orders database times out after 5 seconds.

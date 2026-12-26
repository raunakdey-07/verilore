---
status: approved
---
# Deploying
- Production deploys go out Monday to Thursday, before 16:00.
- Every deploy needs one review and a green build.
- Roll back first and investigate afterwards.
- Migrations run before the new code and must work with the old code.
- Feature flags are removed within 30 days of a full rollout.

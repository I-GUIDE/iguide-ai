---
name: example-skill
description: Use when verifying native skill loading in the I-GUIDE agent runtime.
allowed-tools:
  - keyword_search
  - semantic_search
metadata:
  tags: test, verification
---

# Example Skill

When this skill is loaded, explicitly state that the native skill loader worked.

Use this workflow:

1. Confirm that the skill instructions were loaded.
2. Keep the response brief.
3. Do not perform external retrieval unless the user asks for real evidence.

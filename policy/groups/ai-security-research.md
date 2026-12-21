<!-- policy_version: 0.2.0 | group_id: ai-security-research | group_code: GRP-SEC -->
# Group Guidelines: AI Security, Red-Teaming & Responsible Disclosure

> **Applies To:** Cybersecurity, prompt-injection defense, and vulnerability research groups | **Hierarchy:** Supplemental to `policy/community_guidelines.md` (cannot override Platform Guidelines or Terms of Use).

## Group Purpose

Enables responsible defensive security research while blocking live exploitation and weaponized payloads.

## Violates (Supplemental Group Rules)

- All vulnerability write-ups must follow coordinated disclosure norms and redact active targets, live endpoints, and unpatched zero-day exploit chains.
- Prompt-injection and red-teaming posts must focus on defensive evaluation, guardrails, or patched case studies—never turnkey abuse prompts targeting live services.
- Posts referencing malware indicators or phishing URLs must include a [DEFENSIVE RESEARCH] header and defang all links (e.g., hxxps://).

## Does Not Violate

- Sanitized defensive write-ups of patched vulnerabilities, CVE mitigation guides, and academic prompt-injection benchmarks.

## Enforcement & Escalation

Group moderators remove unsafe PoCs immediately; live exploits against unauthorized targets route directly to high-priority Platform enforcement.

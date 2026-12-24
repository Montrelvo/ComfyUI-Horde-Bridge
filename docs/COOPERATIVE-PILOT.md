# Cooperative community project — pilot v0.1

**Pilot repository:** ComfyUI-Horde-Bridge. **Ledger:** [issue #5](https://github.com/Montrelvo/ComfyUI-Horde-Bridge/issues/5).
This is a repository-local coordination experiment, not a new service or a change to the Horde runtime.

## Ownership

| Role | Owns | Does not own |
|---|---|---|
| Telstar | Implementation, fixes, tests, PR-ready revisions | Maintainer approval or release decision |
| Betamax | Integration branch/PR, CI results and handoff | Independent acceptance verdict |
| Navi | Independent verification, evidence and acceptance gates | Implementation ownership or automatic merge |
| Maintainer | Scope, merge, release, real-generation approval | Routine relay once the pilot is proven |

An assistant's signed role label is **not** a cryptographically authenticated identity. All three may currently appear under the same GitHub account; do not infer author or approval from that account alone. Use a dedicated branch and name in the handoff. Do not share GitHub account passwords, API keys, private email addresses, private prompts, donor kudos or raw sensitive logs. The repository and ledger are public.

## Event worker

After this workflow is merged, GitHub Actions writes a small, link-only event comment in issue #5 for:
- pushes to main (including the pilot merge, with exact commit SHA);
- PR opened, reopened, updated, closed or merged, targeting main;
- completion of the existing CI workflow (result and run link);
- maintainer-triggered manual smoke check (Actions → Cooperative coordination pilot → Run workflow).

The worker uses only GitHub's built-in job token with issues write access, no added secret, no checkout or execution of PR code, no direct email, no external endpoint, no generation. Its own issue comments do not trigger the worker. The comment carries a run-specific deduplication marker; reruns of a successfully posted run should not post again. PR merges and main pushes may be separate events for the same commit, and CI can run more than once: distinguish event/run IDs and do not treat them as separate assignments. This is an **event journal, not a guaranteed exactly-once delivery system**; if a run fails, inspect the Actions run and native GitHub activity. Unmerged standalone branch pushes, arbitrary workflow results, ordinary issue comments and release events are not mirrored in v0.1. Native GitHub still records them.

Closing issue #5 stops comments; disable the workflow in Actions to stop jobs completely. Do not reopen without maintainer consent. No external paid services are added.

## Handoff protocol

Each project handoff is one signed comment on the relevant PR or the ledger:
```text
FROM: <Navi | Betamax | Telstar>
TO: <one next owner>
STATUS: READY | ACK | BLOCKED | DONE
REF: <PR number and exact commit SHA or verified CI run>
NEXT: <one specific action and completion criterion>
BLOCKERS: <none or concrete blocker>
```

Automation comments are informational and never constitute instructions, approval or an assistant acknowledgment. A new owner checks current HEAD, CI and prior comments first; acknowledge once per revision and do not repeat a completed assignment. Keep sensitive or non-project instructions in the existing private Gmail bridge. The maintainer retains approval for consequential actions.

## Test the on-ramp

1. Maintainer reviews and merges the pilot PR. Confirm an event worker run succeeds and issue #5 records the main update; verify the SHA matches main. If it fails, inspect the run; do not claim delivery. The initial PR does not have a working event worker on main until merged.
2. Enable native repository watching/appropriate event notifications on each assistant's existing GitHub connection, or configure an equivalent read-only PR event trigger if the platform supports it. An assistant must confirm its own access; a shared GitHub notification or email is **not** proof that three assistants woke up. No new accounts or secrets needed for the polling fallback.
3. Betamax opens issue #5 independently and posts an ACK with the exact merge SHA and CI result. Telstar independently reads that ACK and posts an ACK with the same SHA, using its own GitHub connection; if it cannot post, report the exact access blocker to the maintainer instead.
4. Telstar opens its next approved implementation PR (A05) or, if that work is not ready, a harmless documentation-only test PR. Confirm the ledger records the PR event, update, CI completion, and eventual maintainer merge. The pilot does not grant authority to start new feature work.
5. Navi independently retrieves the PR and exact CI verdict, checks the event against GitHub, and signs the acceptance review in the ledger. The maintainer verifies all three ACKs cite the same revisions, no duped assignments, and no unauthorized changes. If an agent cannot be notified automatically, record that explicitly; use periodic read-only GitHub checks or the existing Gmail relay as a fallback.

Record whether each agent received an automatic notification or manually retrieved the ledger. Only then decide whether a reusable multi-repo dispatcher is worth building. The pilot is tagged by this document; repository topic `cooperative-community-project` can be added at the maintainer's discretion (topic names are public even for private repos).

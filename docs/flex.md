# Wichtelwerk Flex (source preview)

Standard rounds remain the default. Open **New round → Further options → Flexible gift distribution** for the optional Flex workflow. This preview is not included in the existing `v0.1.0` release.

## People and gifts

- Add or remove people; there is no fixed group size. The application limit is 100 people per round.
- Choose **gives**, **receives**, or both for each person. A giving person needs an email account.
- A recipient can use their own email account or have one or more accounts from the roster manage their wishlist. Recipients without email do not get an account or emails.
- Choose managers explicitly; family relationships are never inferred from names. A manager cannot give to their managed recipient. Nobody gives to themselves.
- Each recipient gets exactly one gift. Each giver takes either `floor(recipients / givers)` or `ceil(recipients / givers)` assignments. If there are more givers than recipients, some give no gift.
- Creation rejects a setup with no balanced allocation before any invitations are queued. Change roles, managers or exclusions instead of retrying an impossible draw.
- The real solver uses cryptographically shuffled, lower-bounded max-flow. It finds a balanced valid allocation without enumerating every possible allocation; it does **not** sample uniformly among all possible allocations.

## Workflow and privacy

1. Prepare the roster, roles and managers, then create the round. Creation does not send emails.
2. Explicitly queue invitations. Unlike standard rounds, the prepared Flex roster is fixed; there is no separate acceptance/decline step. Recreate an undrawn round to correct the roster.
3. Recipients and their selected managers sign in through the existing single-use email links and edit only their authorized wishlists.
4. Confirm the final draw. Assignments are fixed; wishes can still be updated afterwards. Each giver sees only their own gift tasks and the corresponding wishes. Organizing a round does not grant access to everybody's wishes or assignments.
5. The existing background worker submits invitation/draw emails. Messages contain access links, not wishlists or assignment details. Transport acceptance is not proof of inbox delivery. Failed draw jobs can be retried without redrawing or resending successful jobs.

Flex uses separate tables in the existing SQLite database and the existing creator policy, login, CSRF checks and email transport. No second mail service or extra worker is required. The default retention is approximately 24 months after the gift date, using 31-day months; round deletion and the existing cleanup command apply.

## Browser-only test sandbox

Build into a **new** directory with `python3 scripts/build_demo.py _site`, then serve it with `python3 -m http.server 8000 --directory _site`. Open the generated index and use New round → Further options, or open `static/flex/index.html` below that demo directory.

The Flex sandbox uses the same frontend with a separate demo-only adapter. It intercepts API calls in the browser: no real account, mail, round or database write is created. Use only fictional data, switch demo roles to try the individual wishlists and results, and inspect the simulated mailbox. Reload/reset discards the sandbox state. This tests interaction, not real SMTP delivery; the actual backend is checked separately against disposable databases and memory-only mail.

The demo adapter is never loaded by the production Flex entry page.

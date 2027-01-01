---
description: Issue cuts, recording findings, the three-round freeze, the merge and no session messaging
---

# Issue size and review rounds

- Reproduce a defect before naming its cause. Run the smallest command, test or request that
  shows the problem. Begin "Why it happens" with `Reproduced: <what ran> → <what it showed>`
  or `Not reproduced: <reason>`. Mark any unconfirmed cause as assumed. Repeat the reproduction
  in the issue worktree and correct a mismatched diagnosis in the issue before writing tests.
- For a new capability, start "Proposed change" with the mechanism to reuse, the affected routes,
  commands or screens and what already works. Check each file reference against `main`. If the
  code already provides the whole capability, do not open an issue.
- Cut before coding: an issue that touches more than one domain mechanism (for example a ledger
  plus its evidence rules plus an import) is split into issues of one mechanism each, one PR per
  issue, before the first branch is created. The session that notices the size proposes the cut in
  the issue and waits for the owner's word only if the cut changes the acceptance.
- Sweep before coding: when an issue fixes a defect that one mechanism can cause at more than one
  place, the session searches for all places of that mechanism before the first branch and lists
  them in the issue. Every place is either an acceptance box or named under "Out of scope" with its
  reason. A blanket exclusion ("other places", "elsewhere", "the rest") is not a valid
  "Out of scope" entry.
- Such an issue carries a guard in its acceptance (test, lint rule or check) that covers every
  place of the class and fails when a new one appears, or says why none is possible.
- Places that do not fit the PR (another mechanism, a second migration, a risky area) go into one
  follow-up issue or the open bundle of the class, created with the list before the first branch,
  not found by the review.
- A finding outside the scope is fixed in the same PR, the only exception to "nothing unasked", when
  all of these hold: it is a confirmed defect (a finding, defined below); it is in a file the PR
  changes for its own acceptance; all fixes in passing of the PR together are at most about 20
  changed lines including their tests; it needs no migration and no new route, field, parameter or
  configuration key; it changes no existing route, API contract or visible behaviour beyond the
  defect; it lies in no area that makes a PR risky (migrations, isolation or RLS, money, GoBD, GDPR,
  permissions, auth, backup and restore, security, audit rules or paid external calls including
  AI pipeline cost). Blocker categories are excluded. After the scope freeze, record all incidental
  findings. List each earlier fix under "Fixed in passing" in the PR body. When
  in doubt, and for every other finding, it is recorded, never extra code and not an issue of its
  own by default. A finding is what a review or an acceptance run saw and the session confirmed
  against code or logs; a class is a kind of defect that one mechanism fixes at many places. Record
  it in exactly one place and say in the PR description where:
  - one comment line on the open bundle of its class (label `bundle`: one open issue per class, one
    acceptance box per place plus a guard);
  - one comment line on the open issue that already covers it;
  - one comment line on the standing inbox issue (label `inbox`), when neither exists;
  - a new issue, only as the next bullet allows, from `.github/ISSUE_TEMPLATE/task.md` with a line
    "Follow-up from PR #M (issue #N)".

  Line format, several lines may share one comment:
  `- [ ] <class or ?> | <screen or file:line> | <what was seen; UI text verbatim> | <SHA> | PR #<n>`
- A repeated procedure is recorded too, so that it can become a script: before running a
  procedure of several commands, look in `make help` and `scripts/`. A procedure of three or more
  commands that a session runs by hand and that an earlier session ran too gets one line on the
  inbox issue with the class `repeat`:
  `- [ ] repeat | <what the procedure is for> | <the commands, shortened> | <SHA> | PR #<n>`
  A triage run asks the owner whether it becomes a script; no session writes the script in passing.
- Immediate issue only for the four blocker categories, security, data loss, or a step of a core
  journey a user cannot finish, after searching open issues (comment there if one covers it).
  Outside that: at most one new issue per PR, only for a self-contained defect on the PR's own
  journey that has no class.
- Triage run: when the inbox holds 15 or more open lines, after five merged PRs, or on the owner's
  word. Every line gets a disposition next to it and is ticked: `issue #n`, `bundle #n` (a new
  bundle when three or more lines share a class), `covered by #n` or `dismissed: <reason>`.
  `issue #n` only for a tier 1 or tier 2 line (a blocker category, security, data loss, a step of
  a core journey a user cannot finish, or something a user must not meet before launch); a tier 3
  line never becomes an issue of its own. A blocker-category line is never dismissed. The run
  changes no code.
- A class is closed only with a guard (test, lint rule or check) that fails when it reappears; a
  bundle's acceptance names the guard or says why none is possible.
- Pick work by outcome in `docs/roadmap.md`. Respect dependencies, items that ship together
  and holds under "Outcomes". Within that order use `tier:1` (launch blocker), `tier:2`
  (before launch) and `tier:3` (after launch), then roadmap order. Bundles qualify like other
  issues. Skip the inbox and issues without a tier.
- Before a question goes to the owner, read the recorded decisions (issue comments starting
  "Owner decision"); a question one of them settles is answered on the issue, not asked again.
- A fresh review covers the PR's diff and the code the diff calls or whose behaviour it changes. A
  finding outside that is reported only when it is in the four blocker categories, a security or
  data-loss defect, or a step of a core journey a user cannot finish. For a risky change
  (migrations, permissions, isolation or RLS, money, GoBD, authentication, backup and restore,
  security) a second fresh reviewer runs in parallel with the same prompt, blind to the first; the
  session reads both verdicts.
- Three rounds, then freeze: a round is a fresh review of the open PR plus the push that fixes
  its findings; the implementer's own verifier pass before the PR does not count. After the third
  review the scope is frozen: only findings in the four blocker categories (wrong money amount,
  organization isolation, GoBD immutability, GDPR), red CI, a failed user check and conflicts are
  still fixed; every other finding is recorded as above, not fixed in passing, not another round.
  At most five rounds: a finding that still needs a push after the fifth means no merge. Blind
  acceptance runs at most twice per PR; a repeated run checks only the changed steps
  ([docs/acceptance/README.md](../../docs/acceptance/README.md#runs-and-rounds-per-pr)).
- At the merge the merging session ticks the acceptance boxes of the issue that the PR body
  proves, and reopens the issue when a box has no proof.
- The merge is a merge commit, never squash; the merging session writes the merge comment:
  reviewed SHA, gates run on that SHA with results, user check outcome, what was recorded where
  (lines appended, issues filed).
- Sessions do not message each other. Everything another session needs is a comment on the
  issue or the PR.

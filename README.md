# Moss Agent

**Moss turns your team's know-how into software you can review, share,
and run — on your own servers, with your own models.**

Moss Agent — trusted agents for organizations (self-hosted).
Not crypto, not trading, not a chatbot. This is
`forturn-art/moss-community`.

## Screenshots

![Moss FDE](docs/screenshots/moss-fde.jpg)

Moss FDE: a development task with explicit acceptance criteria

![Moss Marketplace](docs/screenshots/moss-marketplace.jpg)

Moss Marketplace: reviewing a submitted plugin version before publication

![Moss Agent](docs/screenshots/moss-agent.jpg)

Moss Agent: a plugin invocation receipt exported as a document



## What this is — and what it isn't

**In one line: Moss is how one person's know-how becomes a plugin the
whole team can run, with the rules and the review on the record.**

Every organization has that one person who knows how a job is really
done — the policy, the exceptions, what "good" looks like. When they
move on, that know-how usually moves with them, and everyone else goes
back to improvising. Moss exists to stop that leak.

- **It is** a trusted AI agent platform for ordinary organizations:
  a complete multi-user agent platform first, your institution's
  professional capability grown on top of it, and connections to your
  existing systems so people stop switching between old interfaces.
- **It is not** a chatbot you ask questions, not a generic office
  assistant, and not a single robot clicking through your old software.
  A team of agents does the work and hands back finished output.
- **It is not** unconditional open source. Licences differ by component
  and some uses need prior written authorization — see
  [Licences](#licences--read-this-part) before you deploy.

## Why agents stall inside organizations

**AI made individuals faster. It has not, by itself, made organizations
faster — and Moss is built for that gap.**

You have probably seen the pattern. Everyone prompts their own way.
Nobody can check what an agent actually did, or which rules it followed.
The real expertise still lives in a few heads, so output quality depends
on who happened to ask. Leadership pays for tokens and cannot see the
organization speeding up, because individual cleverness never became a
shared, reviewable capability.

Three things are missing, and they are boring on purpose:

1. **A definition of "right" written down before the work is built** —
   rules, exceptions, and acceptance examples, agreed by the person who
   knows the job.
2. **Review before anyone runs it** — a plugin version checked by
   someone who didn't build it, with explicit permissions and a pinned
   version, instead of a copy passed around in chat.
3. **A record afterwards** — who asked, which version ran, what came
   out, on your own server, so the work can be audited and improved.

Moss is those three habits, as software.

## The loop: define it, review it, run it, revise it

**Three applications, one loop. The loop is the product.**

```mermaid
flowchart LR
    subgraph FDE["Moss FDE — define"]
        A["Record the job:<br/>rules, exceptions,<br/>acceptance criteria + examples"]
    end
    subgraph MP["Moss Marketplace — review"]
        B["Submit a plugin version"]
        C["Independent reviewer<br/>approves permissions + version"]
        B --> C
    end
    subgraph AG["Moss Agent — run"]
        D["Team runs the reviewed version<br/>own accounts + permissions"]
        E["Finished output<br/>+ trace on your server"]
        D --> E
    end
    A -->|"build to the criteria"| B
    C -->|"install exact reviewed version"| D
    E -->|"rules changed? revise criteria"| A
```

1. **Define it in Moss FDE.** The person who knows the job writes down
   what it should do, which rules and exceptions apply, and — before
   anything is built — how you will check it's right. Acceptance
   criteria and worked examples first, so "done" is a test, not a vibe
   in a demo meeting.
2. **Review it in Moss Marketplace.** A plugin version is submitted by
   its publisher and approved by a different reviewer. Permissions are
   explicit, the version is pinned, the history is kept. What gets
   installed later is that exact reviewed version — not a copy, not a
   fork, not whatever was newest in someone's folder.
3. **Run it in Moss Agent.** Everyone uses it with their own account
   and permissions. A team of agents does the work and returns finished
   output, with operation traces staying on your server.
4. **Revise it in FDE.** Rules change — they always do. Update the
   criteria on the record, publish a new version, review it again.
   Nothing changes quietly, and you can always answer: who set the
   rules, who approved this version, who ran it, what came out.

## FDE: acceptance first, or it doesn't count

**FDE is where "what counts as correct" gets settled — by your own
expert, before AI or developers build anything.**

This is the part most agent setups skip, and it's why they stall. A
requirement spoken in a meeting ("calculate it the usual way") turns
into guesswork, and acceptance becomes a demo that looks fine until a
real exception shows up. FDE makes the expert do the valuable part
explicitly:

- **The scene**: when this job happens, who it is for, what triggers it.
- **The basis**: the policy, rulebook, or internal caliber it follows.
- **The data**: where inputs come from and what shape they are in.
- **The rules and exceptions**: the normal path, plus every "except
  when…" the expert carries in their head. The exceptions are the
  expertise.
- **The deliverable**: exactly what finished output looks like.
- **Acceptance criteria with examples**: concrete sample inputs and the
  outputs that count as correct, written before building. Whoever
  builds — a developer, an agent team, both — iterates against these,
  and acceptance is checking against the record, not applauding a demo.

Think of it as the forward-deployed-engineer role, turned into a
platform your own experts can run: the person closest to the work
defines correctness, and that definition survives staff changes because
it lives in FDE, not in memory.


## One job, end to end (illustrative example)

**Here's the shape of a real job in the loop. Sample data, illustrative
— not a customer story and not a shipped plugin.**

Imagine a monthly eligibility review. A senior colleague checks each
application against a rulebook: income thresholds, residency periods,
three exceptions that trip up every newcomer, and a memo format the
office has used for years. Today that colleague is the system.

In Moss, the loop looks like this:

1. **In FDE**, the colleague records the job: the thresholds, the
   residency rule, the three exceptions (say: seasonal income averaged
   over 12 months, not the latest month; a gap under 30 days doesn't
   break residency; missing one document is a request-for-more, not a
   rejection), the memo format, and acceptance examples — five sample
   applications with the correct decision and memo for each, including
   one that hits each exception.
2. **A plugin is built to those criteria** and submitted in
   **Marketplace**. A reviewer who didn't build it checks the requested
   permissions (read applications, write memos — nothing else) and
   approves version 1.0.0.
3. **In Agent**, the rest of the team runs version 1.0.0 on this month's
   applications, each under their own account. Finished memos come
   back, each traceable to the plugin version, the criteria, and the
   person who ran it. The senior colleague reviews exceptions instead
   of re-doing every file.
4. **Next quarter the threshold changes.** The criteria in FDE are
   updated on the record, version 1.1.0 is published and reviewed, and
   last quarter's memos still point at the rules they were actually
   decided under.

That is the whole idea: expertise becomes software you can review,
share, and run — and when the rules move, the software moves with a
paper trail.


## Why you can trust it with real work

**Trust here is not "the model is smart." It's deployment, permissions,
review, and records.**

- **Self-host all three applications; connect your own models.** No
  model weights, accounts, or keys ship in the release. The deployer
  configures and pays for their own model connection, and keeps
  provider credentials in their own installation.
- **Your data stays under your control.** Accounts, permissions, and
  operation traces remain on the institution's server and are
  traceable: who asked for what, who set the rules, who approved which
  version, what came out.
- **Reviewed before anyone runs it.** Publisher submission plus
  independent reviewer approval; Agent checks an installed archive
  against the published Marketplace version and confirms the requested
  permissions before enabling a plugin.
- **"Done" is defined upfront.** Acceptance criteria and examples are
  on the record in FDE before work is built or judged — and they stay
  on the record when the rules are revised.
- **Nothing changes quietly.** New rules mean a new version and a new
  review. Old output still points at the version that produced it.

```mermaid
flowchart TB
    subgraph YOUR["Your server / your network"]
        AG["Moss Agent<br/>team entry, accounts, permissions"]
        FDE["Moss FDE<br/>needs, rules, acceptance criteria"]
        MP["Moss Marketplace<br/>review, versions, permissions"]
        TRACE[("Traces + versions<br/>stay with you")]
        AG --- TRACE
        FDE --- TRACE
        MP --- TRACE
    end
    MODEL["Your model connection<br/>(you configure + pay)"]
    LEGACY["Your existing systems<br/>(connected via MCP, direction)"]
    AG -.->|"your credentials"| MODEL
    AG -.->|"headless: old UI fades,<br/>capability plugs in"| LEGACY
```

## Growing professional capability, and where this is heading

**The platform is the base. The value compounds as your own
professional capability grows on it.**

Moss is built in three layers, in this order: first a complete
multi-user agent platform; then the institution's professional
capability — its policies, rulebooks, calibers, document formats —
recorded in FDE and shipped as reviewed plugins; then connections to
traditional systems through MCP, so existing software becomes
"headless": its capability plugs into Moss, people work in one place,
and the old intermediate screens matter less and less. Vendors keep
building professional systems; Moss is where their capability meets
your team.

That ordering matters. A plugin marketplace without acceptance
criteria fills up with demos. An agent entry without review fills up
with uncheckable output. The loop — define, review, run, revise — is
what lets capability accumulate instead of evaporating.

## Install it and run the loop once

**Early, honest, and runnable: one loop, end to end, on your machine.**

Status first, because it decides whether this is for you today: this is
an early community release (Moss Community 0.1.0 / Agent 0.6.30). The
complete local workflow is tested on **macOS with Apple Silicon**;
Marketplace uses macOS Seatbelt to isolate executable plugin review.
There is **no production deployment yet**, and Linux/intranet production
adaptation is not promised. The first thing we want is builders willing
to run the loop and tell us where it breaks.

[INSTALL — VERIFY BEFORE PUBLISHING: exact clean-machine steps from an
empty directory on macOS Apple Silicon, prerequisites with versions,
HTTPS requirements, measured time to first run. Keep the current repo
install table here: Moss Agent / Moss FDE / Moss Marketplace, each with
its own installer and private state; developers can share one FDE and
one Marketplace for a team deployment. Do not publish timings that
weren't measured.]

First run — the plumbing smoke test (no model needed):

1. In FDE, create a task with the acceptance criterion "counting the
   characters in `Moss` returns 4."
2. Build the bundled document-count example, submit it in Marketplace
   as publisher, and approve it as a different reviewer.
3. Install the approved archive in Agent, confirm the requested
   permissions, invoke the count action, and record the returned count
   and plugin version back in FDE.

That little count is a smoke test, not the showcase — it proves the
loop's plumbing (define → review → run → record) before you put a real
job through it. Then take one real, rule-bound job from your own team
and run it through the same loop. That's the test that matters, and
we want to hear how it goes.

## Current status and boundaries

**Early community release. No users or deployments to brag about —
that's the honest starting point.**

- Tested: complete local workflow on macOS with Apple Silicon.
- Not yet: production deployment, Linux/intranet production adaptation,
  hosted service or hosted pricing.
- You bring: your server, your model connection, your rules. Moss
  brings the loop that turns them into reviewed, runnable software.

If you build agents for teams and "how do we know it's right?" keeps
biting you, run the loop once and tell us where it breaks. Install
feedback and breakage reports are worth more than stars.

## Licences — read this part

**Licences differ by component. This is not unconditional open source,
and the field-of-use reservation is why we say source-available.**

- **Moss Agent / Moss FDE** original code: Moss Community License 1.0
  (source-available; use, modification, redistribution, and commercial
  use outside the reserved scope, subject to the full licence).
- **Moss Python plugin SDK** (including SDK sources in the applications
  and the Marketplace SDK wheel): MIT, usable in any industry.
- **Moss Marketplace** application/adaptations, the document-count
  example, and the installation-state client: **AGPL-3.0-only**,
  including its source obligations where applicable.
- **Reserved use:** specified mainland-China sectors — public and
  private hospitals and other healthcare providers, healthcare-security
  authorities, health authorities, and human-resources/social-security
  authorities, including anyone developing, piloting, deploying,
  operating, or supporting systems for those public programs — require
  prior written industry authorization for the Community-License
  components, and during an authorized project all plugins must come
  through the designated Marketplace identified in that authorization.
  Registering a Marketplace account is not an authorization.

See `licensing/LICENSING.md` and `LICENSE.md` for the component index
and full texts.

## Questions, bugs, ideas

- **Questions and ideas:** Discussions — especially "here's a job from
  my team, how would this loop handle it?"
- **Bugs:** Issues, with application, version, and steps that showed
  the problem.
- **Security:** see `SECURITY.md`.

Maintained by ben huang.

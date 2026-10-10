# Using the app

The web app has a public **landing page** and, once you sign in, a **workspace**. What you
see in the workspace depends on your organisation and your Casdoor roles and groups.

## Signing in

Choose **Sign in** on the landing page. Two ways in:

- **Continue with single sign-on** — your organisation's Casdoor login page, then back to the
  app. Use this if your organisation uses SSO.
- **Username or email and password** — checked by Casdoor. A new account must have its email
  verified and be activated by an administrator (who assigns a role and an area) before it
  can sign in; until then sign-in reports *awaiting approval*.

**Create an account** registers a pending account and emails a verification link.
**Forgot password?** opens Casdoor's reset page.

## The workspace

```
┌──────────────────────┬──────────────────────────────────────────────┐
│ SmartAI              │  Welcome back, Amina                          │
│ ▣ Organisation moh   │  ┌──────────┐ ┌──────────┐ ┌──────────┐       │
│                      │  │Waiting 3 │ │Sent  12  │ │Forms   4 │       │
│ ⌂ Overview           │  └──────────┘ └──────────┘ └──────────┘       │
│ ✉ Inbox          (3) │  Waiting for you        Your recent submissions│
│ ↦ My submissions     │  …                       …                     │
│                      │                                               │
│ FORMS            All │  Start a form                                 │
│ ▾ Infrastructure     │  [Site assessment] [Road condition] …         │
│   Site assessment (3)│                                               │
│   Road condition     │                                               │
│ ▾ Wash               │                                               │
│   Water points       │                                               │
│ DESIGN               │                                               │
│ ✎ Form builder       │                                               │
│ + New form           │                                               │
│ (AM) Amina · sign out│                                               │
└──────────────────────┴──────────────────────────────────────────────┘
```

| Sidebar entry | What it shows |
|---|---|
| **Overview** | What is waiting for you, your recent submissions, and the forms you can start. |
| **Inbox** | Submissions on any form where you can take a step now — review, approve, send back — and your own submissions returned to you. The badge counts them. |
| **My submissions** | Everything you started, newest first, filterable by state. |
| **Forms** | The forms your organisation uses, grouped by category. The number beside a form is how many of its submissions wait for you. A search box appears when there are many forms; with more than three categories only the one you are in stays open (a folded category shows how many submissions wait in it). |
| **Design** | Only for form designers and administrators: the [form builder](form-builder.md). |
| **Integrations** | Only with the `workflow:view` permission: [connections](connections.md) — DHIS2 connections and HTTP connections — pulling DHIS2 servers and external APIs into ClickHouse. **New connection** unfolds into the connection types. |
| **Administration** | Only for people who manage users: [Users & access](user-management.md) — users, roles, groups, permissions and resources. |

Every section title folds its section away (remembered in this browser). **Go to…**
(or <kbd>Ctrl</kbd>/<kbd>⌘</kbd> <kbd>K</kbd>) jumps to any form, page or
administration tab by typing a few letters of its name.

On a phone the sidebar opens from the menu button; a dot on it means something is waiting.

## Filling in a form

Open a form from the sidebar (or **Fill in** on its card). Forms can be one page, steps, or
tabs. **Save draft** keeps your answers without checking them; **Submit** checks every
required answer and moves the form along its workflow. Photos are uploaded as you add them.

### Records with sub-forms

Some forms collect a record and the records that belong to it — a patient's profile, then
their lab requests, lab results, diagnoses and medications. Fill in the profile first and
choose **Save and continue**; the following steps then list each kind of record with
**Add**, **Open** and **Delete**. Each record opens in a pop-up with its own **Save draft**
and **Submit**, and follows its own workflow: a lab result can be added and verified by the
lab after the profile is registered. Pickers such as *Lab request* on a lab result list only
this patient's records; leave *For lab result* empty on a medication for a general
prescription. A record another one links to cannot be deleted until that link is removed.

In tables edited in a pop-up (allergies, lab results), **Add row** opens a small form for one
row; **Edit** and **Delete** change rows already added.

Once submitted, a form usually can no longer be changed — unless a reviewer sends it back,
in which case it appears in your Inbox with a **Reopen** step.

## Reviewing and approving

Submissions you can act on appear in your **Inbox** and on the form's page under
**Waiting for me**. Open one to see the answers, the **Actions** you can take and the
**History** of everything that happened to it. Some steps (for example *Send back*) require a
comment.

On a form's page:

| Tab | Contents |
|---|---|
| **Waiting for me** | Submissions of this form where you can take a step. |
| **My submissions** | What you submitted on this form. |
| **All submissions** | Everyone's submissions in your organisation — only for reviewers and administrators of the form. |

## Who sees what

| You are… | You see |
|---|---|
| Any signed-in user | Published forms of your organisation and forms shared with every organisation; you can fill in those whose access settings include you. Your own submissions. |
| A reviewer on a form (named in one of its workflow steps, or in its *see every submission* setting) | Every submission of that form **from your organisation**. |
| A form designer | The above, plus drafts and the builder for your organisation's forms. |
| An administrator of a global organisation (`built-in`) | Every organisation's forms and submissions. |

Your organisation, roles and groups come from Casdoor; an administrator changes them there,
not in SmartAI.

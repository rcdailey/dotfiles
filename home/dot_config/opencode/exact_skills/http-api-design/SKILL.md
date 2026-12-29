---
name: http-api-design
description: >-
  Use when designing, adding, renaming, or reviewing routes of a backend HTTP API: choosing between
  a resource and an action, URL shape, HTTP method, where an operation belongs, whether it needs a
  job, or what a response or status reveals to clients. Triggers on "add an endpoint", "what should
  the route be", "design the API", "is this RESTful", or a review that touches API routes.
---

# HTTP API design

Rules and decision guidance for the route surface of a backend HTTP API: which things are resources,
which operations are actions, where each one lives, and what clients can observe.

## Precedence

1. Written repository rules (AGENTS.md, repository skills, decision records, API style guides)
   override this skill where they state an API convention.
2. This skill applies everywhere the written rules are silent.
3. Existing endpoints are not rules. They may predate any guidance. MUST NOT copy route shape,
   naming, methods, or status codes from existing endpoints unless a written rule requires it.
   - When a new endpoint follows this skill and differs from existing ones, keep this skill's form.
     Report the existing endpoints that break these rules as refactor candidates.
   - MUST NOT change existing routes unless asked, even to unify inconsistent patterns: clients
     depend on them, so a route change is a breaking change.

## Vocabulary

- Call it an HTTP API. Do not claim REST (clients do not navigate by hypermedia) or CRUD (that
  describes storage, not the API surface). Both inspire these rules; neither binds them.
- Resource (noun): a thing the server keeps, with state that clients read or change later.
- Action (verb): an operation the server performs that is not a read or write of one resource's
  state.
- MUST NOT invent a resource only to avoid a verb in the URL. Without state that someone reads
  later, the operation is an action.

## Route rules

Routes below are relative to the API's base path (for example `/api/v1`). A new API served from the
same host as web pages gets its own path prefix, so page routes and API routes never collide.

Nouns may sit under one category prefix that groups them (`/billing/invoices`). The prefix is not a
noun: its own path resolves to nothing, and it never nests. A value from a fixed, server-defined set
may follow it to pick a variant (`/catalog/{region}/products`); it is not an item ID.

1. Shapes: `/{noun}`, `/{noun}/{id}`, `/{noun}/{verb}`, `/{noun}/{id}/{verb}`. Collections are
   plural and addressed by ID; singletons (exactly one can exist) are singular and take no ID.
2. Actions use POST only, and nothing else POSTs to an ID position. POST on `/{noun}` creates an
   item; POST on `/{noun}/{x}` always runs action `x`; GET, PUT, PATCH, and DELETE on `/{noun}/{x}`
   always address item `x`. User-chosen IDs therefore never collide with actions.
3. Names the server defines are unique per level: an action and a sub-collection under the same noun
   never share a name.
4. Collections use plural nouns and actions use base-form verbs (`exports` versus `export`), so the
   reader can tell them apart where a word is both.
5. An action on a collection (`/{noun}/{verb}`) acts on its payload: an unsaved item, or saved items
   the payload names by ID. It never means "every item" implicitly; that needs a distinct action
   name or an explicit selection.
6. Host an action on the noun whose state it changes. If it changes nothing, host it on the noun of
   its main input. An action with no host noun is a design smell; look for a real resource first.
7. An action finishes within its request. An operation that outlives the request, or whose result
   someone reads later, is a job resource: POST to its collection creates it, it returns 202 with
   `Location`, and clients read its state from `/{jobs}/{id}`.
8. Data about a thing is a resource; doing something is an action. A read-only computation worth
   caching or linking is a GET sub-resource (`/{noun}/{id}/{aspect}`). Otherwise it is a POST
   action, even when it changes nothing.

Use a colon instead of a slash for actions (`/{noun}/{id}:{verb}`) only when a case needs POST on an
ID route or an action reached by GET. Then convert every action in that API, not just the new one.

## What clients can observe

An API exposes what the domain is, not how the server works.

- Expose a fact when a client or its user can act on it or would ask about it.
- Hide how and when the server gets, stores, caches, or refreshes data. The server obtains whatever
  a resource needs; clients never trigger or track that work.
- Test: if the server could change its implementation and a client would have to change too, the
  contract leaks.
- Expose the age of data when acting on old data could mislead the user.
- Report a failure as its effect on the resource, not as the internal step that failed. When part of
  a response is missing, say which part and why; never return it as if complete.
- Waiting is observable: bound any wait on another system. An operation that needs longer is a job
  (rule 7).
- Work the user starts and follows is part of the domain: make it a job (rule 7).

## Deciding an operation

1. List what the server keeps that clients read or change; those are the nouns.
2. Classify the operation:
   - Reads data about a thing: GET on the noun or a sub-resource (rule 8).
   - Creates, replaces, changes, or removes a kept thing: POST to the collection, PUT, PATCH, or
     DELETE on the item.
   - Anything else: an action; rule 6 chooses its host.
3. If it can outlive the request or its result is read later, make it a job (rule 7).
4. Check collisions with existing actions and sub-collections at that level (rule 3).
5. Confirm the router matches by method before it prefers a literal segment over an ID parameter. If
   a GET on `/{noun}/{id}` whose ID equals an action name reaches the action route (often as 405),
   rule 2 fails in that stack; fix the routing or use the colon form.

Examples (illustrative; the domain varies):

- Copy line items from order A into order B changes only B: `POST /orders/{B}/copy-items`, with A in
  the payload.
- Validate an unsaved webhook before saving it: `POST /webhooks/test`; re-test a saved one with
  optional overrides: `POST /webhooks/{id}/test`.
- Sign-in seems nounless, but it creates a session the server keeps: `POST /sessions`; sign-out is
  `DELETE` on that session.
- A report that takes minutes: `POST /report-runs` returns 202; clients poll `/report-runs/{id}`.

## Outside this skill

Settle these per case with the user; do not standardize them here:

- Payload contents, beyond rule 5's target and what clients can observe.
- Security and product tradeoffs, such as whether an action may reuse a stored secret against a
  target the payload changes.

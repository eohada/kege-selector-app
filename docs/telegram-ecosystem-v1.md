# ORISTERA Telegram Ecosystem V1

## Baseline and scope

Work starts from the accepted R-A09.2 infrastructure branch, with the qualified Web revision `dde785e1` as the application baseline. The work is isolated on `codex/telegram-ecosystem-v1`. Tutor Core remains untouched. Production promotion requires owner acceptance through the Blue-Green runbook. The educational bot retains the single existing Poller and outbox. The technical bot and Operations Center are outside this work.

## TG-00 audit

The current implementation already has a V3 command and callback router, role resolution, individual screens, account linking, notification preferences, an outbox with retry and freshness checks, Celery scheduling, and a Mini App with signed Telegram initialization. The application read models use existing platform records. The existing Mini App is primarily read oriented. Its sensitive actions mostly open web pages. This baseline does not provide the requested full mobile workspace.

| Area | Existing implementation | Work needed |
| --- | --- | --- |
| Identity | `linking.py`, `link_api.py`, `v3/identity.py`, `mini_app.py` | Verify revocation and active accounts on each request, enforce object scope, add server sessions and replay controls. |
| Navigation | `v3/router.py`, `v3/ui.py`, role screens | Existing callbacks edit their message. Add durable navigation history, protect the active screen from old callbacks, and distinguish temporary cards from notifications. |
| Scheduling | `application.py`, `v3/screens/teacher.py`, schedule ownership and recurrence services | Existing read and cancellation flows. Add scoped calendar actions through the scheduling rules and test time zones and conflicts. |
| Homework | `application.py`, assignment routes and submission lifecycle service | Existing lists and review links. Add safe actions for supported tasks, drafts, review and publication, preserving the platform lifecycle. Complex tasks keep their platform workspace. |
| Parent | `FamilyTie`, `v3/screens/parent.py`, `application.py` | Confirmed links reference account IDs. Map to student records and enforce full, schedule and financial access separately. Keep private teacher notes out of parent views. |
| Finance | `Student.lessons_balance`, billing and subscription access services | Use existing balances and recorded payment information only. Do not expose payment mutation without the platform authorization and confirmation. |
| Notifications | `registry.py`, `event_policy.py`, `user_notify.py`, `delivery.py`, Celery tasks | Retain outbox, deduplication and retry. Map missing events and role preferences; check recipient scope and freshness at delivery. |
| Analytics | `application.py` role summaries, gradebook and platform statistics | Extend real scoped summaries and period comparisons. Report unavailable measurements explicitly. |
| Materials | lesson materials and theory routes | Reuse authorized platform sources and links. Add scoped mobile access where the platform supports it. |
| Mini App | `mini_app.py`, `templates/telegram/mini_app.html` | Existing signed requests and role tabs. Add verified sessions, complete role workflows, responsive navigation and secure handling of untrusted content. |
| Operations | R-A09.2 Blue-Green, Sandbox, Doctor and backup | Use the qualified release workflow and synthetic Sandbox accounts. Keep production unchanged until owner acceptance. |

### Role capability matrix at baseline

| Role | Available in the existing bot or Mini App | Gaps to implement or qualify |
| --- | --- | --- |
| Teacher | Today, schedule, students, homework lists, review queue, lesson cancellation | Calendar creation and rescheduling, task and material selection, review and publication, finance and personal reminders. |
| Student | Today, schedule, homework list and detail, progress, theory and notification preferences | Safe drafts, supported answer submission and attachments, results and personal planning. |
| Parent | Child list, schedule, homework summaries and digest | Correct account mapping and access levels, published results and permitted financial history. |
| Admin | User search, operational summaries, problems and notification inspection | Scoped administrative workflows, applications, moderation and audited actions. |
| Creator | Product counts, user search, reports and broadcasts | Real period comparisons, product metrics and scoped detail. Infrastructure operations remain in the technical system. |

The audit describes code paths, not product acceptance. Individual test results and remaining limitations are recorded as work is verified.

## Security findings and decisions

- The old assignment detail endpoint could return an unassigned item or a mismatched submission. Resolve the current role, permission and object scope before returning it.
- `FamilyTie.student_id` references `Users.id`, while lessons and submissions reference `Students.student_id`. Use the joined student record and enforce each link's access level.
- Only published results are visible to students and parents through these summaries. Parent views omit private feedback.
- Telegram initialization follows the [official validation procedure](https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app). Never authorize from `initDataUnsafe`.

## Delivery order

1. Close object scope and identity issues with synthetic cross-account tests.
2. Add durable bot navigation and a scoped Mini App session boundary.
3. Extend role services, supported commands, notification policy and deterministic digests using existing platform rules.
4. Build and verify the mobile interface, including direct links and Telegram BackButton behavior.
5. Exercise complete synthetic role journeys, concurrency and failure cases. Qualify an isolated Sandbox release and prepare rollback and owner handoff.

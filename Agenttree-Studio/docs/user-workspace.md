# User workspace

All signed-in accounts can open `/workspace`, `/chat`, `/apps`, the app launcher,
and the authenticated CLI download. Non-Admin landing pages now show the user
workspace; Admins retain the operational dashboard and their existing controls.
No user permissions or Tree grants are changed by this update.

The catalog exposes only a user's granted Trees and their public name,
description and readiness. Chat requires `use_trees` plus Tree access, without
`manage_trees_agents` or `view_executions`. Workspace Run endpoints additionally
require exact Run ownership, including for Admin accounts. Reads, SSE, artifacts
and cancellation use the existing Studio/Core execution services and cookie/CSRF
boundary. Grant revocation is checked on every request; an open SSE subscription
uses the existing subscribe-time check, while the client polls authorization and
closes its stream on access loss.

Chat supports Fast/Deep, bounded conversation context, Root output deltas,
committed final output, cancellation, connection retries, duplicate-submit
protection and composition-aware Enter/Shift+Enter. Switching Tree or selecting
New chat clears the conversation. Messages are currently held in page memory:
navigation, refresh or sign-out removes that conversation view; leaving the page
does not cancel a remote Run. This is not a permanent conversation history system.
An in-flight Run reference is displayed while viewing it.

The packaged download is `backend/downloads/agenttree-cli-0.1.0.zip`: a snapshot
of the existing CLI's Python sources, packaging metadata and installation guides.
It contains no user configuration, environment files, virtual environments or
credentials. Python 3.10+ is required; initial dependency installation needs
internet. This is not a Windows/macOS graphical installer. A missing package
removes the download link and the fixed download endpoint returns 404. Case Study
Apps is a visible placeholder until actual applications are prepared.

Validation: 381 frontend tests and production build passed. Workspace backend
regressions passed, including no-permission catalog/download visibility,
Tree grant enforcement, private Run ownership, revocation and missing downloads.
The full backend suite initially recorded 434 passed and one random fixture-name
collision in a pre-existing historical lifecycle test; that case and the selected
Workspace/auth/live-run regressions passed on rerun (69 tests). Browser acceptance
on a disposable database completed a real HTTP/Core Run through a scripted
provider. Thai desktop and 390px mobile layouts were checked. No production
provider invocation or user credential was used for acceptance.

Local runtime: the existing backend container's application files and installed
Core source were updated in place and the same container restarted after checking
zero active Runs. Its volumes and credential configuration were preserved. The
container reports healthy and its live OpenAPI contains ten Workspace routes.
This container-layer update persists across restart; a later recreation must build
from the updated repository, since the old image was not rebuilt during this task.

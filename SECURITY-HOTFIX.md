# ModelHub Security Hotfix

> Target branch: `security/hotfix-p0` (based on `v1-upload`)
> Audit baseline: `webui/app.py` blob `a3cfb674e8dd5a584fdf695c257ffb487513a757`
> Scope: security remediation before the ModelHub v2.0 refactor.
>
> This document records static-audit findings and remediation requirements. It does not claim that any issue has been exploited in a live environment.

## 1. Release policy

**P0 issues must be closed and regression-tested before the v2.0 structural refactor begins.**

Work in small, reviewable commits. Keep security changes separate from architectural moves. Do not run exploit payloads against a user's production machine; use isolated test fixtures and temporary directories.

## 2. Findings and remediation

### SEC-001 — Bind the HTTP server to localhost by default (P0)

**Evidence:** the current startup code binds `ThreadingHTTPServer(("0.0.0.0", PORT), H)`.

**Risk:** the API is reachable on all network interfaces when network/firewall conditions permit. The static audit did not find a unified API authentication layer.

**Required changes**
- Default bind address to `127.0.0.1`.
- LAN exposure must be an explicit opt-in, with authentication required.
- Ensure the `api_lan` setting actually controls the bind address; do not rely on a UI-only toggle.
- Centralize authentication before dispatching any API handler.
- Do not accept credentials in query strings.
- Return appropriate 401/403 responses and avoid leaking credential values in logs.
- Preserve Tauri's localhost workflow.

**Acceptance tests**
- Default startup binds only to loopback.
- Requests without a valid credential are rejected when authentication is enabled.
- LAN mode cannot be enabled through an unauthenticated request.
- Existing desktop-local flows continue to work.

### SEC-002 — Make Agent permissions server-authoritative (P0)

**Evidence:** `/api/agent/run` passes request field `perm` to `agent_run()`; `agent_run()` derives `allow_cmd` from the client-supplied string. `_agent_tool()` invokes `subprocess.run(..., shell=True)`.

**Risk:** a caller may forge the permission field. This is a potential command-execution path, not evidence of successful exploitation.

**Required changes**
- Ignore/remove client-supplied `perm` as an authorization source.
- Default to no command execution.
- Enforce permissions in a server-side policy backed by a trusted local-user action.
- Separate file tools from command execution.
- If command execution remains supported, use a constrained executable/argument policy and avoid `shell=True`; enforce working-directory, timeout, output-size and audit controls.
- Never treat model-generated text as trusted shell input.

**Acceptance tests**
- Forged `perm: "可执行命令"` does not grant permission.
- Default Agent tasks cannot invoke subprocess.
- Allowed workspace file operations continue to work.
- Unauthorized commands are rejected before process creation.

### SEC-003 — Restrict externally-created download jobs (P0)

**Evidence:** `POST /api/dl/add` passes the request body to `dl_add()`; `run_job()` dispatches on `job["kind"]`. Internal branches include engine install, engine update, ComfyUI install and conversion. `run_engine_update()` may execute an EXE; `run_convert()` accepts script and Python executable paths from the job.

**Risk:** an untrusted API caller may attempt to create privileged internal jobs, potentially leading to arbitrary program execution or file overwrite.

**Required changes**
- Introduce a strict public download request schema/DTO.
- Public download API accepts only ordinary file downloads and rejects unknown fields and job kinds.
- Create install/update/convert jobs only through trusted server-side services.
- Resolve engine IDs, release assets, installation roots and converter paths from server-side configuration.
- Do not accept arbitrary executable, script, install-root or destination paths from public requests.
- Validate download size, source, redirect chain and integrity before use.
- Ensure job status responses never expose credentials.

**Acceptance tests**
- Public requests cannot create `engine_update`, `engine`, `comfyui` or `convert` jobs.
- Public requests cannot control executable/script paths.
- Ordinary supported downloads still work.
- Internal engine-update flow works only through its trusted API/service path.

### SEC-004 — Redact secrets from settings APIs (P0)

**Evidence:** `GET /api/settings` returns the settings object; POST currently returns the updated settings object. The settings may contain Hugging Face/GitHub tokens, webhook credentials and third-party API keys.

**Required changes**
- Add an explicit public-settings serializer with an allowlist of non-secret fields.
- Never return secret values from GET or POST.
- Preserve stored secrets when a client submits an update without changing them.
- Move secrets to an OS-backed secret store where practical; provide a safe migration path for existing settings.
- Redact secrets from logs, exceptions and download-job responses.

**Acceptance tests**
- No known secret key or secret value appears in GET/POST responses.
- Updating an unrelated setting does not erase existing credentials.
- Updating a credential stores and uses the new value.
- Logs and job status payloads contain no plaintext credentials.

## 3. P1 hardening

### SEC-005 — Filesystem path policy

Centralize path validation for model import/removal, downloads, ComfyUI assets, engine installation and Agent workspace operations. Resolve real paths, check containment after symlink resolution, distinguish read/write/delete permissions, and restrict operations to configured roots. Do not accept arbitrary absolute paths from remote callers.

### SEC-006 — Outbound URL / SSRF policy

Validate schemes, DNS results, private/loopback/link-local/metadata destinations and redirect targets. Apply separate allowlists for model hosting, engine release sources, health checks and webhooks. Revalidate every redirect destination.

### SEC-007 — Archive and installer integrity

Inspect archive members before extraction; reject absolute paths, traversal and unsafe link entries. Extract into a temporary directory, verify resolved destinations remain inside it, enforce entry-count and expanded-size limits, verify trusted hashes/signatures where available, back up the prior engine and support rollback.

### SEC-008 — Request and resource limits

Enforce request-body limits, bounded JSON parsing, download/Agent concurrency limits, execution timeouts, download-size limits and decompressed-size limits. Reject malformed or inconsistent Content-Length values.

### SEC-009 — Safe JSON persistence

Introduce atomic writes, per-file locking, schema validation, backups and surfaced errors. Corrupt input must not silently trigger overwriting the original file with defaults. Protect read-modify-write sequences, not only individual writes.

### SEC-010 — Security audit events

Record authentication failures, permission changes, privileged Agent actions, model/engine lifecycle actions, download creation/cancellation and destructive file operations. Never log tokens, passwords or full secret-bearing request bodies.

## 4. Commit plan

Keep each item as a separate commit, in order:

| Order | Suggested commit | Scope |
|---|---|---|
| 01 | `security: bind web server to localhost by default` | Loopback default; explicit LAN opt-in |
| 02 | `security: add API authentication middleware` | Central authentication and authorization |
| 03 | `security: enforce server-side agent permissions` | Ignore client permission claims; constrain process execution |
| 04 | `security: restrict external download job types` | Strict public download DTO; separate internal jobs |
| 05 | `security: protect installer and conversion execution` | Trusted server-side execution paths only |
| 06 | `security: redact secrets from settings responses` | Secret-safe GET/POST and migration |
| 07 | `security: validate filesystem paths` | Path policy and symlink containment |
| 08 | `security: validate outbound download URLs` | SSRF and redirect validation |
| 09 | `security: validate archives before extraction` | Safe extraction, integrity and rollback |
| 10 | `security: limit request and job resources` | Body, concurrency and execution limits |
| 11 | `refactor: add atomic JSON persistence` | Atomic writes, locks and schemas |
| 12 | `security: add audit logging for privileged actions` | Security event logging |

## 5. P0 release gate

- [ ] Default listener is loopback-only.
- [ ] All API routes have a defined authentication policy.
- [ ] Client-supplied Agent permissions cannot authorize command execution.
- [ ] Public download endpoint cannot create privileged internal jobs.
- [ ] Installer/converter execution is reachable only through trusted server-side flows.
- [ ] Settings responses do not disclose secrets.
- [ ] Tauri desktop workflow passes regression tests.
- [ ] Model start/stop and ordinary download workflows pass regression tests.

Do not start the v2.0 structural refactor until every P0 gate is checked and the tests are recorded.

## 6. Implementation progress (2026-12-20)

Implemented on branch `security/hotfix-p0`:

- [x] Default HTTP bind changed to `127.0.0.1`.
- [x] Agent ignores client-supplied permission claims; command tools are temporarily disabled.
- [x] Public download creation accepts only a narrow Hugging Face download payload.
- [x] Internal engine update and ComfyUI download queueing use a separate trusted enqueue function.
- [x] Public retry rejects legacy/internal job types.
- [x] Unverified EXE engine installers are blocked pending signature/hash verification.
- [x] Settings GET/POST responses redact Hugging Face, GitHub, third-party and push credentials; blank secret inputs preserve existing values.
- [x] Download status responses omit tokens, authorization headers and raw URLs.
- [x] Added standard-library static regression checks in `webui/tests/security/test_hotfix_source.py`; GitHub Actions run #5 passed on Ubuntu and Windows with Python 3.12.

Not yet complete:

- [x] Unified per-process API token authentication for API GET/POST routes; strict Host, Origin and Fetch-Metadata checks reject cross-origin requests. An HttpOnly/SameSite=Strict cookie also authenticates EventSource streaming.
- [ ] Full authorization tiers for individual privileged operations.
- [x] Static source regression suite passed on Ubuntu and Windows (Python 3.12).
- [ ] Interactive Tauri/WebView integration tests and full local runtime regression tests.
- [ ] Full audit of all secret-bearing settings and response paths.
- [x] P1 Agent symlink containment, request-body cap, and health-probe SSRF restrictions implemented with source regression assertions.
- [ ] Archive extraction hardening, remaining SSRF surfaces, and persistence/atomic-write controls.

GitHub Actions run #5 (#50601942213) completed successfully: all 13 static regression tests passed on both Ubuntu and Windows with Python 3.12. This is not an end-to-end runtime test of the Windows app or Tauri WebView. Do not treat the branch as release-ready until interactive Tauri/runtime tests, archive/path checks, and the remaining P0/P1 validation items pass.

## 7. P1 hardening progress (2026-12-20)

Implemented on `security/hotfix-p0` after the initial P0 gate:

- [x] Agent workspace containment resolves real paths before checking boundaries, preventing symlink/junction traversal outside the configured workspace.
- [x] POST request bodies are capped at 2 MiB; malformed/negative lengths are rejected and oversized requests receive HTTP 413.
- [x] Engine health probes accept only HTTP(S) localhost or explicit private/loopback IP literals; arbitrary DNS names and public IPs are rejected.
- [x] Engine health probes do not follow HTTP redirects, preventing a permitted private endpoint from redirecting the probe to another host.
- [x] Added source-level regression assertions for these P1 controls.

Compatibility note: remote engines configured by DNS name must use a stable private IP address in their health URL. The current registered local endpoints (127.0.0.1) and Magnitude private IP endpoint remain within policy.

## 8. Validation still required

Static inspection alone does not establish exploitability in the deployed environment. Verify in an isolated environment:
- Actual network reachability and host firewall behavior.
- Tauri's local connection behavior and any additional controls.
- DNS and redirect behavior for downloads and health checks.
- ZIP extraction behavior on supported Python versions.
- Symlink behavior on supported Windows filesystems.
- The complete inventory of secret-bearing settings and persisted job fields.
- Whether any existing release assets already provide trusted hashes/signatures.

Record results, Python/Windows versions and test commands in the security test report.

## 9. Archive extraction hardening progress (2026-12-20)

Implemented on `security/hotfix-p0`:

- [x] Added a shared ZIP extractor that rejects absolute paths, drive-qualified paths, traversal components, duplicate normalized members, symbolic links and special files.
- [x] Enforced archive entry-count, per-member expanded-size and aggregate expanded-size limits.
- [x] Resolved each output path and checked existing parent components before creating directories or writing files; symlink/junction redirection is rejected.
- [x] Routed engine install, engine update and ComfyUI ZIP extraction through the shared validator; removed direct `extractall()` calls.
- [x] Unsafe archive validation errors now fail the install/update operation rather than being silently treated as a successful extraction.
- [x] Added source regression assertions for the archive validation policy.

Validation: GitHub Actions run #16 (`50602597811`) completed successfully on both Ubuntu and Windows with Python 3.12; all 15 source-guardrail tests passed on each platform. This is source-level regression coverage, not a runtime test of actual Windows junction behavior or real engine archives.

Still outstanding: download redirect/SSRF policy, broader model path policy, atomic JSON persistence and runtime testing. ZIP extraction currently has size/count ceilings; release testing must confirm those ceilings accommodate supported ComfyUI and engine distributions.

## 10. Network, model-path and JSON persistence hardening (2026-12-20)

Implemented on `security/hotfix-p0`:

### Network / SSRF

- [x] Public outbound destinations must use HTTPS, contain no URL credentials, and resolve exclusively to globally routable IP addresses. Loopback, RFC1918/private, link-local, reserved, multicast, unspecified and local-name targets are rejected.
- [x] Direct connections pin the TCP connection to an IP address that was validated from DNS; HTTPS keeps the original hostname for certificate verification and SNI. If multiple public A/AAAA records exist, the transport may fail over only among those validated addresses.
- [x] Every redirect hop is revalidated. HTTPS-to-HTTP downgrade redirects are rejected.
- [x] Hugging Face custom mirror / endpoint, repository metadata, model downloads, GitHub API and GitHub release asset URLs use the validated transport. GitHub API calls are restricted to `api.github.com`; repository identifiers are validated as `owner/repo`.
- [x] Configured GitHub download prefixes and push webhooks are validated as public HTTPS endpoints. Push requests use the safe transport too.
- [x] Download proxy configuration is syntax-validated. A deliberately configured private/LAN proxy remains allowed because local proxy services are a supported deployment pattern.

**Proxy trust boundary:** when a user explicitly configures a proxy, the proxy is treated as a trusted network egress. ModelHub validates the requested destination and each redirect using local DNS, but cannot pin or inspect the proxy's own remote DNS resolution or the proxy's final upstream socket. Do not point downloads at an untrusted proxy.

### Model filesystem paths

- [x] GGUF import canonicalizes the selected path with `realpath` and requires an existing regular file.
- [x] Removing a model only deletes a non-symlink GGUF file when its resolved path is inside the configured model directory or ModelHub data directory. Files imported from elsewhere are unregistered but deliberately left on disk.
- [x] Explorer requests are limited to registered model files or directories under ModelHub/data/model/engine/art/work roots; arbitrary paths are rejected.

### JSON durability / concurrency

- [x] JSON writes now use a same-directory temporary file, flush + `fsync`, and `os.replace` instead of truncating the live file.
- [x] The last valid JSON snapshot is retained as `.bak`. If the primary file is corrupt or unreadable, the loader attempts to restore the backup before falling back to defaults.
- [x] Per-file reentrant locks serialize writes and selected read-modify-write operations for settings, models, engines, chats, Agent state and schedules. Existing download-state and engine-cache locks remain in place.
- [x] Engine-check cache and schedule writes now use the atomic JSON writer.

Validation: GitHub Actions run #49 (`50603790892`) completed successfully on Ubuntu and Windows with Python 3.12. All 19 source-guardrail tests passed on both platforms.

Limitations / release gates:
- File locks are process-local; they do not coordinate two independent ModelHub processes writing the same data directory.
- Proxy-side DNS resolution is outside this process's control (see trust boundary above).
- The CI suite is source-level regression coverage. It does not replace runtime tests with a real proxy, malicious redirect server, Windows junctions, actual model files, power-loss simulation, or Tauri/WebView.
- Re-test supported HF mirrors, GitHub release downloads, proxy configurations, webhook providers and large engine archives on the target Windows installation before release.

# Changelog

## v1.1.1 (2026-12-06)

Housekeeping release, no change in behavior.

### Changed
- **Neutral examples.** Names of people and of internal systems were removed from code comments and from the credits line in the README. The two screenshots were retaken with example data (`/srv/files`, Documents, Projects) instead of real folder names.

## v1.1.0 (2026-12-05)

Compared with the state of `main` from 2026-10-01.

### Added
- **HTML view.** `.html` and `.htm` files are shown as a rendered page instead of source. Three independent locks: DOMPurify over the whole document, an `iframe` with `sandbox=""`, and a Content-Security-Policy inside the page (`default-src 'none'`). Scripts in the file never run, nothing is loaded from the outside, links to the outside are removed (only `#anchors` and `data:` images stay). A **Source** button switches back. Files over 3 MB stay as source. Frontend only: it uses the existing `/api/raw`.
- **Local DOMPurify.** New route `/vendor/purify-3.2.4.min.js`, served from `vendor/`. The server compares the file with a fixed SHA-256 on every request and answers 500 if it does not match (404 if missing).

### Changed
- **Markdown is fail-closed.** Before, DOMPurify was loaded from a CDN with `async`, and if it was not there yet the unsanitized HTML was shown. Now the page waits for the local library; if it is missing or unsupported, an error is shown and nothing is rendered.
- **highlight.js is loaded with Subresource Integrity** (`integrity` and `crossorigin`): if the content from the CDN does not match, the browser does not run it and the page shows code without colors.

### Notes
- The `vendor/` folder must be deployed with `fileview.py`.
- Not part of this release: task links, path links to a fixed directory, and the cockpit location reporter that exist in some deployments.

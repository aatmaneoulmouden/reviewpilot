# Computer Use action observations

Run date: October 13, 2026 (America/Chicago). These are agent-authored records of actual returned UI states, not external peer feedback or network/database captures.

- Initial root: Loading your workspace → sign-in. Empty Continue produced Please fill out this field.
- User signed in privately. Read-only heading/navigation check found Overview and Workspace navigation; credential entry not inspected.
- Clicked Overview, Repositories, Reviews and Settings. Correct headings rendered on each.
- Overview displayed 2 monitored repositories, 7 recent reviews, 2 findings, 5 failed or unavailable; counts include the account's existing subscriptions.
- Repositories showed Connected and Refresh connection. Clicking Refresh connection showed Checking/loading and later resolved Connected. No connection mutation submitted.
- Authorized test repository checked, Currently monitored. Uncheck showed Will stop monitoring · Unsaved; Overview → Repositories retained intent. Recheck disabled Save. Reload restored checked state. No save submitted.
- Reviews initially displayed Refreshing... / Loading reviews..., then seven rows. Existing statuses were Completed with findings, Completed with no findings, Failed / processing unavailable, Analysis unverified / unavailable. No Queued or Running row observed.
- Test #7: expanded completed row and first finding; summary, immutable commit, two Medium findings and Excel2CSV.py:9–9 visible. Reload and re-expansion returned same summary and both finding titles.
- Test #6: expanded Failed row; controlled configuration instructions, no secret values/traceback/raw payloads. Test #5: unverified label and explicit no-confirmed-analysis notice.
- Clicked Refresh reviews: Refreshing... / Loading reviews.... Subsequent page navigation/load returned seven rows; no natural API failure or successful-empty account observed.
- Settings rendered Settings heading, connection heading and enabled Refresh connection. Private account panel details not stored.
- Desktop 1440×1000 and mobile 390×844 inspected. Mobile navigation links and expanded authorized finding visible. Read-only document measurement: scrollWidth=390, innerWidth=390. Large blank mobile header area observed. Overrides reset.
- Account menu → Sign out: loading then sign-in. Direct signed-out Repositories, Reviews and Settings each settled at sign-in. No protected data shown.
- Signed-out direct /api/reviews navigation blocked by browser client; no server response status/body known.

No Docker, load test, database access, monitoring save, GitHub installation/permissions edit, PR mutation, new AI job, commit, push or deployment performed. Historical results verified rather than rerun. Private GitHub test PR content was inaccessible in the browser and is not treated as verified.

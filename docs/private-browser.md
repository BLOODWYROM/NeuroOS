# Personal browser profiles

The loopback dashboard can launch a **separate, visible Chromium window**
for an explicitly configured HTTPS site. Sign in in Chromium yourself.
Each site has a dedicated user-data directory for this workspace. Chromium
handles site sign-in, subject to the site's retention, MFA and expiry rules.
The browser can be closed and reopened. A profile being saved only means
the directory exists. It does not establish that a login is still valid.

## Local evaluation

Use an OS account you control on encrypted storage. Install the browser
extra and its Chromium on the same machine as the local dashboard.
Use a normal graphical session with the Chromium sandbox enabled.

    python -m pip install -e '.[documents,browser]'
    python -m playwright install chromium
    python -m neuroos dashboard --private-site https://example.org

Substitute the trusted site origin. Up to four origins can be configured
by repeating the last option. This feature stays off by default and is
unavailable in hosted multi-user mode. A remote worker cannot open a
profile on your laptop.

1. Open **Signed-in browsing** and choose the site. Open the browser window
   and complete the site's own sign-in. Do not paste credentials into Floki.
2. Navigate yourself. Select ordinary visible text outside forms and editable
   fields. Choose **Review selection** in Floki. Remove sensitive content.
3. Check **Include the reviewed text** and submit a local objective. Editing
   clears the check. The excerpt becomes an untrusted local text attachment,
   with the normal record retention and backup rules. Web research, remote
   model use, MCP and external connectors are disallowed with attachments.
4. Close the window to retain the local profile. **Forget profile** removes
   its local data after confirmation. To revoke a login at the provider,
   sign out there first. Delete jobs separately to remove saved excerpts.

## Boundaries

No model tools can drive this profile. There is no password entry API,
cookie import, profile export, automatic page capture or transfer from
an existing browser. The public research guest remains separate. Treat the
preview as untrusted site-provided text. Never include secrets in it. The
browser itself uses ordinary local machine networking and native profile
storage. Application vault encryption does not cover Chromium files.
Work backups exclude the private-sites directory.

The profile is for a trusted single site. The Playwright request filter
permits the configured origin, blocks WebSockets and disables service workers
and downloads. This is not a network sandbox. Redirects and native browser
traffic require OS-level networking controls. Third-party login, external
resources, popup flows, hardware keys and some sites may not work.
Close the browser after use. The dashboard closes idle open profiles after
30 minutes during normal operation. The integration test uses a local test
site and synthetic account under Xvfb and requires no provider credentials.

# kevin-email

Kevin Email is a self-hosted email app with Kevin, your own AI assistant,
built in. It is a Flutter app for Android and the web, in front of a small
Python mail service that runs next to Kevin. Gmail and any IMAP server work
today.

Kevin runs on your own model and never on a cloud AI. He sums up threads,
suggests replies, helps write and proofread, sorts the inbox, and screens
for spam and phishing. Mail is kept encrypted on your server, and the whole
thing is meant for your home network and VPN only.

To run it, turn on Kevin Email in the Helm chart in
[kevin-deploy](https://github.com/kevin-the-llm/kevin-deploy). This repo is
for reading, changing and building the app and the service.

**Status:** the mail service and the app are complete and tested. The app
signs in to your server and shows your real mail.

| Folder | What |
| --- | --- |
| `server/` | The mail service (`kevinmail`): IMAP sync, the encrypted store, the API, Kevin and the safety rules |
| `app/` | The Flutter app |
| `web/` | The image that serves the app's web build |
| `shared/api/` | The API between the app and the service (OpenAPI), with example JSON |
| `shared/fixtures/mail/` | Test mail, including phishing and prompt injection |
| `docs/` | The threat model |

## How the app finds the service

A person signs in with their Kevin (LibreChat) login. They type Kevin's
address once, like `kevin.example.com`, and the app asks that server where
the mail service is: it reads `https://kevin.example.com/.well-known/kevin`
and uses the `mail` address in it (kevin-server 0.3.0 and the kevin-deploy
chart 0.5.0 publish that file). The app never guesses a host name. Sign-in
says so if the server lists no mail service. The service asks LibreChat
whose login it is, and only addresses in `KEVINMAIL_OWNERS` get mail.

On an Android phone where another Kevin app is signed in, this one opens
signed in, and signing out signs out all of them
([kevin-shared-login](https://github.com/kevin-the-llm/kevin-shared-login)).

**No server yet?** The sign-in screen has **Try the demo**: an inbox of
made-up mail that needs no server and sends nothing. Google Play's
reviewers use it too. The demo is not kept, so the next start shows
sign-in again.

The Android app trusts the usual public certificate authorities. If your
server uses its own CA, either:

- install that CA on the phone (Android settings, Security, Install a
  certificate, **CA certificate**), then on the sign-in screen turn on
  **Trust certificates installed on this phone**; or
- put its certificate in `app/assets/server_ca.crt`, list it under
  `assets:` in `app/pubspec.yaml`, and build the app yourself. A bundled CA
  always wins.

The app then trusts those CAs and nothing else.

The web app is served from the mail host itself, so it needs no address.
The ingress sends `/v1/` to the mail service and everything else to the
`kevin-mail-web` image. That image passes sign-in calls at `/kevin/api/auth/`
to LibreChat at `KEVIN_CHAT_URL` (default `http://librechat:3080`), so the
login cookie belongs to the mail host. The image writes its nginx config at
start, so `/etc/nginx/conf.d` must be writable (an `emptyDir` will do).

## Mail service settings

Every setting is an environment variable.

| Variable | Meaning |
| --- | --- |
| `KEVINMAIL_CHAT_URL` | LibreChat, to check logins |
| `KEVINMAIL_OWNERS` | Whole email addresses allowed to use mail, comma-separated. A person's mail is kept under their whole address |
| `KEVINMAIL_STORE_KEY` | The store's encryption key. Make one with `python -m kevinmail.store.crypto` |
| `KEVINMAIL_LIBRECHAT_URL`, `KEVINMAIL_LIBRECHAT_EMAIL`, `KEVINMAIL_LIBRECHAT_PASSWORD` | Kevin's own LibreChat login for the service. It needs the tool-less `mail-helper` entry only |
| `KEVINMAIL_OLLAMA_URL` | Optional. For a graphics card that Kevin shares with another program, when Ollama keeps Kevin's model loaded (`OLLAMA_KEEP_ALIVE=-1`): while Ollama has no model in memory, checks of new mail wait, at most 15 minutes. Taps never wait |
| `KEVINMAIL_INBOX_URL`, `KEVINMAIL_INBOX_SECRET` | Optional: Kevin's inbox (a part of kevin-server) and the secret Kevin's services share. With it, each person can turn on **Kevin's memory** in Settings, and Kevin makes memories and reminders of their new mail. It is off until they do |
| `KEVINMAIL_SERVICE_SECRET` | Optional: the secret Kevin's services share. With it, Kevin's morning summary can ask which mail needs a person. It gets a count, up to three names and a few of Kevin's words, for each person whose **Daily briefing** is on. Kevin's main chat can also put a person's question to their inbox: Kevin reads the emails here, without tools, and the chat gets his short answer and who it came from |
| `KEVINMAIL_CALENDAR_URL`, `KEVINMAIL_CALENDAR_SECRET` | Optional: [Kevin Calendar](https://github.com/kevin-the-llm/kevin-calendar)'s address in the cluster and its `KEVINCAL_SERVICE_SECRET`. With them, invitations in mail show **Yes**, **Maybe** and **No**, and go to the person's calendar once they passed their spam check |
| `KEVINMAIL_CA_FILE` | Optional: a CA file for LibreChat, if its certificate is not public |
| `KEVINMAIL_TZ` | Your time zone, default `TZ`, then UTC |
| `KEVINMAIL_CALENDAR_WEB_URL` | Optional: where a browser opens Kevin Calendar, such as `https://calendar.example.com`. With it, mail with a flight, stay, table or ticket shows **Add to calendar**, which opens the calendar with the event filled in. Nothing is added until the person saves it there |
| `KEVINMAIL_TASKS_URL`, `KEVINMAIL_TASKS_SECRET`, `KEVINMAIL_WEBSITE` | Optional: Kevin Tasks, the secret Kevin's services share, and where a browser opens this service, like `https://mail.example.com`. With them, an email has the button **Add to Kevin Tasks**, and the task links back to the email |
| `KEVINMAIL_VPN_NETS` | Your VPN's client networks, so Settings can say how a phone connected |
| `KEVINMAIL_TRUSTED_AUTHSERV` | Mail servers whose `Authentication-Results` are believed, besides Gmail's |
| `KEVINMAIL_HOST_ALLOWLIST` | Private mail hosts a person may add. Empty in production |
| `KEVINMAIL_GOOGLE_CLIENT_ID`, `KEVINMAIL_GOOGLE_CLIENT_SECRET` | Optional: this server's own client at Google, so Gmail can be added with Google's sign-in. Set both or none. See below |
| `KEVINMAIL_LOG_KEY` | Optional: the key that hides addresses in the logs |
| `KEVINMAIL_DB` | The store's file, default `/data/kevinmail.db` |
| `KEVINMAIL_DEBUG_DIR` | Where debug reports from the app are kept, default `debug-reports` next to the store's file |
| `KEVINMAIL_PORT`, `KEVINMAIL_METRICS_PORT` | The API (8080) and Prometheus `/metrics` (9100). `/metrics` has no login and names account ids: never publish 9100, and put 8080 behind your ingress (the kevin-deploy chart does both) |

## Log into Google

Gmail works with an app password and needs no setup. To use Google's own
sign-in instead, the server needs a client of its own at Google:

1. In [Google Cloud](https://console.cloud.google.com/), make a project and
   turn on the **Gmail API** and, to suggest Google contacts, the
   **People API**.
2. Under **Google Auth Platform**, choose **External** users, add the scopes
   `https://mail.google.com/` and
   `https://www.googleapis.com/auth/contacts.readonly`, and press **Publish app**. Google ends every
   sign-in after 7 days while the app is still in testing.
3. Make a client of the type **Web application**. It needs no addresses. Give
   its ID and secret to the server as `KEVINMAIL_GOOGLE_CLIENT_ID` and
   `KEVINMAIL_GOOGLE_CLIENT_SECRET`. Keep the secret in a Kubernetes Secret.
4. In the same project, make a client of the type **Android** for the app,
   with its package name and the SHA-1 of its signing certificate.

Google shows a warning that it has not checked the app, and lets at most 100
people use it. That is fine for a household.

An account that is there already switches to Google's sign-in and keeps its
mail. The person can then delete its app password at Google.

Google contacts are suggested under To, in the web app too, for people who
signed in with Google and allowed it. Who signed in with Google before this
logs in once more in the Android app: Settings, **Contacts**, **Log into
Google**.

## Older mail

A new account shows its newest 5,000 messages of each folder first. Older mail
follows in the background, newest first, at about 1 GB a day, because Gmail
suspends an account that downloads more than 2.5 GB a day. It stops while the
volume has less than 1 GB free, so give the volume room for the whole mailbox.

## Debug reports

Settings has **Send debug logs**, and after a crash the app asks once
whether to send one. The report is the app's own log: event names, error
kinds and stack traces, never mail words, addresses or subjects. The person
sees every line first and can add a note. The service keeps the newest 50
reports as plain JSON files in `KEVINMAIL_DEBUG_DIR`, asks Kevin what went
wrong, and shows his answer in the app. To read them on the server:

    kubectl -n kevin exec deploy/<mail deployment> -- ls -t /data/debug-reports
    kubectl -n kevin exec deploy/<mail deployment> -- cat /data/debug-reports/<id>.json

`GET /v1/debug-reports` lists a person's own reports with their login.

## Upgrading to 0.2.0

A person's mail used to be kept under the part of their address before the
`@`. It is now kept under the whole address, so `sam@old.example` and
`sam@new.example` never share a mailbox.

- The mail service moves the mail of everyone in `KEVINMAIL_OWNERS` when it
  first starts on 0.2.0. It copies the store into a new file, so the volume
  needs room for a second copy while it runs.
- The old file stays beside the new one as `kevinmail.db.before-owner-move`.
  Delete it once mail looks right.
- Two listed people who shared one old key cannot be told apart, so their
  mail is not moved. Add their accounts again.

## Tests

    scripts/test-server.sh       # the service, in its own Python image (needs Docker)
    scripts/validate-app.sh      # the app; needs Flutter 3.50 (app/tool/install_flutter.sh)

## Images and releases

`scripts/build-images.sh VERSION` builds `kevin-mail` and `kevin-mail-web`.

Releases are automatic. PR titles are Conventional Commits, and release-please
keeps a release PR open that bumps `VERSION` and writes `CHANGELOG.md`
from them:

- `fix: ...` and `feat: ...` go in the changelog, and F-Droid shows them as
  "What's new". Write them for the people who use the app.
- `ci:`, `chore:`, `docs:`, `test:` and `refactor:` stay out of the changelog
  and make no release.

When that PR merges, the release workflow tests,
publishes `ghcr.io/kevin-the-llm/kevin-mail:<version>` and
`kevin-mail-web:<version>`, and creates the GitHub release `v<version>` with
a signed APK on it, and a signed app bundle (`.aab`) for Google Play.

Both are signed with the release key in four repository secrets:
`ANDROID_SIGNING_KEYSTORE_BASE64` (the keystore file, base64),
`ANDROID_SIGNING_STORE_PASSWORD`, `ANDROID_SIGNING_KEY_ALIAS` and
`ANDROID_SIGNING_KEY_PASSWORD`. Without them the release has the images
only.

After the release, the workflow starts the Publish workflow in
[kevin-the-llm/fdroid](https://github.com/kevin-the-llm/fdroid), so the F-Droid
repo offers the new APK within minutes. It signs in as the release bot, a
GitHub App installed on `fdroid` with only Actions read and write, from the
secrets `RELEASE_BOT_CLIENT_ID` and `RELEASE_BOT_PRIVATE_KEY`. Without them
the F-Droid repo picks up the release at its next six-hourly run.

## License

Apache License 2.0. See [LICENSE](LICENSE).

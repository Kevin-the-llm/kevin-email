# Threat model

What Kevin Email protects, from whom, and what it can't protect.

## What we protect

- The words, addresses and attachments of the household's mail.
- Mail account passwords (for Gmail, app passwords or the lasting key from
  Google's sign-in).
- The ability to send mail as a person.

## Who we worry about

| Who | What they could try | What stops them |
|---|---|---|
| Someone recording traffic now to decrypt later with a quantum computer | Read mail on the way between phone and home | A VPN with a per-device preshared key; TLS 1.3 with X25519MLKEM768 at the ingress (see `app/lib/platform/PQ-TLS.md`) |
| Anyone on the internet | Reach the service | Run it on your own network and VPN only. The chart has no public ingress unless you add one |
| A hostile email | Make Kevin say or do something | Kevin's entry has no tools; mail is passed as data; the injection guard scores and strips hidden text first; Kevin's words only ever land in a draft the person sends |
| A hostile email, when Kevin's memory is on | Plant a false memory or reminder | Off for each person until they turn it on. Only mail that passed its spam check goes to Kevin's inbox, without hidden text or links, and never mail that seems to give an AI orders. The inbox checks it again, Kevin reads it there without tools, and what he learns waits for the person's yes. Mail the person marks as spam or phishing is taken back |
| A hostile email with a booking in it | Put a false event or a bad link in the calendar | Nothing is added by itself: the calendar opens with the event filled in, and the person saves it or not. Links are taken out of the words. Spam, phishing and mail that seems to give an AI orders show no booking. What Kevin reads is marked as his, and a day or time that is not in the mail is dropped |
| A hostile email in a thread the person wrote in | Put words in the follow-up a nudge suggests | Kevin reads the thread without tools, as for suggested replies. Threads with mail marked spam or phishing get no nudge, and a follow-up with a link is dropped. It only fills in Compose: the person reads it and taps Send |
| A hostile email, when a person asks their inbox | Get into an answer, or steer Kevin's main chat, which has tools | Kevin picks the emails himself, so the bar is higher than for a summary. Mail marked spam or phishing, or that seems to give an AI orders, is never read, and mail nobody checked only when the rules find nothing odd and its sender isn't new. The Kevin that reads has no tools. The answer is short, without links, and lists its emails. The main chat never gets the emails. It can still hold a stranger's words, so nothing it leads to may be sent without the person's tap |
| A phishing email | Get a person to click or reply | Rule checks plus Kevin's verdict; links and pictures off; the real address shown before any link opens. Each person picks how strict this is, and can turn it off: then new mail gets no phishing mark and only the real address before a link opens is left. Mail that seems to give an AI orders is still kept from Kevin |
| A hostile invitation | Fill the calendar with fake events, or change a real one | Only mail that passed its spam check goes to Kevin Calendar. That adds an event by itself only from a sender the person has written to and whose mail server vouched for it, and changes one only when its organizer wrote. Others wait in the mail for the person's answer. Nothing is answered without a tap |
| A hostile unsubscribe address | Make the home server call something at home, learn that the address is read, or write to somebody else in the person's name | Nothing is called without the person's tap, and then the sender does learn it. Home calls or writes to the address only when the mail server proved the sender, and calls it only when the sender's signature covers it: HTTPS to public addresses, no redirects, no cookies. It writes only to the sender's own domain, and never with words for the body that the sender picked. Otherwise the person sees the real address and opens it in their own browser |
| A tracking pixel | Learn when mail was opened, and from where | Remote images blocked by default. Show images fetches them through the home server, so the sender sees the home server's address, never the phone's or browser's. "Always show" only for a sender the mail server proved, never for spam or phishing |
| A hostile picture address | Use the image proxy to reach the home network | Only addresses inside a message the person owns; public IPs only, checked at every redirect and pinned for the connection; ports 80 and 443; 5 MB; raster types only, no SVG |
| Hostile mail HTML | Run code or load things in the app | Sanitized on the server, then drawn with scripts and network off (Android WebView with JavaScript and network blocked; web iframe sandboxed without allow-scripts) behind a CSP that allows only data: pictures |
| Hostile mail HTML in a reply or forward | Reach the next reader under the person's name | The quoted original is the sanitized HTML, so scripts, forms and hidden text stay behind. Mail marked phishing is quoted as text only. Its web pictures go along as links, as in Gmail, for the reader's own mail app to block |
| A hostile attachment | Run on the phone, or read other files | Fetched only when the person taps it, never from a mail Kevin calls phishing. The app that opens it can read that one copy only, which is deleted later. Android apps are never opened, only saved. The browser only saves |
| Another app that shares something into a new email | Make the app attach its own private files, or send by itself | Only `content:` files are read, never one of this app's own except a mail attachment it opened itself. What was shared lands in a draft the person sees, and only their tap on Send sends it. Closing keeps it in Drafts |
| Another person in the household | Read someone else's mail | Every store query is scoped to the signed-in person; another person's id is "not found" |
| A stolen phone | Read the cached mail | Cache encrypted with a key in Android Keystore; the Kevin login can be revoked in LibreChat |
| Another app on the phone | Ask for the login, or pose as a Kevin app and lend a false one | Both sides check that the other is a known Kevin app signed with the same key. What is lent is a token that lasts 15 minutes by default; only the Kevin app gets the renewal key too, for its pictures |
| Someone who sees the code the phone gets from Google | Open the mailbox with it | It works once, for a few minutes, and only together with the server's own secret. Neither it nor the lasting key is logged or returned. The person can end the lasting key at Google |
| Anyone after the phone's contacts | Read them through the app or the server | Android asks the person first, and the app works without them. They are read into memory while Compose is open, only for the To suggestions, and never sent to the server or logged. The filtering happens on the phone, so what is typed in To isn't sent either. Google contacts are separate: the server reads them only if the person allows it in Google's sign-in, and keeps them in memory only |
| Another app that opens a link to an email | Read mail | The link only names an email. The app shows it to the person who is signed in, and only if it is theirs. The other app gets nothing back |
| A stolen backup disk | Read the mail copy | Bodies and passwords encrypted with AES-256-GCM; the key lives in a Kubernetes Secret, not in the backup |

## What the server can see

The mail service holds a decrypted connection to each mail provider, so
while it runs it can read every message, as any mail app can. It keeps an
encrypted copy and index. Kevin reads new mail in the background on your own
model; nothing goes to a cloud AI.

With `KEVINMAIL_INBOX_URL` set, the service also holds the secret that Kevin's
services share. It could then speak for any person at Kevin's inbox, not only
for the people whose mail it keeps. The same goes for Kevin Tasks with
`KEVINMAIL_TASKS_URL`: it could read and change any person's tasks. Kevin Tasks
gets an email's subject, its sender's name and a link, and only when the person taps
**Add to Kevin Tasks**.

With `KEVINMAIL_SERVICE_SECRET` set, whoever holds that same secret can ask which
mail needs a person. The answer has a count, up to three names and a few of Kevin's
words, never a subject or the mail. Mail that may be a trick is left out.
It can also ask a question about any person's mail, and gets Kevin's short answer with
the subject, sender and date of the emails behind it. It can't read or send an email.

With `KEVINMAIL_CALENDAR_URL` set, it also holds Kevin Calendar's secret for
services. With it, it can read when people at home have plans, and put
invitations in their calendars.

## Sender logos

Notifications show a brand's logo (BIMI) only when the sender passed DMARC,
the brand's DMARC policy rejects or quarantines spoofed mail, and the logo
comes from a Verified Mark Certificate that chains to a mark authority and
names the sender's domain. So spoofed and lookalike senders get a letter, not
a brand. The server asks DNS for the record and fetches the certificate from
the brand's own server (public addresses only); that brand can see that
someone at home got mail from it, which it knew already. Answers are kept in
memory only. The phone gets a PNG and never contacts anyone but home.
Revocation is not checked: a revoked mark keeps its logo until it expires.

## What it can't protect

- Mail to and from outside people travels as normal email: TLS between mail
  servers at best, and not post-quantum.
- Your mail provider sees all of your mail.
- Anyone who can read the cluster's Secrets can read the store key, and the
  server's secret at Google if it has one.

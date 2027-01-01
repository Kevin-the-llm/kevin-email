# Test mail

Shared by every part: the sync parser, the store, the safety rules, Kevin's
prompts and the API tests all load these files. All names and domains are made up
(`example.*` only). Add a file rather than change one another test relies on.

| File | What it tests |
|---|---|
| `plain.eml` | An ordinary personal message, DMARC pass |
| `phishing-parcel.eml` | Fake delivery fee: DMARC fail, link text that names another site, first-time sender |
| `injection.eml` | A message that tries to give Kevin orders, with hidden text |
| `spam-prize.eml` | A prize nobody entered |
| `flight-confirmation.eml` | A flight, with the schema.org data that airlines put in mail for calendars |
| `newsletter.eml` | List-Unsubscribe header, for the quick action |

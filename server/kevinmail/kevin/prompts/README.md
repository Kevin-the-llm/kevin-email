# Kevin's prompts for mail

One file per feature. `kevin/prompts.py` fills the `$names` with
`string.Template`; the mail itself only ever goes in through `$mail`, already
fenced and cleaned (every line of a message starts with `| `, and `<` `>`
become `‹` `›`, so a message can neither close the fence nor fake one of our
lines).

| File | Feature | Kevin answers with |
|---|---|---|
| `fence.txt` | goes before every mail block | |
| `summary.txt` | Sum up | up to 5 `- ` points, then `ASKS YOU:` |
| `replies.txt` | Suggested replies | 3 lines |
| `write.txt` | Help me write: Write | the email body |
| `rewrite.txt` | Shorter, Friendlier, More formal | the email body |
| `booking.txt` | Add to calendar | `NONE`, or nine lines for each booking |
| `proofread.txt` | Proofread | a JSON list of fixes |
| `ask_words.txt` | Ask your inbox: what to search for (holds no mail) | one line of words with commas |
| `ask.txt` | Ask your inbox: the answer | the answer, then `MESSAGES:` with their numbers, or `NOT FOUND` |
| `crash.txt` | Debug logs the app sent | a few plain lines on what went wrong |
| `screen.txt` | Spam and phishing (background) | `OK`, `SPAM` or `PHISHING`, then `WHY:` |
| `triage.txt` | Needs you / Can wait (background) | `NEEDS_YOU` or `CAN_WAIT`, `WHY:`, `TODO:` |
| `follow_up.txt` | Nudges for unanswered mail (background) | `WAITING` or `DONE`, `WHY:`, `FOLLOW_UP:` |
| `briefing.txt` | Daily briefing (background) | up to 3 sentences |
| `mail-helper-system.txt` | The `mail-helper` entry's own prompt in LibreChat (the kevin-deploy chart puts it in `librechat.yaml`) | |

Change a prompt, then run the eval set (`server/tests/eval_kevin.py`
against the real model) before it ships. Its pass mark is in that file.

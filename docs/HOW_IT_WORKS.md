### What it does

Deadlines are spread over Canvas assignments, syllabi, announcements and calendars. This app reads them and shows the week: what is due soonest, the bigger work coming up, and what is further out. Tap a line for why it ranks there, and the syllabus quote when the date came from one. A date found only in a syllabus is labelled "only in the syllabus, may be wrong": syllabi are often out of date, so check it on Canvas or with the instructor.

**The model reads the messy text; code owns dates, order and links.**

### agent = loop + prompt + tools

The structure from class, and nothing more: a **loop** calls the model, runs the tools it asks for, and stops when it submits the plan or hits a cap; one fixed **prompt**; and **tools**.

| Tool | What it does |
|---|---|
| `list_courses`, `get_assignments` | course data from Canvas, read-only |
| `get_syllabus` | a course's syllabus (page, or a PDF/Word file named "syllabus") |
| `add_syllabus_deadline` | the model quotes a syllabus line; **code** checks the quote is really there and reads the date itself |
| `get_announcements`, `get_calendar` | context: announcements, class sessions and your own calendar |
| `rank_priorities` | **code**: the same order every time, from dates, points and the kind of work |
| `get_item_details` | an assignment's instructions |
| `submit_plan` | the model's one-line reason per item (marked 🤖) |

{{CODE_MAP}}

### What is guaranteed, and what is best effort

- **Guaranteed by code:** the order, every date (from Canvas, or a syllabus line found word for word: the line is really there, but the syllabus itself may be out of date), every link, and what is done. Nothing the model reads can change them. The week card holds no model text.
- **Best effort:** spotting text aimed at an AI (including text hidden from readers), and removing model text that claims something was sent or submitted. Either way, such text cannot change a date, the order or what is done. **Under the hood → Checks on your data** shows what was caught in the data on screen.

### The chat

**Ask about your courses** (right; on a phone, under the plan) answers from the data the plan read: assignments, syllabus text, announcements, calendar and the plan itself; nothing new is fetched. Code finds the closest sources (name a course to search only that course) and always adds this week's plan, the next 14 days of deadlines, the latest announcements and the next 7 days of your calendar; the AI answers in a few sentences citing them as [S3], and code writes the source list and links. **It is an AI and can be wrong**: check the sources. It has no tools, so text in a course cannot make it act; links and addresses are removed from its answers. Questions count against the same daily caps as the AI plan; without the AI it lists the closest sources.

### Your data and limits

- <!-- connect -->A fictional student by default. *My Canvas* is optional: paste a token once and your browser remembers the connection, encrypted with a key only this server has, until the token expires (Disconnect forgets it on this browser; deleting the token in Canvas ends it everywhere); the server stores nothing, and the app only reads (GET) from Canvas. The Quick plan runs on this server only; the AI plan sends your course text and, if you added a calendar link, your event titles (never the token or the link) to the model; a chat question sends the course text that matches it, this week's plan, the next 14 days of deadlines, the latest announcements and the next 7 days of your calendar (your own events only while that switch is on, never their location), also after a Quick plan.<!-- /connect --><!-- locked -->The demo uses fictional data only; your edits stay in your session.<!-- /locked --> No email is ever sent.
- **Caps** on every AI run (model calls, tool calls, dollars, time) and on the app's shared key per day. Data someone already ran replays at $0. If the AI fails or hits a cap, you still get the plan computed by code.

### Try it here, keep it in your own Claude

This site is the free trial. **Set it up in my Claude** hands the setup to your own Claude Code with one click: your courses in a Google Drive folder by course, updated in the background, and a Claude that can answer anything about them. Nothing runs until you read the prompt and press Enter.

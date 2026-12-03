### What it does

Deadlines are spread over Canvas assignments, syllabi, announcements and calendars, and some exist only in a syllabus. This app reads all of them and shows the week: what is due soonest, the bigger work coming up, and what is further out. Tap a line for why it ranks there, its share of the grade, a line from its instructions, and the syllabus quote when the date came from one.

**The model reads the messy text; code owns dates, order and links.**

### agent = loop + prompt + tools

The structure from class, and nothing more: a **loop** calls the model, runs the tools it asks for, and stops when it submits the plan or hits a cap; one fixed **prompt**; and **tools**.

| Tool | What it does |
|---|---|
| `list_courses`, `get_assignments` | course data from Canvas, read-only |
| `get_syllabus` | a course's syllabus (page, or a PDF/Word file named "syllabus") |
| `add_syllabus_deadline` | the model quotes a syllabus line; **code** checks the quote is really there and reads the date itself |
| `get_announcements`, `get_calendar` | context: announcements, class sessions and your own calendar |
| `rank_priorities` | **code**: the same order every time, from dates, each item's share of the course grade (computed from Canvas group weights or points; the points alone when Canvas does not say) and the kind of work |
| `get_item_details` | an assignment's instructions, for a useful first step |
| `submit_plan` | the model's one-line reason and first step per item (marked 🤖; a first step is kept only when it quotes the item's instructions) |

{{CODE_MAP}}

### What is guaranteed, and what is best effort

- **Guaranteed by code:** the order, every date (from Canvas, or a syllabus line found word for word), every link, and what is done. Nothing the model reads can change them. The week card holds no model text.
- **Best effort:** spotting text aimed at an AI (including text hidden from readers), and removing model text that claims something was sent or submitted. Either way, such text cannot change a date, the order or what is done. **Under the hood → Checks on your data** shows what was caught in the data on screen.

### Your data and limits

- <!-- connect -->A fictional student by default. *My Canvas* is optional: paste a token once and your browser remembers the connection, encrypted with a key only this server has, until the token expires or you press Disconnect; the server stores nothing, and the app only reads (GET) from Canvas. The Quick plan runs on this server only; the AI plan sends your course text (never the token) to the model.<!-- /connect --><!-- locked -->The demo uses fictional data only; your edits stay in your session.<!-- /locked --> No email is ever sent.
- **Caps** on every AI run (model calls, tool calls, dollars, time) and on the app's shared key per day. Data someone already ran replays at $0. If the AI fails or hits a cap, you still get the plan computed by code.

### Try it here, keep it in your own Claude

This site is the free trial. **Set it up in my Claude** hands the setup to your own Claude Code with one click: your courses in a Google Drive folder by course, updated in the background, and a Claude that can answer anything about them. Nothing runs until you read the prompt and press Enter.

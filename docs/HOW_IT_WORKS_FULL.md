### The problem

A student with 8 courses has deadlines in 8 places: Canvas assignments, syllabus PDFs (exams, case discussions, project milestones that are never posted as assignments), announcements, and calendar events. Canvas' calendar feed has lectures but misses most of that. Today you open every course, download files, and rebuild the picture by hand, every week, then copy it into your calendar and your to-do list.

### What this does instead

It connects the four places a student keeps moving between: **Canvas, your files, your calendar and your inbox**. The agent reads every course on its own, finds the deadlines (including the ones only in a syllabus), ranks what to do now with a fixed scoring rule, and explains each priority with a concrete first step.

- **Priorities:** the week at a glance (Priorities by <day>, Important, not urgent, Exam dates), each line opening its details. Check in with one sentence: "done with problem set 6" takes it off the list; "essay draft by Friday" sets your own deadline.
- **Calendar:** every deadline, class session and event for the next two weeks, plus the deadlines you set yourself, as one `.ics` file for Outlook, Google or Apple Calendar.
- **Make it automatic:** describe your schedule in one sentence ("every Sunday at 6pm") and get your own GitHub Actions schedule, in your own private copy of this project: the priorities email with the calendar file attached, and optionally a copy of your Canvas files in Google Drive. Nothing is stored on this site.

### agent = loop + prompt + tools

| Tool | What it does |
|---|---|
| `list_courses`, `get_assignments` | Canvas API, GET calls only (or the demo student) |
| `get_syllabus` | Canvas syllabus page, or the syllabus PDF parsed with pypdf |
| `add_syllabus_deadline` | the model quotes a syllabus line; **code** checks that the quote really is in the syllabus and reads the date from it |
| `get_announcements` | recent announcements, scanned for injected instructions |
| `get_calendar` | Canvas calendar events + your own calendar link (ICS, with RRULE expansion) |
| `rank_priorities` | **deterministic scorer**: lead time by type of work, points, and how close the date is |
| `get_item_details` | assignment description, to write a useful first step |
| `submit_plan` | the model's summary and notes; the app renders dates, links and order from data |

The model chooses which tools to call and writes the explanations. It never sets the order, a due date, a link or an email address (those come from data), and has no tool that sends anything. Check-ins are read by code, not by the model.

### Safety rules built in

- **GET-only Canvas calls.** A Canvas token carries your full permissions, so give it a short expiry and delete it after; it stays in this session's memory (never stored on the server, never logged); your browser keeps it in one encrypted cookie so you paste it once, until it expires or you Disconnect. Check-ins and your own deadlines also live only in your session.
- **Untrusted text** (announcements, descriptions, syllabi) is wrapped and scanned, including text hidden from human readers. Flagging is best effort; the guarantee is structural: order, dates, links, done-state and the recipient come from code.
- **Email** is never typed in: this site sends real email only to the addresses on its owner's allow-list, after you read the exact preview and press Send. Everyone else downloads the plan, or sets up the automatic email in their own copy. Without the owner passcode, the demo only fills an outbox.
- **Caps** per run (model calls, tool calls, dollars, seconds), per session and per day, so no input and no visitor can run up the bill.
- **Fallback**: if the model fails or hits a cap, you still get a plan computed by code from the Canvas data (without syllabus-only deadlines).

### Try to break it

Use **Under the hood → Demo data**: add an announcement with hidden instructions, move a due date to 11:59 PM, mark work submitted, or paste a whole new semester. Then press **AI plan** on the **Priorities** tab and check **Under the hood → Trace**.

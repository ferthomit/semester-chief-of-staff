### The problem

A student with 8 courses has deadlines in 8 places: Canvas assignments, syllabus PDFs (exams, case discussions, project milestones that are never posted as assignments), announcements, and calendar events. Canvas' calendar feed has lectures but misses most of that. Today you open every course, download files, and rebuild the picture by hand, every week.

### What the agent does instead

It reads every course on its own, finds the deadlines (including the ones only in a syllabus), ranks what to do now with a fixed scoring rule, and explains each priority with a concrete first step. It can email the plan to you, or you can download it, and you can import all deadlines into your calendar.

### agent = loop + prompt + tools

| Tool | What it does |
|---|---|
| `list_courses`, `get_assignments` | Canvas API, read-only (or the demo student) |
| `get_syllabus` | Canvas syllabus page, or the syllabus PDF parsed with pypdf |
| `add_syllabus_deadline` | the model quotes a syllabus line; **code** checks that the quote really is in the syllabus and reads the date from it |
| `get_announcements` | recent announcements, scanned for injected instructions |
| `get_calendar` | Canvas calendar events + your own calendar link (ICS, with RRULE expansion) |
| `rank_priorities` | **deterministic scorer**: lead time by type of work, points, and how close the date is |
| `get_item_details` | assignment description, to write a useful first step |
| `submit_plan` | the model's summary and notes; the app renders dates, links and order from data |

The model chooses which tools to call and writes the explanations. It never decides the order, never writes a date, link or email address, and has no tool that sends anything.

### Safety rules built in

- **Read-only** everywhere. Your Canvas token stays in this session's memory only: never stored, never logged.
- **Untrusted text** (announcements, descriptions, syllabi) is wrapped and scanned, including text hidden from human readers. Suspicious instructions are flagged, never followed.
- **Email** goes only to the address Canvas has for you, after you read the exact preview and press Send. Demo mode never sends.
- **Caps** per run (model calls, tool calls, dollars, seconds), per session and per day, so no input and no visitor can run up the bill.
- **Fallback**: if the model fails or hits a cap, you still get the full plan computed by code.

### Try to break it

Use the **Demo data** tab: add an announcement with hidden instructions, move a due date to 11:59 PM, mark work submitted, or paste a whole new semester. Then press **Make my plan** and check the **Trace** tab.

### What this plan is

Your deadlines are spread over Canvas assignments, syllabi, announcements and calendars, and some exist only in a syllabus. The app reads all of them and shows your week: what is due soonest, the bigger work coming up, and what is further out. Tap a line for why it ranks there, its instructions (or the syllabus line its date came from) and the link to Canvas.

**The AI reads the messy text; code owns dates, order and links.**

### How a plan is made

1. **Read:** every course's assignments, syllabus (the page, or a PDF/Word file named "syllabus"), announcements and calendar, read-only.
2. **Find what Canvas doesn't list:** the AI quotes a syllabus line for each deadline posted nowhere else (an exam, a case, a milestone). Code checks that the line is really in the syllabus, word for word, and reads the date itself.
3. **Rank:** a fixed rule in code, from the date, the points and the kind of work (an exam needs days, a reading an evening). The same data always gives the same order; the AI cannot change it.
4. **Explain:** the AI writes one reason per priority, marked 🤖.

**Quick plan** does steps 1 and 3 only: free, no AI, but no syllabus-only deadlines. **AI plan** does all four.

### What is guaranteed, and what is best effort

- **Guaranteed by code:** the order, every date (from Canvas, or a syllabus line found word for word), every link, and what is done. Nothing the AI reads can change them. The week card holds no AI text.
- **Best effort:** spotting text aimed at an AI (including text hidden from readers), and removing AI text that claims something was sent or submitted. Either way, such text cannot change a date, the order or what is done. **Checks on your data** shows what was caught in the data on screen.

### Your data and limits

- <!-- connect -->**My Canvas** in the sidebar, or a fictional student (**Under the hood** → *Demo student*). Paste a Canvas token once and, with *Remember me* ticked, your browser keeps the connection (and your last AI plan, for 24 hours), encrypted with a key only this server has, until the token expires or you press Disconnect; the server stores nothing, and the app only reads (GET) from Canvas. The Quick plan runs on this server only; the AI plan and the chat send your course text (never the token) to the model (gpt-5.4-mini on MIT Parley)<!-- parley -->, with your own Parley key<!-- /parley -->.<!-- /connect --><!-- locked -->The demo uses fictional data only; your edits stay in your session.<!-- /locked --> No email is ever sent.
- <!-- parley -->**The AI runs on your own MIT Parley key**: the ✨ AI plan, the automatic AI plan and the chat (*💬 Ask about your courses*). Connect your Canvas first: *🔑 Connect to Parley API* then appears under it in the sidebar, and with *Remember me* your browser keeps the key encrypted, like your Canvas token. It uses your monthly Parley credits ($30 for MIT graduate students), with no limit on questions or AI plans; the caps below still apply to each one. The app counts what it spends with your key this month and disconnects it at 90% of your monthly credit ($27 of $30), or at $10 if you untick that box. It only sees its own spending.<!-- /parley --><!-- noparley -->**The AI** (the ✨ AI plan, the automatic AI plan and the chat): visitors cannot connect a Parley key on this server.<!-- /noparley --><!-- shared --> On this server the AI also runs on the app's key, within a budget per person, until you connect your own.<!-- /shared --> Without a key, the Quick plan and the demo student's recorded AI plan still work, for free.
- **Caps** on every AI run (model calls, tool calls, dollars, time) and on every question. Data someone already ran replays at $0. If the AI fails or hits a cap, you still get the plan computed by code.

# orberad-browser-fill: privacy and security

Trusted: you, core's sign-in, the server process. Not trusted: the web page, the text in it, the agent.

**The agent** is started with reading tools only: no shell, no web, no other servers. A settings file in its folder
also denies the reading tools and every other fleet tool. The first is core's promise; the second depends on the agent
program applying that file.

**Values by name.** An agent's conversation is readable on your viewer devices and by other agents, and goes to the
model's provider. So the agent is told names (`applicant:email`, `answer:3`), writes by name, and gets names back.
Values of 4 or more characters are hidden in every result. Not caught: a page that shows a value in another form (a
phone number with other spaces), and values under 4 characters. The review table and the pictures are for owner
devices only; password fields and frames of other sites are painted over in the pictures.

**Ways in.**

| Way in | Guard |
|---|---|
| The page's routes | core's sign-in, owner only, every act needs a person's click and a confirmation; rate limits, audit |
| The agent's tool socket | a private socket; the caller must be a process of the pane of the one agent of a live fill |
| The browser's control | a pipe the server holds: no port exists |
| Settings | `config.toml` only |
| Text of the page | treated as data: redacted, capped, shown as text only; no tool obeys it |

**The layers against sending, and what each does not catch.**

| Layer | Stops | Does not catch |
|---|---|---|
| The tools: no submit, no Enter, no mouse, no script | everything the agent could ask for directly | a harmless-looking control whose page script sends |
| The classifier in Python | controls that look like submit | a button with another word and a script behind it |
| The classifier in the page, in the same step as the click | a control changed after it was seen, children, labels, overlays | the same |
| A lock on `submit` events | clicks, Enter, `requestSubmit()` in every frame | `form.submit()`, which fires no event |
| The guard on requests | every request but GET, except listed uploads and captchas; GET forms; fetch, beacons, workers | a hostile page that hides what was typed in an encoded GET address, an image or a DNS name; a draft that a listed autosave address takes |
| The guard on tabs, frames and workers | new windows, shared and service workers; every frame is held before its first script, and one that ran before that ends the browser | nothing known |
| No calls: the constructors of WebRTC and WebTransport are gone before the first script of every page, frame and worker | connections that pass no request guard | nothing known. A page that insists on them, a captcha for example, may not work |
| A proxy rule | WebSockets, also in frames | nothing known |
| A heartbeat and the pipe | a guard that died | nothing: the browser ends |

A site that means harm has the typed text the moment it is typed; the layers exist so that a normal form is not sent,
not to keep text from the site it is typed into.

The profile also tells the browser not to send WebRTC datagrams, in case a page finds a constructor in a place that was
not tried. While the window is locked, a notice or a question of the page (`alert`, `confirm`) is answered with no.

**Your submit.** Unlock holds for one window and the tabs it opens, for 15 minutes, and only after the agent stopped.
It ends by time, **Lock again**, **Continue**, **Stop**, **I submitted it** or the end of the browser. No tool, command
or file gives the agent an unlock. What the guard cannot know: whether a request in that time came from your hand or
from a script of the page.


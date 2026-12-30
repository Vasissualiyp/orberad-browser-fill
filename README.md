# orberad-browser-fill

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

A plugin of [Orberad](https://github.com/Vasissualiyp/orberad): a visible browser fills in application
forms from your own profile. An agent types, you check, and **you submit**.

![The review of a filled form: a locked window, one empty required field, a picture of the page and the fields](docs/screenshots/review.png)

**Read this first.** This is not contained against a program of your own user that has a shell, another agent of yours
for example. Such a program can move the mouse on the display, read the state directory, change `config.toml` or read
the memory of the server. The agent that fills has no shell. See "Privacy and security".

## What it does

- Adds **Fill in the form** to the detail of an application in the `job-applications` plugin.
- Starts a browser held by the server, opens the application's page and one agent with reading tools only.
- The agent fills the fields and stops: the form is ready, or it needs you.
- You see pictures of the page and a table of every field, its value and where it came from.
- You press **Unlock the window**, press the form's own button yourself, then **I submitted it**. The application is
  then marked as applied, when its source offers that.

<p>
  <img src="docs/screenshots/form-picture.png" width="45%" alt="The picture of the filled page at full size">
  <img src="docs/screenshots/phone.png" width="24%" alt="The review on a phone">
</p>

The pictures show a made-up form on a local test server, made-up data and a stand-in agent.

### What it never does

- It does not submit. No function of it presses Enter, clicks a submit control or calls a form's submit.
- It does not log in, solve a captcha, or type a password or a one-time code. It refuses every such field.
- It does not invent answers. A required question nobody answered stops the fill and comes to you.

## What you need

- Orberad 1.13 or newer (below 2).
- The plugin [job-applications](https://github.com/Vasissualiyp/orberad-job-applications) (required), with a source whose
  applications have a page address (its normal source needs
  [command-bridge](https://github.com/Vasissualiyp/orberad-command-bridge) and a program of yours).
- Chromium or Google Chrome on the machine of the server.
- A server without a desktop also needs `Xvfb`. The remote view needs `x11vnc`, `websockify` and noVNC's files.
- An agent kind that can be started with reading tools only. Today that is Claude Code. Others are refused by core.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad).
2. Add the needed plugin, then this one:

   ```sh
   orberad plugin add https://github.com/Vasissualiyp/orberad-job-applications
   orberad plugin add https://github.com/Vasissualiyp/orberad-browser-fill
   ```

3. Set up job-applications so that it lists your applications
   ([its README](https://github.com/Vasissualiyp/orberad-job-applications#readme)). Then write your applicant file (below), `chmod 600` it, and name it in `~/.config/orberad/config.toml`:

   ```toml
   [plugins.browser-fill]
   applicant_file = "/home/alice/.config/orberad-browser-fill/applicant.json"
   ```

4. Run `orberad web restart`.
5. `orberad browser-fill check` says what is still missing. Then open an application: the button **Fill in the form** is
   in its detail.

**From a checkout** instead of `orberad plugin add`, name the directories in `config.toml`, then restart:

```toml
[plugins]
paths = ["/home/alice/src/orberad-job-applications", "/home/alice/src/orberad-browser-fill"]
```

**Update, switch off, remove:**

```sh
orberad plugin update browser-fill
orberad plugin disable browser-fill       # and: orberad plugin enable browser-fill
orberad plugin remove browser-fill        # keeps its settings and state; --purge deletes them
orberad web restart                # after any of these
```

A directory named in `paths` cannot be removed with `remove`: take it out of the file. See
[Plugins](https://github.com/Vasissualiyp/orberad/blob/main/docs/plugins.md).

## Use it

1. Open an application (page **Applications**) and press **Fill in the form**.
2. Check the page address, then **Start**.
3. Wait until it says **ready for you**. Read the table; empty required fields are red.
4. Press **Unlock the window**, press the form's button in the browser window, then **I submitted it**.

### The applicant file

A JSON file of your own, outside any repository, closed to everybody else (`chmod 600`). See
[docs/applicant.example.json](docs/applicant.example.json). It holds your name, contact details, links, work
authorisation, your EEO preference and standard answers to recurring questions. It must be a plain file (no link), at
most 64 KB. Keys that look like secrets (`password`, `token`, `code`, `ssn` and the like) are dropped.

## Settings

All in `config.toml`, under `[plugins.browser-fill]`. The web page cannot change any of them, and a hand-written
`settings.json` counts for nothing. A wrong value never allows more: `check` names it.

| Key | Default | Shown on the settings page | Meaning |
|---|---|---|---|
| `applicant_file` | none | no | your applicant file |
| `browser` | the first of chromium, chromium-browser, google-chrome-stable, google-chrome | yes | the browser program |
| `browser_args` | `[]` | no | up to 10 more arguments; none that opens a way in (remote debugging, user data dir, proxy, extensions, web security, browser features) |
| `display` | `""` | yes | `""`: a window on your desktop if the server has one, else an Xvfb. `"own"`: always an Xvfb |
| `kind`, `model` | core's default | yes | the agent |
| `view` | `false` | yes | the remote view of an Xvfb |
| `view_listen` | `"127.0.0.1"` | no | loopback or a private address; never a name, a wildcard or a public address |
| `view_port` | `6080` | no | the port of the remote view |
| `novnc_dir` | none | no | the folder of noVNC that holds `vnc.html` |
| `sites.<name>` | none | no | more sites, see below |

"Shown" values can be read by every signed-in device, viewers too.

### Sites

Greenhouse and Lever are built in. Add others yourself:

```toml
[plugins.browser-fill.sites.example]
hosts = ["forms.example.org"]
submit_selectors = ["#send"]                  # controls that send: never clicked
submit_paths = ["^/apply/[0-9]+/send/?$"]     # addresses that send: never requested while locked
allow_post = ["^/apply/[0-9]+/upload/?$"]     # POSTs that may pass: file uploads and drafts
upload_hosts = []                             # patterns of other hosts that take the files
query = ["id"]                                # query keys the page address may have
```

Paths and `upload_hosts` are regular expressions that start with `^` and end with `$`. A host is reached by https, or
is a loopback address with its port, reached by http. A site with a wrong key is left out whole.

### The remote view

For a server without a desktop: without it the agent can fill a form there, but you cannot reach the window to submit,
and the start sheet says so. Set `view = true` and `novnc_dir`. The page then offers **Show the remote view**: an
address and a password that is new at each start of the browser. VNC's own login is weak (8 characters) and the
connection is not encrypted. Keep it on loopback and use an SSH tunnel, or a private encrypted network. Whoever has the
password has the window.

## Privacy and security

- You and core's sign-in are trusted; the web page, its text and the agent are not.
- The agent has reading tools only: no shell, no web. It is told the names of your values, not the values.
- Only an owner device sees the review and the pictures. The person's click unlocks the window; no tool can.
- A site that means harm has the typed text the moment it is typed. The layers stop a normal form from being sent;
  they do not keep text from the site it is typed into.

What each layer stops and does not catch: [docs/security.md](docs/security.md).

## What to know

- One server of yours runs one browser. It ends when the server ends, and nothing stays of its profile.
- A fill that runs 45 minutes is stopped. A fill that waits for you is dropped after 7 days. Ended fills are deleted
  after 30 days, their pictures after 7.
- A note you send with **Continue** becomes part of the agent's conversation. Never write a password or a code in it.
- `orberad browser-fill status | fills | show ID | check`, each with `--json`. Inside an agent they are refused.

## Limits / not verified yet

- The built-in addresses of Greenhouse and Lever, their submit controls and upload paths, against the live sites.
- A run with a real model, and that the agent program applies the settings file of the agent's folder.
- The window on a real desktop (X11 or Wayland), and the remote view with real `x11vnc` and `websockify`.
- Google Chrome. The tests use Playwright's Chromium only.

## For other plugins

Rows of `job-applications` carry `x["browser-fill"] = {"known": bool, "id"?, "state"?}`: whether the page's site is
known, and the newest fill. Nothing else is offered.

## Development

With core installed with its `[dev]` extra in the current environment, and `orberad-job-applications` cloned beside this
repository (or named by `ORBERAD_JOB_APPLICATIONS`); tests that need it are skipped without it:

```
python -m pytest                      # browser tests need Playwright's Chromium and Xvfb
node --test tests/js/*.test.mjs
scripts/check lint                    # also: unit, js, e2e, fast
orberad plugin check .
```

The browser tests use headless Chromium with profiles in temporary folders and their own Xvfb, reach nothing but
loopback, and run no model. `ORBERAD_SHOTS=<folder> python -m pytest tests/test_section.py` writes pictures of every
state of the page.

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).

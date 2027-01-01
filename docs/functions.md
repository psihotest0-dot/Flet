# Функции и класове по файлове

Този файл се прави от кода: `python tools/functions.py`. Не го пиши на ръка — промени
обяснението (docstring) на функцията и го направи наново. Кое къде е и защо е така:
[function.md](../function.md).

## [main.py](../main.py)

The window of the client: the menu, the tabs, the connection and the start of it all.

- **`TabSpec`** — One screen of the menu: its label, where it stands, how its view is built and how it is re-read.
- `short_id(value)` — First 8 characters of an identifier - enough for the log, not the key.
- `log_file_is_attached()` — Whether the root logger already writes to `app.log`.
- `setup_logging()` — Send the log to `app.log` and have uncaught exceptions written there too.
- `_attach_log_file()` — Write the log to `app.log`: 1 MB a file, three older ones are kept.
- `install_exception_hooks()` — Write exceptions nobody caught to app.log.
- `keep_the_window_alive(page)` — Show a message instead of Flet's error screen when an event handler raises.
- `async run_health_checks(probe, on_change, interval)` — Poll `probe` forever and call `on_change(healthy)` only on a flip.
- `main(page)` — Start one session; Flet calls it with the page.
- `async ask_and_build(page, fresh, copy)` — The settings are lost: ask whose window to build, before anything is read.
- `build_window(page, settings)` — Build the window for one session with these settings.
  - `on_chat_session_changed(session_id)` — React to another chat being opened.
  - `show_unread(count)` — The badge of "Чат": how many messages wait in the other chats.
  - `on_chat_message()` — Lili wrote something: an answer, a reminder, a report.
  - `apply_settings(new_url, display_name)` — Persist the validated Base URL and chat name; point the client at the URL.
  - `open_settings(e)` — The entry "Настройки": the dialog with the values of now.
  - `show_connection()` — Draw the indicator and the banner from `healthy` and the address now set.
  - `set_status(is_healthy)` — What the health poll found; a connection that is back reads again what was missed.
  - `theme_button_look(name)` — `(icon, tooltip)` of the button that goes to the other theme.
  - `change_look(**wanted)` — Set fields of the look (`LOOK`), keep them, and put them on the page.
  - `toggle_theme(e)` — Go to the other theme.
  - `change_colors(**wanted)` — What the dialog "Цветове" calls: the whole window follows at once.
  - `async power_off(e)` — Close Lili and all the desktop shortcut started (views/power.py), after a yes.
  - `async probe_backend()` — Ask the client of now: a new Base URL may have been set since the last time.
  - `keep_window_size()` — Remember how the user left the window, for the next start.
  - `async on_window_event(e)` — Stop what the session runs and let the window go (the X of the window).
  - `async close_window()` — The clean-up of the session, then `destroy()`: the X and the power button.
  - `ensure_view(index)` — The view of a tab, built when it is first asked for and put into its slot.
  - `reload_tab(index)` — Read the data of tab `index` again, if it has been opened and has any.
  - `read_again()` — After a lost connection: the chat, and the tab that is open now.
  - `open_tab(index)` — Show tab `index`, chosen in the menu.
  - `pay_bill(text)` — "Платих" of a bill: the chat opens with the message ready to be sent.
  - `fit_menu(e)` — A narrow window has a menu of icons only (`NARROW_BELOW`).
  - `on_key(e)` — The shortcuts of the chat, while its tab is the open one and no dialog is.

## [api/client.py](../api/client.py)

API client module for handling communication with the backend service.

- `_loggable_path(path)` — The path of a request as the log may hold it.
- `_log_http_error(response, error)` — Write a refused request to the log: one line with what was asked and what came back.
- `_raise_for_status(response)` — `raise_for_status` that raises `APIError` with the backend text.
- `_is_transient(error)` — Whether repeating the request may help.
- **`APIClient`** — Client for making asynchronous requests to the AI agent backend API.
  - `__init__(base_url, user_id)` — `user_id` goes with every request as `X-User-ID`.
  - `async _after_response(response)` — Tell of a write that was accepted. An answer that is streamed has only begun here; `_stream_sse` tells of it at its end.
  - `_tell_of_write()` — Call `on_write`, if anybody listens.
  - `set_base_url(base_url)` — Send the next requests to `base_url`.
  - `async aclose()` — Close the underlying HTTP client.
  - `async check_health()` — Check if the backend API is healthy and reachable.
  - `async upload_file(path, filename, mime_type)` — Upload the file at `path` to the backend, named `filename` there.
  - `async delete_file(file_id)` — Delete a file by its ID.
  - `async get_task_plan(session_id)` — The newest plan of the task of a conversation, or `None` (`GET /task-plan`).
  - `async list_attachments(session_id)` — The files attached to a conversation, newest first (without their text).
  - `async upload_attachment(session_id, name, content)` — Attach a text file to a conversation.
  - `async upload_attachment_document(session_id, path, filename)` — Attach a document (PDF, DOCX, EPUB, a picture of text) to a conversation.
  - `async upload_bill(session_id, path, filename)` — Send the PDF or the picture of a bill to be read into the conversation.
  - `async delete_attachment(attachment_id)` — Remove a file attached to a conversation.
  - `async delete_session(session_id)` — Delete a conversation on the backend for good.
  - `async archive_session(session_id, name)` — Put a conversation in the archive instead of deleting it (P107).
  - `async list_archive()` — The archived conversations, newest first (`GET /chat/archive`).
  - `_book_path(session_id)` — The path of the pinned book; the id is quoted, it is not ours to trust.
  - `async get_session_book(session_id)` — The book the conversation is pinned to, or `None`.
  - `async pin_session_book(session_id, file_id)` — Pin a completed file of the library to the conversation, in the place of any other.
  - `async unpin_session_book(session_id)` — Unpin the book of the conversation; none pinned is not an error (204).
  - `_project_path(session_id)` — The path of the project of code of a conversation.
  - `async get_session_project(session_id)` — The project of code attached to the conversation, or `None`.
  - `async put_session_project(session_id, payload)` — Attach a project, in the place of any other (`views.code_folder` makes it).
  - `async delete_session_project(session_id)` — Take the project away; none attached is not an error (204).
  - `async _get(endpoint, **kwargs)` — GET that repeats a transient failure and raises `APIError` otherwise.
  - `async list_files()` — List all files uploaded by the user.
  - `async get_file_status(file_id)` — Get the current status of a file.
  - `async update_file_category(file_id, category)` — Update the category of a file.
  - `async create_memory(content, status, source_message_id, importance, metadata)` — Create a new memory.
  - `async get_messages(session_id, limit, before)` — Get chat messages for a session (oldest first).
  - `async get_recent_messages(limit)` — The newest messages of the user in all conversations together, oldest first.
  - `async list_telegram_sessions()` — The Telegram conversations of the user (`tg-<chat id>`), possibly none.
  - `async list_memories(status)` — List memories for the user, optionally filtered by status.
  - `async update_memory(memory_id, content, status, importance, metadata)` — Update an existing memory.
  - `async rate_answer(message_id, rating)` — 👍 (1) or 👎 (-1) for an answer, or 0 to take the rating back (P167).
  - `async get_answer_way(message_id)` — The passport of an answer: every step its message met on the server (P174).
  - `async mark_mistake(message_id, what, kind)` — What was wrong in an answer and the right kind of its message; both "" undo.
  - `async get_tool_map(days)` — The map of everything Lili works with, with its counts (P182).
  - `async list_ways(kind, entry_id, limit)` — The newest answers that have a passport, the newest first (P182).
  - `async delete_memory(memory_id)` — Delete a memory by its ID.
  - `async list_proposals()` — The writes the assistant proposed that still wait for an answer, oldest first.
  - `async approve_proposal(proposal_id)` — Confirm a proposal: the backend saves the rule or the memory.
  - `async reject_proposal(proposal_id)` — Reject a proposal: nothing is saved.
  - `async _decide_proposal(proposal_id, verb)` — What approving and rejecting share; `verb` is the end of the path.
  - `async list_user_files()` — The files the assistant keeps for the user.
  - `async get_user_file(name, previous)` — The whole text of a file, or of the version a replacement took the place of.
  - `async delete_user_file(name)` — Remove a file and its previous version. Only the user can; the assistant cannot.
  - `async add_user_file_to_library(name)` — Put the text of a file of the assistant's folder into the library.
  - `async list_rules()` — The global rules of the user, newest first.
  - `async delete_rule(rule_id)` — Delete a global rule.
  - `async list_diary()` — The entries of Lili's diary, newest first. A backend without it answers 404.
  - `async delete_diary_entry(entry_id)` — Delete one entry of Lili's diary for good.
  - `async get_relation()` — The relationship: the level, the switch of the reproaches, her picture and her thoughts about the user. A backend without it answers 404.
  - `async set_reproach(on)` — Turn her reproaches (and the level going down) on or off.
  - `async reset_relation()` — Start the relationship again: the level, the days, her thoughts and her pictures go on the backend; the switch stays.
  - `async list_bills()` — The kept bills (newest first) and the standing bills. A backend without them (an older one) answers 404.
  - `async list_reminders()` — The kept reminders, the next first. A backend without them (older, or an older one) answers 404.
  - `async cancel_reminder(reminder_id)` — Cancel a kept reminder, as "махни напомнянето" in the chat does.
  - `async list_removed_reminders()` — The reminders taken away in the last 30 days that can still come, the newest change first (for "Върни", Ф2). An older backend answers 404.
  - `async restore_reminder(reminder_id)` — Bring back a reminder taken away, as "върни напомнянето" in the chat does. A 404: it was never taken away, or its time has passed.
  - `async set_standing_reminder(standing_id, on)` — Turn the reminder of a standing bill on or off (the switch of "Сметки", Ф2): what "<име> без напомняне" does in the chat after the yes.
  - `async system_status()` — The state of the system: the backend runs its checks at once (4 s at most).
  - `async list_oracle_decisions(limit, before_id, symbol)` — A page of the Oracle journal, newest first.
  - `regenerate_chat(session_id, use_paid)` — Stream a regenerated chat response from the backend using Server-Sent Events (SSE).
  - `stream_chat(session_id, content, use_paid, mode)` — Stream a chat response from the backend using Server-Sent Events (SSE).
  - `async _stream_sse(path, payload)` — POST `payload` to `path` and yield the events the backend streams back.

## [api/errors.py](../api/errors.py)

The ways a call to the backend fails: with an answer of its own, or before it is sent.

- `without_quoted(text)` — `text` for the log: what stands between „ and “ (a name of the user's) is left out.
- **`StreamError`** — Exception raised for errors in the stream.
- **`FileTooLargeError`** — A file over what the backend takes: refused here, before anything is sent.
- **`APIError`** — The backend answered with an error status.
  - `from_response(response)` — The error of a refused request: its text on one line, cut to the limit.

## [api/limits.py](../api/limits.py)

What the backend accepts: sizes, counts, ranges and file types.

- `content_size(text)` — Size of `text` as the backend measures it (UTF-8 bytes).
- `is_supported_file(filename)` — Whether the backend can read a file with this name (by its extension).

## [api/models.py](../api/models.py)

The data the backend sends and takes, as pydantic models (`docs/openapi.yaml`).

- **`Message`** — Represents a chat message.
- **`CodeVersion`** — The server that gave an answer: its commit and the settings that were on.
- **`WayFact`** — Something about the message that opened or closed some of the roads.
- **`WayStep`** — What one step of the server did for an answer.
- **`WayPart`** — A part of the path with its steps, in the order the message meets them.
- **`WayRound`** — One request to the model that writes the answer.
- **`WayTool`** — One call of a tool: its name, how it ended and its time.
- **`AnswerMistake`** — What the user marked as wrong in an answer ("Тук сбърка"), and the choices for it.
- **`AnswerWay`** — The passport of an answer (the backend's P174, `GET /messages/{id}/way`).
- **`MapEntry`** — One thing Lili works with: a tool, an answer of the code, a step or a job.
- **`MapGroup`** — A part of the map of the tools.
- **`ToolMap`** — Everything Lili works with, with its counts (P182, `GET /ways/map`).
- **`WayLine`** — An answer that has a passport, in the list of `GET /ways`.
- **`WayList`** — The answer of `GET /ways`: the newest first, possibly none.
- **`TelegramSession`** — A Telegram conversation the app can open (`GET /telegram/sessions`).
- **`TelegramSessionList`** — The answer of `GET /telegram/sessions`: possibly no conversation at all.
- **`SessionBook`** — The book a conversation is pinned to (`/chat/sessions/{id}/book`).
- **`SessionBookResponse`** — The answer of `GET` and `PUT /chat/sessions/{id}/book`: `None` for no book.
- **`CodeProject`** — The project of code attached to a conversation (`/chat/sessions/{id}/project`).
- **`CodeProjectResponse`** — The answer of `GET` and `PUT /chat/sessions/{id}/project`: `None` for none.
- **`ArchiveResult`** — The answer of `POST /chat/sessions/{id}/archive` (P107).
- **`ArchivedConversation`** — One conversation of the archive (`GET /chat/archive`).
- **`ArchiveList`** — The answer of `GET /chat/archive`: newest first, possibly empty.
- **`Memory`** — Represents a piece of memory stored in the system.
- **`Proposal`** — A write the assistant asked for that waits for the user.
- **`UserFileInfo`** — One of the text files the assistant keeps for the user (notes, lists, drafts).
- **`UserFileList`** — The files with what they take and the limits (`GET /workspace/files`).
- **`UserFile`** — The text of one file: `version` is `current` or `previous`.
- **`LibraryAddResult`** — A file of the assistant's folder put into the library (`POST /workspace/files/{name}/library`).
- **`TaskPlanStep`** — One step of a plan: for a task the server walks, one document (`GET /task-plan`).
- **`TaskPlan`** — The plan of the task of a conversation.
  - `over` — How many steps are over.
  - `current` — The step being worked on, else the next one, else `None`.
- **`Rule`** — A global rule or a note on how to talk: both are in the system prompt of every session.
- **`RelationThought`** — One of Lili's private thoughts about the user, of the day it is about. The backend's nightly job writes it in English (the local model's Bulgarian breaks when it speaks of feelings); the app shows it as it is.
- **`RelationPicture`** — Her picture of the user, made once a week from her thoughts (English).
- **`RelationCloser`** — A day that brought the user closer to her: his words she named for it and what they mean to her (Bulgarian). Enough such evenings move the level up.
- **`Relation`** — The relationship (the backend's P163, `GET /relation`): the level and since when, the user's switch of the reproaches, her picture of him and her thoughts, the newest first. `enabled` is false while the backend writes no new thoughts (`RELATION_THOUGHTS_ENABLED`).
- **`DiaryEntry`** — An entry of Lili's diary (the backend's P112): what she learned about herself.
- **`Bill`** — A kept bill (the backend's P102): `amount` and the `*_name` fields are as the chat says them; the dates are days (`2026-12-15`) or absent. `unpaid` is a bill the user still pays himself ("платих …" in the chat marks it paid).
- **`StandingBill`** — A bill paid every month or year without a document; `when` says its days.
- **`StandingReminderResult`** — `POST /v1/bills/standing/{id}/reminder`: what was done, in words; `changed` is false when the reminder was so already.
- **`Bills`** — `GET /v1/bills`: the kept bills, newest first (`truncated` when the backend has more than it lists), and the standing bills.
- **`Reminder`** — A kept reminder: `next` is when it is sent next, in words as the chat says it; `repeat` is empty for one sent once.
- **`StatusCheck`** — A line of the state of the system: `state` is `ok`, `problem` or `off`.
- **`RunningCode`** — The commit the running backend was built from.
- **`SystemStatus`** — `GET /system/status`: when the server started and its checks, in order.
- **`OracleDecision`** — One line of the Oracle journal: what the trading bot asked and what came back.
- **`OracleDecisionPage`** — A page of the journal, newest first.
  - `_no_decisions_is_an_empty_list(value)` — The backend may send `null` for a page with nothing in it.
  - `_no_next_page_is_zero(value)` — `null` says the same as 0: this was the last page.
- **`IngestedFile`** — A file uploaded to the library: only what `IngestedFile` of the contract has.
- **`ChatAttachment`** — A text file attached to one conversation (code, a log, a long paste).
- **`UploadResult`** — The outcome of an upload: the stored file, and whether it was already there.

## [api/stream.py](../api/stream.py)

The events of a chat turn, as the backend streams them (`docs/openapi.yaml`).

- **`TextChunk`** — A piece of the answer.
- **`Sources`** — Where the answer comes from: `SourceInfo` entries as the backend sent them.
- **`Proposals`** — The writes the assistant asked for in this turn: `Proposal` entries, as sent.
- **`ModelUsed`** — Who gave the answer: `{"provider": "local"}` or `{"provider": ..., "model": ...}`.
- **`Working`** — A frame with nothing to show; the stream is alive.
- **`Queued`** — The request waits: another reply in the same conversation is still being written.
- **`Noted`** — The event of the future the message told and the backend kept, as a line to show.
- **`Status`** — What the reply is doing now; the next text, or the next status, takes its place.
- **`Replace`** — The answer as the history keeps it, to show in place of everything streamed.
- **`AwaitsYes`** — The answer waits for "да" or "не" (a bill, a reminder, a task, a memory to forget).
- `_stream_error_text(data)` — The text of an `event: error` frame.
- `_sources_frame(data)` — `event: sources`; one that cannot be read still says that the stream is alive.
- `_model_frame(data)` — `event: model`: who answered; one that cannot be read gives nothing.
- `_string_field(data, key)` — `data[key]` of a JSON object frame when it is a string; `None` otherwise.
- `_status_frame(data)` — `event: status`; an empty one still says that the stream is alive.
- `_noted_frame(data)` — `event: noted`; an empty one gives nothing.
- `_replace_frame(data)` — `event: replace`; when it cannot be read, what was streamed stays on the screen.
- `_awaits_yes_frame(data)` — `event: awaits_yes`: only a plain `true`, for its button sends "да".
- `_proposals_frame(data)` — `event: proposals`; one that is not a list gives nothing.
- `_data_frame(data)` — A frame without an event name: a piece of the answer, or something to skip.
- `parse_frame(event, data)` — The events of one frame (`event` is its `event:` name, `data` its text).

## [state/chat_sessions.py](../state/chat_sessions.py)

The chat sessions kept in the settings: names, ids and repair of stale entries (P33).

- **`ChatSession`** — A chat of the dropdown: the id of its conversation on the backend, and its name.
  - `entry()` — The form it has in `settings.json`.
- `next_chat_name(chats)` — Return the first unused "Чат N" label for a brand new chat.
- `unique_chat_name(name, chats)` — Return a label that no other chat session is using yet.
- `normalize_chat_sessions(settings)` — Return `settings.chat_sessions` as clean chats, each with an id and a name.
- `store_chat_sessions(settings, chats, active_id)` — Make `chats` the chats of the settings and `active_id` the open one.
- `resolve_session_id(chats, selected)` — Map a dropdown value (session id or chat name) to a saved session id.
- `rename_chat_session(settings, session_id, name)` — Give the chat `session_id` a new name; return the name it got.
- `restart_chat_session(settings, session_id)` — Start `session_id` over: the same chat in the list, with a new empty session.
- `remove_chat_session(settings, session_id)` — Take a chat off the list; return the id of the chat that is open instead.
- `is_paired_session(session_id)` — Whether `session_id` is a conversation shared with Telegram (`tg-<chat id>`).
- `_is_usable_paired_id(session_id)` — A Telegram session id the app may add: `tg-...`, in the backend's length, no control characters.
- `ensure_paired_sessions(settings, paired)` — Add the Telegram conversations the settings lack; return the chats added.
- `clear_chat_session(settings, session_id)` — Empty a chat that keeps its id: the same chat, the same conversation on the backend.
- `reset_chat_session(settings, session_id)` — The id the chat has after its conversation was deleted on the backend.
- `ensure_chat_session(settings)` — Resolve the session the chat view must open and repair stale settings.

## [state/seen.py](../state/seen.py)

What the user has seen of the conversations: up to when, and how many messages wait.

- **`Seen`** — Up to when the messages are accounted for, and what waits in which chat.
- `seen_file()` — Where it is kept: beside the settings, wherever those are.
- `load_seen()` — What was seen up to the last run; an empty one when that is not known.
- `save_seen(seen)` — Keep it for the next run; a failure is in the log and costs only the marks.

## [state/settings.py](../state/settings.py)

State management for application settings.

- `_clean_str(value)` — Return `value` as a stripped string, or `None` when it is empty.
- `_coerce_chat_sessions(value)` — Normalise the persisted chat list into `{"id": ..., "name": ...}` dicts.
- **`Settings`** — Application settings, loaded from and saved to a local JSON file.
  - `snapshot()` — A copy of the settings, for `restore` after a change that was not saved.
  - `restore(snapshot)` — Put the fields of `snapshot` back into this very object.
  - `_validate_cloud_modes(value)` — Only `cloud` and `home` are kept: a chat without an entry is "auto".
  - `_validate_project_skips(value)` — Folder -> the paths that are texts; anything else is left out.
  - `_validate_look(value, info)` — An unknown theme or colour becomes the default one of `LOOK`.
  - `_validate_window_side(value, info)` — A size no window can have (or no number) becomes the standard one.
  - `_validate_window_maximized(value)` — Only a plain `true`.
  - `_validate_base_url(value)` — An empty address is the default one.
  - `_validate_display_name(value)` — Cut to `MAX_DISPLAY_NAME_CHARS`; an empty name is the default one.
  - `_validate_optional_id(value)` — An empty id is none.
  - `_validate_chat_sessions(value)` — Also the lists of old and hand-edited files.
- `_sanitize_json(text)` — Drop comments and trailing commas outside of string literals.
- `_decode_settings_text(text)` — Parse the file contents.
- `_salvage_fields(text)` — Best-effort extraction of the identifying fields from broken JSON.
- `_backup_broken_settings()` — Move an unreadable settings file aside instead of deleting it.
- **`SettingsCopy`** — A good copy of the settings, and when it was made.
- **`FoundSettings`** — What the file gives, and a copy when it gives no `user_id` but a copy does.
- `_backup_file()` — `settings.json.bak`: the settings as they were last read without trouble.
- `_dated_copies()` — The older copies, `settings.json.bak.2026-12-27_211045`: the newest first.
- `_read_copy(path)` — The settings kept in `path`, if they can be read and hold a `user_id`.
- `_last_copy(user_id)` — The newest copy that can be used; with `user_id`: the newest of that person.
- `_set_copy_aside(user_id)` — Give the last copy its date, when a new one may not take its place.
- `_drop_old_copies(user_id)` — Leave the newest `COPIES_KEPT` of this person; those of another one all stay.
- `_remember_good_copy(settings)` — Keep settings that were just read without trouble in `settings.json.bak`.
- `_completed(settings, copy)` — `settings` with what they lack taken from a good copy.
- `use_copy(copy)` — Make the settings of a copy the current ones.
- `load_settings()` — The settings, from the last good copy when the file has no `user_id`.
- `find_settings()` — Read the settings from the local JSON file.
- `_found_without_file()` — Nothing of the file can be used. It is moved aside only when there is a copy: then something is saved in its place.
- `_salvaged(text)` — What can be had from a file that is no JSON; the file itself is moved aside.
- `write_atomically(path, text)` — Replace `path` with `text` so that a crash leaves the old or the new file.
- `save_settings(settings)` — Save settings to the local JSON file (see `write_atomically`).

## [views/answer_way.py](../views/answer_way.py)

The map of an answer: every step the message met on the server (backend P174).

- **`StateLook`** — How a state of a step looks: its mark, the colour of the mark, and its word.
- `seconds_text(ms)` — A time in words: "под 0,1 сек", "1,4 сек", "1 мин 5 сек".
- `time_line(way)` — How long the answer took, and where the time went when a model wrote it.
- `writer_line(way)` — Who gave the answer: the code (and which answer of it) or the model; "" if unknown.
- `facts_line(way)` — What was special about the message, "" for a plain one.
- `version_line(way)` — When the answer was given and by which version of the server.
- `count_line(way)` — How many of the steps took part.
- `step_text(step)` — A step in one line: its name, what it chose, how many things and how long.
- `state_look(state)` — The look of `state`; one this client does not know yet shows its own name.
- `tool_text(tool)` — A call of a tool: its name, its time and - if it did not go well - how it ended.
- `round_text(number, asked, names)` — One request to the model: its time, its tokens, what it called and how it ended.
- `read_line(mistake)` — What the server took the message for, "" when it did not read its kind.
- `mistake_marker(page, api_client, message_id)` — The `Marker` of an answer: a failure is said on the page.
- **`MistakeBox`** — "Тук сбърка": what was wrong in the answer and what the message really was.
  - `_chips(choices, field)` — One line of choices; the one that is kept is marked.
  - `_on_open(e)` — The button "Тук сбърка" shows the choices and hides them.
  - `async choose(field, choice)` — Keep `choice` for `field` ("what" or "kind"); the chosen one again goes.
- **`WayMap`** — The whole map of an answer; a switch leaves only the steps that took part.
  - `_work()` — The calls of tools and the requests to the model, each under its heading.
  - `_draw_steps()` — Fill the list by the switch; a part with nothing to show has no heading.
  - `_on_switch(e)` — The switch "Само това, което се включи".
- **`AnswerWayDialog`** — The dialog with the map of one answer, over the chat.
  - `open()` — Show the dialog on the page.
- `_heading(text)` — The title of a part of the map.
- `_step_row(step)` — The mark of the state, the step, and the word of a state other than "used".

## [views/attachments.py](../views/attachments.py)

What the chat view needs to know about files attached to a conversation.

- `is_document(name)` — Whether the paperclip sends the file for its text (a PDF, a DOCX…), not as text.
- **`NotAttachable`** — The file cannot be attached.
- `estimate_message_tokens(text)` — The way the backend counts a message: four bytes of UTF-8 a token.
- `read_text_file(raw, name)` — The text of a file's bytes, or `NotAttachable`.
- `inserted_text(previous, current)` — What was inserted into `previous` to make `current` (one insertion, as a paste is).
- `guess_extension(text)` — A file extension for a pasted text, by what it looks like; `.txt` when unsure.
- `paste_file_name(text, taken)` — `paste_1.go`, `paste_2.txt`...: the first number that is not in `taken`.

## [views/attention.py](../views/attention.py)

Windows: the button of the app on the taskbar asks for attention.

- **`_FlashInfo`** — `FLASHWINFO` of Windows.
- `_user32()` — The library of the windows, with the types the calls below need.
- `flash_taskbar(title)` — Blink the button of the window called `title`; `True` if it was asked to.

## [views/badges.py](../views/badges.py)

The badges of the side menu: how many things wait in a screen that is not open.

- **`Badge`** — `count` things wait; `hint` says which; `urgent` ones are red.
- `_badge(parts, urgent)` — A badge for `(how many, what they are)`; `None` when there is nothing.
- `chat_badge(count)` — The new messages in the chats that are not before the user's eyes.
- `bills_badges(data, day)` — The bills past their due day (they make the badge red) and the nearly due ones.
- `reminders_badges(data, day)` — The reminders whose next time is on `day` (today).
- `waiting_badges(data)` — What Lili asks to keep: the memories and rules, and the writes to her files.
- `files_badges(data)` — The files of the library that wait to be read or are being read.
- `status_badges(data)` — The parts of the system that do not work.
- `async _read_waiting(client)` — What waits for a yes: the proposals and the memories not active yet.
- **`Source`** — A list the badges are counted from.
- **`BadgeWatch`** — Keeps the badges of the menu; `show(label, badge)` draws one.
  - `ask()` — Something was written: read again soon.
  - `start_over()` — The backend answers (again), or it is another one: read every list.
  - `take(label, data)` — The screen `label` has just read `data`: count it, ask for nothing.
  - `_show(badges)` — Draw the badges that one list gives.
  - `async run()` — Read what is due, then wait for the next one or for `ask`; never ends.
  - `async _read_due(now)` — Read the lists whose time has come, at once; one that is missing never.
  - `async _read(source, now)` — Read one list; one that fails keeps the badge it has until the next time.

## [views/bills.py](../views/bills.py)

The tab "Сметки": the bills the backend keeps (the backend's P102, `GET /v1/bills`).

- `day_label(day)` — A day as the chat says it: "15.11.2026".
- `dates_line(bill)` — The days of a bill: "падеж 15.11.2026 · фактура 01.11.2026".
- `today()` — The day here, on this computer.
- `days_label(count)` — "1 ден", "3 дни".
- `bills_label(count)` — "1 сметка", "3 сметки".
- `is_overdue(bill, day)` — Whether the bill is still to pay and its due day has passed.
- `due_note(bill, day)` — `(words, colour)` for a bill that is late or nearly due, else `None`.
- `euro_cents(bill)` — The amount in euro cents; `None` for a currency with no fixed rate to it.
- `euro_total(bills)` — The sum in euro cents, and how many bills it leaves out (another currency).
- `money(cents)` — A sum as the chat says it: "47,18 €", "1 234,50 €".
- `total_card(unpaid, day)` — How much is to pay in all, and how much of it is late.
- `how_line(payment_name, repeat_name)` — How a bill is paid and how often it comes.
- `heading(issuer, kind_name, amount, amount_color)` — The first line of a card: who the bill is from and what for, and the amount.
- `pay_text(bills, bill_id)` — The message that marks the bill paid in the chat; `None`: it is not to be paid.
- `bill_card(bill, day, on_pay)` — The card of a bill on the day `day`; one past its due day has a red frame.
- `standing_card(standing, on_switch)` — The card of a standing bill; with `on_switch` it has the switch of its reminder, which calls `on_switch(standing, on)`.
- `to_pay(bills)` — The bills still to pay, the nearest due day first (one without a day last).
- `count_line(data)` — The line under the title: "сметки: 5 · за плащане: 2 · постоянни: 1".
- **`BillsView`** — The tab with the bills; the reminder of a standing bill is switched here.
  - `async fetch()` — The bills and the standing ones.
  - `render(data)` — The sum, then the bills by part: to pay, standing, paid. A part with nothing in it is not shown.
  - `on_pay_click(bill)` — The button "Платих" of a bill.
  - `async pay(bill)` — Hand over the message that marks `bill` paid.
  - `on_switch(standing, on)` — The switch of a standing bill was moved: tell the backend.
  - `async set_reminder(standing, on)` — Turn the reminder on or off; the list is read again either way, so the switch shows what the backend has.

## [views/chat.py](../views/chat.py)

The chat screen: the conversations, the model of each, the history and the input.

- **`ChatView`** — The main view for the chat interface (the parts are mixins, see the module).
  - `_reset_conversation()` — Drop everything that points at the previous session.
  - `_cancel_stream()` — Stop reading the answer that is being streamed, if there is one.
  - `_cancel_running_tasks()` — Another chat, or the window closes: what is being read for this one stops.
  - `_show_empty_state(show)` — Show or hide what an empty chat says; only a change is sent to the client.
  - `offer_message(text)` — Put a ready message into the field for the user to send ("Платих" of a bill).
  - `_use_suggestion(text)` — Put an example into the message field for the user to finish or send.
  - `_set_streaming_ui(streaming)` — "Спри" in the place of "Изпрати" while an answer is being written.
  - `_dropdown_options(chats)` — One option per chat, keyed by its session id.
  - `_apply_session_options(chats, selected_id)` — Re-key the dropdown so every option points at a real session id.
  - `_cloud_mode()` — The model the open conversation is sent to: "auto", "cloud" or "home".
  - `_use_paid()` — The `use_paid` of a request for the open conversation (`None`: left out).
  - `_chat_options()` — The extra arguments of a chat request: `use_paid` only when it is chosen.
  - `_show_cloud_mode()` — Draw the button for the mode of the open conversation (no update is sent).
  - `async on_cloud_click(e)` — Go to the next model for this conversation: auto, cloud, home, auto.
  - `_notify_session_changed(session_id)` — Tell the hosting app to reload the views tied to the active chat.
  - `_activate_session(session_id, reload_history)` — Point the view at `session_id` and reload what belongs to it.
  - `_load_conversation(history)` — Start reading all that belongs to the open conversation from the backend.
  - `read_again(history)` — The backend answers again: read what could not be read while it was away.
  - `async _may_leave_answer()` — Whether another chat may be opened now: it stops an answer being written.
  - `async on_session_change(e)` — Open the chat the user picked, always with its saved session id.
  - `_is_unused()` — Whether nothing was ever put into the open chat: no message, file, book or project.
  - `async on_new_chat_click(e)` — Start a new chat and open it; an open one that is still unused is kept instead.
  - `handle_key(e)` — Do what a pressed key says in the chat; `True` if it was a shortcut that did.
  - `on_search_click(e)` — Look for words in all the conversations (`views.search_dialog`).
  - `async _open_found_chat(session_id)` — Open a chat the search led to, as if it was picked from the list.
  - `on_rename_click(e)` — Ask for a new name of the open chat; only the name changes, never the id.
  - `_rename_chat(name)` — Rename the open chat and save it; the screen follows only if the save worked.
  - `async on_delete_chat_click(e)` — Put the open chat's conversation in the archive, or delete it for good.
  - `async _clear_on_backend(session_id, name, choice)` — Archive or delete a conversation; `None` (and a message) when that failed.
  - `async on_remove_chat_click(e)` — Take the open chat off the list; its conversation goes to the archive first.
  - `toggle_emoji_picker(e)` — Show the emoji, or hide them.
  - `_show_emoji_picker(show)` — Show or hide the emoji picker; only a change is sent to the client.
  - `insert_emoji(emoji)` — Add `emoji` to the message being typed.
  - `_focus_input()` — Put the caret back into the message field (a click on a button took it).
  - `async _request_input_focus()` — Wait for the client to take the focus; a failure costs only a click.
  - `set_active(active)` — The main screen says whether the chat tab is the visible one.
  - `did_mount()` — The view is on the page: read the chats of Telegram and the open conversation.
  - `will_unmount()` — The window closes: stop everything the view has running.
  - `_set_input(text)` — Put text into the input field from the code, not from the user.
  - `async load_history(*_args)` — Render the session history with a single UI update at the end.
  - `_show_history_retry()` — An empty chat whose history did not come: a line with "Опитай отново".
  - `async on_retry_history_click(e)` — Ask for the history of the open chat again; a success draws it in its place.
  - `set_display_name(name)` — Use `name` for the user's messages, the ones already on screen too.
  - `restyle_messages()` — After a change of theme: the code blocks of the messages on screen.
  - `add_message(role, text, sources, notify, created_at, index, message_id, rating, noted)` — Add a message to the list: at the end, or at `index` (older ones go above).

## [views/chat_archive.py](../views/chat_archive.py)

The archive of the conversations (P107): "Изтрий" keeps a conversation here.

- `archive_title(conversation)` — The name of an archived conversation as the list shows it.
- `archive_subtitle(conversation)` — The line under the name: the day of the last message, how many, and how it began.
- `transcript(messages, total, user_name)` — The messages of an archived conversation as plain text, oldest first.
- **`ChatArchiveMixin`** — The dialog of the archive and what its buttons do.
  - `async on_archive_click(e)` — Open the archive: the archived conversations, newest first.
  - `async _delete_archived_on_backend(conversation)` — Ask, then delete one archived conversation for good; `True` when it is gone.
  - `async _read_archived(conversation)` — Show the messages of an archived conversation, read only.

## [views/chat_attachments.py](../views/chat_attachments.py)

The files of a conversation in the chat: the chips, attaching, and a long paste (P33).

- **`ChatAttachmentsMixin`** — The attached files of `ChatView` and the offer to attach a long text.
  - `async load_attachments(*_args)` — Read the files attached to the open conversation and show them.
  - `_render_attachments()` — Draw one chip for every attached file; the row is hidden when there are none.
  - `async on_attachment_delete(e)` — The cross of a chip: take the file away and read the list again.
  - `async on_attach_click(e)` — Open the system dialog and attach what the user chose in it.
  - `async attach_files(files)` — Attach the chosen files; what cannot be attached is reported together at the end.
  - `async _store_attachment(session_id, name, text)` — Send one file to the backend for the conversation it was picked in.
  - `async _store_document(session_id, path, name)` — Send one document to the backend, which attaches its text.
  - `_document_error_text(error)` — Why the backend would not take a document, in words the user can act on.
  - `_attach_error_text(error)` — Why the backend would not take a file, in words the user can act on.
  - `async on_input_change(e)` — Offer to attach a very long text as soon as it is pasted into the field.
  - `async _attach_text_as_file(session_id, text)` — Attach text to a chat as `paste_N.ext`; the name, or None (and a message) if it failed.
  - `async _offer_file_instead_of_message(text)` — A message over the limit: offer a file instead of the backend's refusal.

## [views/chat_bills.py](../views/chat_bills.py)

A bill for the backend to read: the item "Сметка" of the menu of the modes (2026-11-24).

- `bill_error_text(error)` — Why the bill was not read, in words the user can act on.
- **`ChatBillsMixin`** — The upload of a bill into the open conversation.
  - `async on_bill_click(e)` — Open the system dialog for one bill and send it to be read.
  - `async send_bill(path, name)` — Send one bill and show the answer in the conversation.

## [views/chat_book.py](../views/chat_book.py)

The book the conversation is pinned to (plan item R4 of the backend, 2026-11-29).

- `searchable_books(files)` — The files of the library a conversation can be pinned to, by name.
- `books_matching(books, text)` — The books whose name holds every word of `text` (any case).
- **`ChatBookMixin`** — The pinned book of `ChatView`: its chip, the list to pick one, the unpin.
  - `_build_book_row()` — The row of the chip of the pinned book (hidden while none is pinned).
  - `async load_book(*_args)` — Read the book of the open conversation and show it.
  - `_refresh_book()` — Read the pin again in the background (the words of a turn may have changed it).
  - `_forget_book()` — Another conversation: its pin is read when it opens.
  - `_render_book()` — Draw the chip of the pinned book; no book, no row.
  - `async on_book_unpin(e)` — The cross of the chip: the search is in the whole library again.
  - `on_pin_book_click(e)` — The item of the menu: read the books and show the list.
  - `async open_book_picker(*_args)` — The list of the books of the library, with a search box; a click pins one.
  - `async _pin_book(dialog, session_id, book)` — Pin `book` to the conversation the list was opened for.

## [views/chat_drafts.py](../views/chat_drafts.py)

What is typed and not sent belongs to its chat: a draft for each one.

- **`ChatDraftsMixin`** — The unsent text of each chat of `ChatView`.
  - `_swap_draft(session_id)` — Leave what is typed with the open chat and take out what `session_id` has.
  - `_keep_draft(session_id, text)` — Remember `text` as the draft of a chat; blanks are no draft.
  - `_move_draft(old_id, new_id)` — A chat goes on under a new id: what is typed in it goes along.
  - `_input_of(session_id)` — What is begun in a chat: in the field when it is open, else in its draft.
  - `_put_input(session_id, text)` — Put `text` into the message field of a chat, whichever is the open one now.
  - `_swap_input(session_id, text, instead, part, by)` — After a wait: `instead` in the field of a chat, if it still holds `text`.
  - `_keep_unsent(session_id, text)` — A message that was not sent waits in its chat, before what is begun there.
  - `_mark_chats()` — Show in the list which chats have something new or a message that was begun.

## [views/chat_export.py](../views/chat_export.py)

Taking the conversation out of the chat: copy it, or save it as a Markdown file (P33).

- **`ChatExportMixin`** — Copying and saving the conversation of `ChatView`.
  - `_messages_on_screen()` — The messages of the open conversation, oldest first.
  - `_chat_name()` — The name of the open chat as the dropdown shows it.
  - `_exported_messages()` — The messages that have a text; a placeholder of an answer not begun is left out.
  - `_conversation()` — The text of the conversation and how many messages it holds, or `None`.
  - `async on_copy_conversation_click(e)` — Put the whole conversation on the clipboard.
  - `async on_export_click(e)` — Ask where to save the conversation and save it there as a `.md` file.

## [views/chat_message.py](../views/chat_message.py)

One message of the chat: its text, sources, proposals and buttons (P33).

- **`ChatMessage`** — A component representing a single chat message in the UI.
  - `_shown(text)` — What the Markdown control draws: Lili's images only as links.
  - `async _open_link(e)` — Open only web/mail links, and a web link only after saying where it goes.
  - `async _handle_regenerate(e)` — The button "Опитай отново".
  - `_paint_rating()` — The thumbs as the rating is: the chosen one filled, both only with an id.
  - `_send_rating()` — Send the buttons `_paint_rating` drew.
  - `set_message_id(message_id)` — The id of the stored answer, known once its turn has ended: the thumbs show.
  - `async _rate_up(e)` — The button 👍.
  - `async _rate_down(e)` — The button 👎.
  - `async rate(value)` — Keep 👍 (1) or 👎 (-1); the chosen one pressed again takes the rating back.
  - `async _show_way(e)` — Read the passport of this answer and open its map.
  - `set_regenerate_visible(visible)` — "Опитай отново" - and "Още от книгата" with it: both are for the last answer.
  - `from_books` — True when the answer has passages of the books among its sources.
  - `_show_more(last)` — "Още от книгата" under the last answer from the books (Ф4).
  - `show_activity_indicator(label)` — Show the wheel with `label`; a label that changed is the only thing re-sent.
  - `hide_activity_indicator()` — Take the wheel and its text away; only a change is sent.
  - `finalize_with_error(error_msg)` — Show `error_msg` as its own red line under the message.
  - `show_yes_buttons()` — Put "Да" and "Не" under the answer: it waits for one of them (Ф1).
  - `hide_yes_buttons()` — Take the buttons away: one was pressed, or another message was sent.
  - `awaits_yes` — True while the buttons "Да" / "Не" are under this answer.
  - `async _answer_yes(e)` — The button "Да".
  - `async _answer_no(e)` — The button "Не".
  - `async _answer(word)` — Send the word of a button, once: the buttons go away with the first press.
  - `async _answer_more(e)` — The button "Още от книгата" sends `MORE_WORD`.
  - `show_stopped_note()` — Say that this answer was cut off by the user and will not be kept.
  - `_render_noted(text)` — Put the line of the event kept into its label; False when there is none.
  - `set_noted(text)` — Show the event of the future the backend kept from the person's message.
  - `set_model(who)` — Show who gave this answer: the cloud (with the model) or this computer.
  - `add_proposals(proposals)` — Show a card for each write the assistant proposed in this turn.
  - `async copy_to_clipboard(e)` — Copy the text of the message as it was written, and say so.
  - `restyle()` — Give the code blocks the colours that fit the theme that is on now.
  - `append_text(text)` — Append streamed text; only the Markdown control is sent to the client.
  - `replace_text(text)` — Show `text` in place of all that was streamed: the answer as it is stored.
  - `_source_key(source)` — What makes two sources the same: the title and the passage.
  - `add_sources(sources)` — Add the sources the message does not have yet and draw their chips.
  - `_render_sources()` — Build one chip for every file among `self.sources`; no update is sent.
  - `open_sources_panel(sources_to_display)` — Show the passages of `sources_to_display` in a panel (`None`: of all sources).

## [views/chat_modes.py](../views/chat_modes.py)

The buttons of the modes: one menu in the place of the paperclip (the owner's idea, 2026-11-24).

- **`ChatModesMixin`** — The menu of the modes of `ChatView` and the chip of the chosen one.
  - `_build_mode_menu()` — The menu: the paperclip first, then the modes, last what stays with the conversation.
  - `_build_mode_chip()` — The chip above the input while a mode is chosen (hidden until then).
  - `choose_mode(mode)` — Send the next message down the road of `mode`.
  - `clear_mode()` — No mode: the next message goes as always.
  - `_mode_options()` — The `mode` of the request, when one is chosen.
  - `_show_mode()` — Draw the chip and the hint of the field for the mode that is chosen.

## [views/chat_news.py](../views/chat_news.py)

What is written to the conversations meanwhile: reminders, reports, Telegram.

- `written_at(message)` — When a message was written; one that does not say is older than any other.
- `arrivals(page, until)` — How many messages of Lili came after `until`, for each conversation of `page`.
- **`ChatNewsMixin`** — New messages in all the chats: the open one is drawn, the others are marked.
  - `_build_news_bar()` — The line "Ново в …" under the list of the chats, hidden for now.
  - `set_active(active)` — The main screen says whether the chat tab is the visible one.
  - `_start_news_watch()` — Begin to look for news, unless that goes on already.
  - `_stop_news_watch()` — The window closes.
  - `_ask_for_news()` — Look now, not when the pause is over.
  - `async _watch_news(*_args)` — Look every `NEWS_INTERVAL`; while it fails, ever more rarely (`NEWS_MAX_INTERVAL`) and with one line in the log.
  - `_in_view()` — The chat before the user's eyes now, if any.
  - `async look_for_news()` — Ask what was written since the last look, and count what the user has not seen.
  - `async _read_news()` — The newest messages, or only the last one when that is all that is needed.
  - `_may_draw_news()` — Whether the open chat is in view and quiet: nothing is written or read now.
  - `async _draw_news()` — Draw what came to the open chat; what cannot be drawn now waits for the next look.
  - `_note_in_view()` — Another chat was opened, or the tab was: what waited in it is seen now.
  - `_unread()` — `(session id, name, how many)` of the chats with something new, as listed.
  - `_show_unread()` — Bring the line, the marks in the list and the badge up to what waits now.

## [views/chat_open.py](../views/chat_open.py)

Whether a chat is still the one on the screen: the question after every wait.

- **`ChatOpenMixin`** — The one place where `ChatView` compares a chat with the open one.
  - `_is_open(session_id)` — Whether this chat is the one on the screen now.
  - `_is_free(session_id)` — Whether it is on the screen and no answer is being written there.
  - `_may_begin_turn()` — Whether something may be sent in the open chat.

## [views/chat_paired.py](../views/chat_paired.py)

A conversation written to from elsewhere: the Telegram chats, older messages, new ones (task 4).

- **`ChatPairedMixin`** — Telegram conversations, older messages and what is new in the open chat.
  - `async load_paired_sessions(*_args)` — Add the Telegram conversations the backend lists to the chats of the dropdown.
  - `_make_older_row()` — The row above the oldest message on the screen, with the button for older ones.
  - `_note_history(shown)` — Remember where the messages on the screen begin and end (their ids).
  - `async on_load_older_click(e)` — Put the messages older than the oldest shown above it, without moving the reader.
  - `async _keep_place(anchor)` — Scroll back to the message the reader was at, once the new rows are laid out.
  - `async refresh_open_chat()` — Draw what was written to the open conversation since the screen was made.
  - `_failed_on_screen()` — Whether the last thing on the screen is a message with "Опитай отново".
  - `async _draw_again()` — Read the whole history again, unless that would take a message away.
  - `_append_new(new)` — Add messages the app did not write itself at the end of the screen.
  - `_offer_again(drawn, position)` — Put "Опитай отново" under the message at `position`; `None`: under none.
  - `_forget_tail(sent)` — After a turn of the app: what the conversation ends with is not known any more.
  - `_know_regenerated(answer_id)` — A regenerated answer got its id: the conversation ends with it.
  - `async _learn_tail(*_args)` — Learn the end of the conversation after turns of the app; `True` if it drew.
- `last_answer(messages)` — Where the answer to the last question is: right after it. `None`: there is none.
- `after_own_turns(page, before, sent)` — What of `page` came after the app's own turns: the messages to draw.

## [views/chat_project.py](../views/chat_project.py)

The project of code attached to the conversation ("Проект с код", 2026-12-27).

- **`ChatProjectMixin`** — The attached project of `ChatView`: its chip, the choice of a folder, the cross.
  - `_build_project_row()` — The row of the chip of the project (hidden while there is none).
  - `async load_project(*_args)` — Read which project the open conversation has and show it.
  - `_refresh_project()` — Read it again in the background.
  - `_forget_project()` — Another conversation: its project is read when it opens.
  - `_render_project()` — Draw the chip of the project; no project, no row.
  - `async on_project_remove(e)` — The cross of the chip: the backend forgets the code.
  - `async on_project_click(e)` — The item of the menu: choose a folder and attach the project in it.
  - `async attach_project(session_id, folder)` — Read `folder`, show what would go and attach what was left.
  - `_skips_of(folder)` — The files of `folder` the person has taken out before.
  - `_keep_skips(folder, read, taken_out)` — Remember what was taken out of `folder`; `False` when it was not saved.
  - `async _read_project_again(session_id)` — Before a message: give the backend the code as it is now, if it has changed.
  - `_project_error_text(error)` — Why a project was not read or not taken, in words the user can act on.

## [views/chat_reading.py](../views/chat_reading.py)

What is being read right now: a line over the input while a file is on the backend.

- **`ReadingCancelled`** — The user pressed "Откажи" while the backend was reading the file.
- **`Reading`** — A file on its way: the chat it was picked in, the words, when it began, its line.
  - `cancel(e)` — "Откажи": drop the request; `_read_file` tells the one who waits for it.
- **`ChatReadingMixin`** — The line over the input while a document or a bill is being read.
  - `_build_reading_bar()` — The bar over the field, hidden, and what it is drawn from.
  - `async _read_file(session_id, text, work)` — Await `work`, the request that sends a file to be read, under a line.
  - `_stop_reading_tick()` — Nothing is being read any more, or the window closes.
  - `async _tick_readings()` — One clock for all the files: the seconds go on.
  - `_show_readings()` — Draw the files of the open chat that are being read; none hides the line.

## [views/chat_scroll.py](../views/chat_scroll.py)

Keeping the end of the conversation in view while an answer streams (P33).

- **`ChatScrollMixin`** — Scrolling of the chat list: to the end, and following a growing answer.
  - `_show_to_bottom_button(show)` — Show or hide the "to the newest" button; only a change is sent to the client.
  - `async on_to_bottom_click(e)` — The button: back to the newest message, and follow the answer again.
  - `scroll_to_bottom(settle)` — Jump to the newest message and follow what is appended after it.
  - `return_to_end()` — The chat tab was opened again: show the end of the conversation.
  - `_start_settling(delay)` — Start `_settle_at_end`; one that is still running is replaced.
  - `_stop_settling()` — The reader took over, or another chat was opened.
  - `_is_settling()` — Whether the jumps to the end still go on.
  - `async _settle_at_end(delay)` — Jump to the end again and again, until a jump moves nothing.
  - `async _scroll_to_end(duration)` — Ask the client to show the end of the list.
  - `_follow_stream()` — Keep the end of a growing answer in view, unless the reader left it.
  - `async _scroll_after_layout()` — One jump for all that came meanwhile, once the client has laid it out - and only if the reader still follows the end.
  - `_on_chat_scroll(e)` — Track whether the reader is at the bottom of the conversation.

## [views/chat_task.py](../views/chat_task.py)

The task the server walks in the open conversation: a bar over the input (plan step 3.6).

- `task_line(plan)` — The text of the bar.
- **`ChatTaskMixin`** — The bar of the task the server walks in the open conversation.
  - `_build_task_bar()` — The bar over the field, hidden: what the task is and how far it is.
  - `_start_task_watch()` — Look whether a task goes on in the open conversation (after a send, on open).
  - `_stop_task_watch()` — Another chat, or the window closes: the bar goes too.
  - `async _watch_task(session_id)` — Show the task while it goes on; when it ends, draw the report and stop.
  - `async _draw_report()` — Draw what the end of the task added to the conversation.
  - `_show_task(plan)` — Draw the bar for `plan`; `None` hides it.

## [views/chat_turns.py](../views/chat_turns.py)

One turn of the conversation: sending a message, asking again, stopping (P33).

- **`FailedTurn`** — What was sent in a turn that ended with an error or with "Спри".
- **`Stored`** — What the backend has of a turn that failed.
- `stored_part(page, turn)` — What of `turn` is in `page`, the newest messages of the conversation.
- `activity_label(silent_for)` — The text beside the wheel, `silent_for` seconds after the last frame.
- `status_label(status, lasted)` — The text beside the wheel while the backend says what the reply is doing.
- **`ChatTurnsMixin`** — Sending, regenerating and stopping an answer of `ChatView`.
  - `async _stream_response(session_id, chat_message, stream_coro, fallback_user_text)` — Consume the SSE stream and paint it with as few updates as possible.
  - `async send_message_click(e)` — Send what is in the field, in the mode chosen for it.
  - `async send_answer(message, word)` — A button under the last answer: `word` is the next message.
  - `_known_end()` — The id of the last message the backend is known to have; `None`: not known.
  - `async _send_turn(text, options, fallback_user_text, before)` — Send `text` as the person's next message and stream the answer under it.
  - `async _learn_answer_id(chat_message, session_id, question)` — The id of the answer just stored, for its 👍/👎 (P167).
  - `async regenerate_last(*_args)` — "Опитай отново" under the last answer: write it again.
  - `async _failed_turn_is_stored(failed)` — `True` when the message of a failed turn is stored and has no answer.
  - `_unsent_message(messages)` — The failed message on the screen that `messages` of the backend lack.
  - `_keep_on_screen(failed)` — Leave "Опитай отново" with a message that was not sent, below the history.
  - `async _send_again(failed, turn)` — Send a message the backend never got, in the place of the attempt that failed.
  - `_reload_if_waiting()` — Read the history again if one came while the answer was written (`load_history`).
  - `_restore_previous_answer(failed_message, previous_msg, previous_row, position)` — Put the replaced answer back after a failed regeneration.
  - `async stop_generation_click(e)` — "Спри": stop reading the answer that is being written.

## [views/code_folder.py](../views/code_folder.py)

Reading a folder with a project of code for "Проект с код" (2026-12-27).

- `_named_value(closing, signs)` — A quoted value behind the name of a secret and one of `signs`.
- **`ProjectNotRead`** — The folder is no project that can be asked about; the text says why.
- **`MaskedFile`** — What was written over in a file: how many values, and the lines as they go out.
- **`FolderProject`** — A folder as it is sent to the backend.
  - `hidden` — How many values were written over.
  - `without(paths)` — The same reading with these files taken out, as `read_folder` gives it.
  - `payload()` — The body of `PUT /chat/sessions/{id}/project`.
- `_is_sentence(value, name)` — WRONG_PASSWORD = "Паролата не е вярна" is for the screen; a phrase may be a password.
- `_is_sign(value, name)` — Whether a text of a list or a comparison is a word of the program, not a secret.
- `_opens(before, quote)` — Whether `quote` after `before` begins a text and does not end the one begun.
- `_parsed(text)` — The tree of the code; `None` for a file that is broken or of another Python.
- `_secret_name(node)` — The name of a secret `node` stands for, "" when it is none.
- `_texts_in(node, loose)` — The texts `node` may give as a value; `True` with those of a list or a dict.
- `_named_in(node)` — The secrets `node` names: the name, what holds the value, whether it is loose.
- `_hide_in_code(text, tree)` — Write over the values of the secrets the code itself names, and how many.
- `hide_secrets(text)` — `text` with the values that look like secrets written over, and how many.
- `_is_test(path)` — The tests are left out: they repeat the code they test.
- `_skipped_folder(folder)` — Hidden folders, other people's packages and virtual environments.
- `_git_files(root)` — The files of Python git keeps or would add, `None` when git cannot say.
- `_walked_files(root)` — The `*.py` files of a folder without git, at most `MAX_SEEN` names seen.
- `code_files(root)` — The files of code of the folder with their state on the disk, and how many were left out.
- `folder_stamp(folder)` — Whether the folder has changed, without reading its files.
- `_folder(folder)` — The folder as a path; `ProjectNotRead` when it is not there.
- `_digest_of(parts)` — Changes with the files and with the reader (`READER_VERSION`): a new reader sends every project again.
- `_text_of(path)` — The text of a file as Python reads it; `None` when it is not a text.
- `_parts_of(tree)` — The classes, methods and functions with their first and last line.
- `_values_of(tree)` — The names given a value outside every function.
- `_uses_of(tree, name, files)` — The files of the project `name` imports.
- `_masked_file(text, hidden, count)` — The lines of `hidden` that differ from `text`, with their numbers.
- `read_folder(folder, skipped)` — Read the code of `folder`; `ProjectNotRead` when there is nothing to ask about.
- `_project_of(folder, texts, left_out, masked)` — The project of these files: where their functions are and which uses which.

## [views/conversation_export.py](../views/conversation_export.py)

A conversation as a Markdown text, for the clipboard and for a file.

- **`ExportedMessage`** — One message of the conversation as the export needs it.
- `message_count_text(count)` — "1 съобщение", "12 съобщения".
- `sources_line(sources)` — The files an answer was based on, once each with how many passages: "a.pdf (3), b.pdf".
- `_message_markdown(message)` — One message: who, when, which model and rating, the text, and what is unfinished.
- `conversation_markdown(title, messages, exported_at, truncated)` — The whole conversation: a heading, when it was exported, then every message.
- `export_file_name(title, exported_at)` — A name for the file that is safe on Windows: "Чат 1 2026-11-20.md".

## [views/conversation_search.py](../views/conversation_search.py)

Looking for words in the conversations: reading them, matching, the piece to show.

- **`SearchedMessage`** — A message as it is searched and shown: its text without the signs of Markdown.
- **`Conversation`** — A conversation that was read: the messages oldest first.
- **`Found`** — A message with the words of the query, by its place in its conversation.
  - `message` — The message itself.
- `plain_text(content)` — The text of a message without the signs of Markdown that stand inside words.
- `async read_conversation(api_client, session_id, name, archived)` — Read a conversation back to its start, or `MAX_PAGES` pages of it.
- `_words(query)` — What is looked for, word by word, without the difference of case.
- `is_query(query)` — Whether there is enough in `query` to look for.
- `_together(words)` — The words one after another, whatever blanks or new lines are between them.
- `find_messages(conversations, query)` — The messages with every word of `query`, the newest first.
- `_pattern_in(text, query)` — What to mark in `text`: the words together when they stand so, or each of them.
- `marked(text, query)` — `text` in pieces, each with whether it is what was looked for.
- `snippet(text, query)` — The piece of a message around the first place found, on one line, as `marked`.

## [views/diary.py](../views/diary.py)

Lili's diary: what she learned about herself from the user's praise and corrections.

- `kind_label(entry)` — The kind of an entry for the screen: a correction, else a praise.
- `entry_heading(entry)` — The line over an entry: "05.12.2026 14:05 · ✏️ поправка".
- `entries_label(count)` — How many entries: "1 запис", "5 записа".
- `level_line(relation)` — The line of the level: "Ниво 2 — близка приятелка (от 08.12.2026)".
- **`DiaryView`** — The tab with the entries of the diary, the newest first (loaded as `ReadTab`).
  - `async fetch()` — The entries, the newest first.
  - `render(data)` — A card for each entry; an empty diary says when it is written in.
  - `async after_load(sequence)` — The relationship is read after the entries and shown above them; a backend without it (404 or 405) or a failure leaves the entries alone.
  - `relation_controls(relation)` — The level with the switch and the reset, her picture and her thoughts.
  - `async set_reproach(on)` — Turn the reproaches on or off; the tab is read again either way, so the switch shows what the backend has.
  - `async reset_relation()` — Start the relationship again, after a yes; the tab is then read anew.
  - `_card(entry)` — The date and the kind, the words, what happened and what she took from it.
  - `async delete_entry(entry)` — Delete an entry for good, after a yes.

## [views/emoji_picker.py](../views/emoji_picker.py)

A small emoji menu that sits above the chat input.

- **`EmojiPicker`** — Category tabs plus a scrollable grid; `on_pick(emoji)` runs on a click.
  - `_cells_for(category)` — The cells of a category, made when it is first opened.
  - `select_category(name)` — Show the emoji of `name`; an unknown or the current name is ignored.
  - `_handle_category_click(e)` — Another category was chosen.
  - `_handle_emoji_click(e)` — An emoji was chosen: hand it over.

## [views/files.py](../views/files.py)

Files view component for uploading and managing files.

- `chunk_label(count)` — "1 част", "12 части": shown only for a file that has parts at all.
- `files_label(count)` — "1 файл", "3 файла" - the Bulgarian plural.
- `embedding_key(file)` — The key of the file's state in `EMBEDDING_STATES`.
- `embedding_state(file)` — Return `(label, color, tooltip)`: whether the file can be searched yet.
- `size_label(size)` — A file size the way the list shows it: "820 B", "14 KB", "2,4 MB".
- `uploaded_label(created_at)` — The upload date in local time, day first: "14.11.2026".
- `details_label(file)` — The muted line of a file: "2,4 MB · качен на 14.11.2026".
- `visible_files(files, query, category, state, sort_column, ascending)` — The files the list shows: filtered by name, category and state, sorted.
- **`FilesView`** — The view for uploading, viewing, and managing files.
  - `_load_job()` — For `PollingTab`: the whole list.
  - `_poll_job()` — For `PollingTab`: the files that are still being processed.
  - `async on_refresh_click(e)` — The button "Обнови".
  - `async initial_load(*_args)` — Read the whole list; also after an upload and when the tab is opened again.
  - `_shown()` — What the search, the filters and "Подреди" leave, in their order.
  - `_filtering()` — Whether anything is left out: only then the count says "N от M".
  - `_count_label(shown)` — "112 файла", or "Показани 3 от 112" while something is left out.
  - `_on_filter_change(_e)` — The search, a filter or "Подреди": drawn from what is read already.
  - `_apply_status(file_id, updated)` — Refresh the state on a single card after a polled status response.
  - `async poll_statuses(*_args)` — Ask every `POLL_INTERVAL` seconds about the files that are not ready yet.
  - `async _poll_with_one_list(pending_files)` — Refresh many unfinished files with one GET /v1/files.
  - `async on_upload_click(e)` — Open the system dialog and upload what the user chose in it.
  - `async upload_files(files)` — Upload the chosen files, three at a time, and read the list again.
  - `update_list()` — Build the cards of the files that the search and the filters leave.
  - `_file_card(file)` — The card of a file: its name, whether it can be searched, its category.
  - `_show_count()` — How many files are shown, and why there are none (no update is sent).
  - `remove_file(file_id)` — Take a file that is gone off the list.
  - `create_category_change_handler(file_id)` — The handler of the category of one file; a refused choice is put back.
  - `create_delete_handler(file_id)` — The handler of the delete button of one file; it asks first.

## [views/grafana.py](../views/grafana.py)

The graphs of Grafana, started and stopped with a button in the tab "Състояние".

- `grafana_script_path(environ)` — Where `grafana.ps1` is: `LILI_GRAFANA_SCRIPT`, else the sibling GO repository.
- `no_script_text(path)` — What is said when `grafana.ps1` is not at `path`.
- `async is_running()` — Whether something listens on the port of Grafana on this computer.
- `async run_script(path, stop, popen)` — Run the script without a window and give its exit code.
- **`GrafanaCard`** — The card: whether Grafana runs, and the buttons that start, open or stop it.
  - `_show(running, problem)` — Draw whether it runs, or the problem, and the buttons that fit.
  - `async refresh()` — Ask again whether Grafana runs; not while the script works.
  - `async on_start(e)` — The button "Пусни", or "Отвори" when it runs already.
  - `async on_stop(e)` — The button "Спри".
  - `async _run(stop)` — Run the script (`stop`: with `-Stop`) and look at the port again.

## [views/links.py](../views/links.py)

Where a link in an answer goes, said before it is opened (P20).

- `link_host(url)` — The host a web link reaches, as the browser reads it; `None` when it has none.
- `ascii_host(host)` — The host as the network knows it: `xn--...` for a name with other letters.
- `shown_url(url)` — The address as it is shown in the question: cut if it is very long.
- `link_question(url)` — The text of the question "open this link?" for a web link that has a host.

## [views/look_dialog.py](../views/look_dialog.py)

The dialog "Цветове": the main colour of the window and the ones of its parts.

- `choice_label(field, choice)` — What a choice is called: "Тюркоаз", "Като основния", "По-мек".
- **`LookDialog`** — See the module. `change` saves the fields it is given and recolours the window.
  - `open()` — Show the dialog and remember the colours of now, for "Върни както беше".
  - `_now()` — The fields the dialog changes, as they are now.
  - `_choose(**wanted)` — Change what is different from now; the dialog then shows what is saved.
  - `_on_names_change(e)` — The switch "Имената в цвета на всеки".
  - `_undo(e)` — "Върни както беше": as when the dialog was opened.
  - `_use_defaults(e)` — "Стандартни цветове", from `LOOK`.
  - `_draw()` — The dots and the buttons as the settings are now (nothing is sent).
  - `_row(field)` — One line: what is coloured, the colour chosen and the dots.
  - `_dot(field, color)` — One colour to choose; `_draw` gives it its shade and the ring if it is on.
  - `_sample()` — A tab, a question and an answer, drawn with the roles the chat uses.
  - `_sample_message(name, text, color, bubble, side)` — A message of the sample at the bottom of the dialog.

## [views/maps.py](../views/maps.py)

The tab "Карти": what Lili works with, and the way of each of her answers.

- **`MapsView`** — The switch and the open one of the two screens.
  - `open_view` — The screen that is seen.
  - `async refresh(*_args)` — Read the open screen again; `main` calls this when the tab is opened.
  - `show_ways_of(entry)` — The answers `entry` of the map took part in.
  - `_on_switch(e)` — The switch between "Инструменти" and "Отговори".
  - `_draw()` — Show the chosen screen; it loads itself the first time, then it is told to.

## [views/markdown_safety.py](../views/markdown_safety.py)

Images in the model's answers become links, so nothing is fetched unasked (P20).

- `disarm_images(markdown)` — Turn the images of `markdown` into links, so nothing is fetched unasked.
- `_split_quietly(text)` — Break every `![` and `<img` with an invisible character.
- `_fenced_parts(text)` — Yield `(is_code, text)`: the fenced code blocks and what lies between them.
- `_disarm_prose(text)` — Text outside the fenced blocks; inline code in it is only split invisibly.
- `_tag_attribute(tag, name)` — The value of an attribute of an `<img>` tag, "" when it has none.
- `_img_tag_as_link(match)` — An `<img>` tag as a link to its `src`, or only its name without one.
- `_disarm_plain(text)` — Text without any code: each image becomes a link one can see. An escaped `\![` keeps its "!".

## [views/memory.py](../views/memory.py)

Memory view component for managing AI agent memory.

- `importance_or_default(value)` — The importance to send for a memory.
- `too_long_message(text)` — Why `text` cannot be saved as a memory, or `None` when it fits.
- `fact_key_tooltip(memory)` — Tooltip naming the fact a memory belongs to (set by the consolidation job).
- `importance_dropdown(value, **kwargs)` — A dropdown with every importance; `kwargs` go to the control.
- `status_view(memory)` — `(words, colour)` of the status of a memory.
- **`MemoryCard`** — The card of one memory, which owns its inline edit state.
  - `_importance_label(memory)` — "Важност 3", or nothing when the memory has none.
  - `_set_editing(editing)` — Go between reading the memory and changing it.
  - `is_edited` — True while the user has this memory open for editing.
  - `_reset_fields()` — Put the editors back to what the server last returned.
  - `_edit(e)` — The button that begins a change.
  - `_cancel(e)` — Drop the change; a card kept only for it (its memory is off the list) goes.
  - `apply(memory)` — Refresh the card from a server response without building the list again.
  - `refresh(memory)` — Show what the server has now; the fields of an open edit stay as they are.
  - `async _save(e)` — Send the change, unless nothing is changed or it is too large.
  - `async _activate(e)` — Make a memory that waits an active one; what is typed in an open change stays.
  - `async _delete(e)` — Delete the memory after a yes; a 404 means it is gone already.
- **`MemoryView`** — The main view for listing, editing, and deleting agent memories.
  - `did_mount()` — The view is on the page: read the memories, the proposals and the rules.
  - `will_unmount()` — The window closes: stop the loads and the wait of the filter.
  - `async load_memories(*_args)` — Read the memories the filter lets through; only the newest load is shown.
  - `async on_filter_change(e)` — Read again shortly after the last change of the filter.
  - `async on_refresh_click(e)` — The button "Обнови".
  - `async refresh(*_args)` — Read all three again: "Обнови", and each time the tab is opened again.
  - `async load_proposals_and_rules(*_args)` — Fill the two sections above the memories.
  - `async load_proposals()` — Show what Lili asks to keep; nothing changes when it could not be read.
  - `_on_proposal_decided(proposal, approved)` — A saved proposal changes the memories or the rules; the card keeps its result.
  - `async _reload_after_approval()` — An approved proposal is a new memory or a new rule.
  - `async load_rules()` — Show the global rules and, apart from them, the notes "Как говорим".
  - `_rule_tile(rule)` — One rule, or one note on how we talk, with its button for deleting.
  - `async delete_rule(rule)` — Delete a rule or a note, after a yes.
  - `on_new_click(e)` — Open the dialog "Нов спомен", empty.
  - `on_new_cancel(e)` — Close the dialog "Нов спомен" and save nothing.
  - `_show_new_error(message)` — Why the new memory was not taken, under its field.
  - `async on_new_save(e)` — Save the memory in the dialog; what is wrong with it is said under the field.
  - `update_list()` — Build the cards again, except the ones that are being edited.
  - `is_kept_only_for_its_edit(card)` — True for an edited card whose memory is not in the list any more.
  - `replace_memory(memory)` — Keep `self.memories` in sync without re-rendering anything.
  - `remove_card(card)` — Take the card of a memory off the list.

## [views/oracle.py](../views/oracle.py)

The "Бот" tab: the journal of what the trading bot asked the Oracle.

- `verdict_cell(decision)` — `(label, colour, tooltip)` of the verdict column.
- `mode_cell(mode, caller)` — `(label, tooltip)` of the mode column, with who asked: "активен · paper3".
- `format_time(value)` — The time of a decision in the reader's own time zone.
- `format_latency(milliseconds)` — How long the model took: "740 ms", "1.1 s"; empty when it is not known.
- `latency_cell(decision)` — `(text, tooltip)` of the "Отговор след" column.
- `reason_text(decision)` — What the reason column says: the model's reason, or why there is no verdict.
- `decision_details(decision)` — The tooltip of a row: the ids to find it in the logs, and how it was made.
- **`Progress`** — Where the evaluation stands: counts only, never how a trade ended.
  - `availability` — Share of the signals that got a reply (a `HOLD` is one); `None` before any.
  - `replied` — The signals the model said something about: `APPROVE`, `VETO` or `HOLD`.
  - `reached` — Whether every bar of the pre-registered minimum is met.
- `count_progress(decisions)` — Count the journal the way the bot's judge does (`judge-oracle`).
- `active_note_text(progress)` — The line under the counters about the active-mode questions, which they do not count.
- **`OracleView`** — The journal of the Oracle: a filterable table, newest decision first.
  - `_load_job()` — For `PollingTab`: the table and the progress block.
  - `_poll_job()` — For `PollingTab`: the new decisions, while the tab is seen.
  - `async on_refresh_click(e)` — The button "Обнови".
  - `async on_filter_submit(e)` — Enter in the field, or the search button: show only that symbol.
  - `async on_symbol_change(e)` — Emptying the field is "every symbol": there is no need to press search for it.
  - `_apply_symbol_field()` — Make the field the filter. `False` (and a complaint) if it is not a symbol.
  - `async on_more_click(e)` — The button "Покажи по-стари".
  - `async refresh(*_args)` — Read the whole tab again: the table and the progress block.
  - `async load(*_args)` — Read the newest page again for the current symbol and start the list over.
  - `async load_more(*_args)` — Add the page of older decisions after the ones on screen.
  - `async poll(*_args)` — Bring the new decisions every `POLL_INTERVAL` seconds while the tab is open.
  - `async refresh_newest()` — Put the decisions that arrived since the last look on top of the list.
  - `async refresh_progress(rebuild)` — Bring the evaluation counters up to date.
  - `async _read_journal_since(newest_known_id, page_size)` — The journal rows after `newest_known_id` and not before `EVALUATION_START`.
  - `_progress_row(label)` — One line of the progress block: what is counted, a bar and a number.
  - `_show_progress(progress)` — Draw the counters. Only counts - never how a vetoed trade ended.
  - `_show_first_page(page)` — Start the list over with `page`, the newest one.
  - `_show_loaded()` — Draw `self.decisions` and everything around the table.
  - `_touch(*dirty)` — Say when the tab was read last, and send that with `dirty`.
  - `_set_loading(loading)` — The wheel while the table is being read.
  - `_set_error(message)` — The red line over the table; `None` hides it.
  - `update_table()` — Draw a row for each decision; no update is sent.
  - `_row(decision)` — One decision; the reason is plain text, for a model that read news wrote it.

## [views/power.py](../views/power.py)

The power button: closes Lili and everything the desktop shortcut "Lili" started.

- `stop_script_path(environ)` — Where `stop-lili.ps1` is: `LILI_STOP_SCRIPT`, else the sibling GO repository.
- `no_script_text(path)` — What is said when `stop-lili.ps1` is not at `path`.
- `start_stop_script(path, popen)` — Start the script in a new, minimized console window of its own.

## [views/project_preview.py](../views/project_preview.py)

What of a folder goes to the backend, shown before "Проект с код" sends it.

- `files_text(count)` — "1 файл", "60 файла".
- `masked_lines(masked)` — The lines of a file with something written over: "12: password = "***".
- **`ProjectPreview`** — The window with the files of a folder, each with its tick.
  - `_rows()` — The files with something written over and their lines, then the others.
  - `taken_out` — The files without a tick.
  - `_show_count()` — How much goes; without a single file there is nothing to attach.
  - `_on_tick(e)` — A file was taken out or put back: count again.
  - `_on_attach(e)` — The button "Закачи".
  - `_close(answer)` — Give the answer and close; only the first one counts.
- `_heading(text)` — The title of a group of files.
- `async choose_files(page, read, skipped)` — Show what of the folder would go: the files taken out, `None` for "Отказ".

## [views/proposals.py](../views/proposals.py)

Cards for the writes the assistant proposes and the user confirms.

- `origin_warning(external_sources)` — Warning for a proposal made after the assistant read text from outside.
- `kind_label(proposal)` — What a proposal would save, in a word or two: the title of its card.
- **`ProposalCard`** — One proposal with the buttons that decide it.
  - `async _toggle_text(e)` — Show the whole text of a write to a file, or hide it.
  - `async _approve(e)` — The button "Запази".
  - `async _reject(e)` — The button "Откажи".
  - `_set_busy(busy)` — No second press while the answer is on its way.
  - `_show_result(text)` — What came of it, in the place of the buttons.
  - `async _decide(approve)` — Send the answer. Decided elsewhere already (404, 409) is said and closes the card; one that cannot be carried out (422) leaves it open.
  - `_tell_owner(approve)` — Call `on_decided`, if anybody listens.
- `_api_error_text(error, proposal)` — The backend refuses an approval (422) that cannot be done as it stands.
- `async proposal_cards(api_client, page, on_decided, kind)` — The proposals that wait for an answer, as cards; only those of `kind` if given.

## [views/read_tab.py](../views/read_tab.py)

What the tabs that show a list from the backend share (the backend's P102).

- **`ReadTab`** — A tab with a list from the backend; see the module.
  - `async fetch()` — Read the list from the backend.
  - `render(data)` — The line with the count and the controls of the list.
  - `on_missing()` — A backend without the list (404 or 405): it says so, and the list stays.
  - `async after_load(sequence)` — What is read once the list is shown; `sequence` is the number of the load.
  - `did_mount()` — The tab is on the page: read its list for the first time.
  - `will_unmount()` — The window closes: stop the first load, if it still goes on.
  - `async refresh(*_args)` — Read the list again; `main` calls this when the tab is opened once more.
  - `async on_refresh_click(e)` — The button "Обнови".
  - `async load(*_args)` — Read the list and show it; only the newest load may write its result.
  - `_show_notice(text)` — The line over the list; an empty text hides it.
- `card(*controls)` — A card of a list: its lines one under the other.
- `section(title)` — The heading of a part of a list.
- `muted(text)` — A small grey line that can be selected.

## [views/reminders.py](../views/reminders.py)

The tab "Напомняния": the reminders the backend keeps (the backend's P102).

- `when_line(reminder)` — When it comes: "Следващото: утре, сряда, 25.11.2026, в 09:00 · всеки ден".
- `reminders_label(count)` — How many: "1 напомняне", "3 напомняния".
- **`RemindersView`** — The tab with the reminders: read them, cancel one and bring one back.
  - `async fetch()` — The reminders, the next one first.
  - `async after_load(sequence)` — The ones taken away, under the list; a backend without them adds nothing.
  - `render(data)` — A card for each; without any, an example of how one is made.
  - `_card(reminder)` — The text, when it comes and the button that takes it away.
  - `_removed_card(reminder)` — One that was taken away, with the button "Върни".
  - `_undo_snackbar(reminder)` — The snackbar after a removal, with "Отмени" for 10 seconds.
  - `async restore_reminder(reminder)` — Bring it back; the list is read again either way.
  - `async cancel_reminder(reminder)` — Take a reminder away, after a yes; the snackbar then has "Отмени".

## [views/search_dialog.py](../views/search_dialog.py)

The dialog "Търсене в разговорите": the chats of the list and the archive.

- `counted(count, one, many)` — "1 разговор", "7 разговора".
- `spans(pieces)` — The pieces of a text with what was looked for in bold and in the main colour.
- **`SearchDialog`** — See the module. `open_chat` opens a chat of the list by its session id.
  - `open()` — Show the dialog and start reading the conversations.
  - `_on_dismiss(e)` — Closed while it still reads: nobody waits for the rest.
  - `async read()` — Read the chats of the list and the archive, a few at a time.
  - `_on_query_change(e)` — Each letter searches in what is read already, with no request.
  - `_show()` — Draw what is found now and send it.
  - `_draw()` — Put what is found for the typed words into the list (no update is sent).
  - `_nothing_read()` — Whether every conversation failed: then there is nothing to search in.
  - `_status_text(query, found)` — The line over the list: reading, how much is searched, how many found.
  - `_who_and_when(message)` — "Ти · вчера 14:05".
  - `_title(conversation)` — The name of the conversation, marked when it is in the archive.
  - `_row(found, query)` — One message that was found; a click shows it among the ones around it.
  - `_transcript(messages)` — Messages as one text, to read and copy.
  - `show_found(found, query)` — Show the message among the ones around it, scrolled to it.
  - `async _scroll_to_found(column)` — Bring the message into view once the client has laid the text out.
  - `_leave_for(reader, session_id)` — Close both dialogs and open the chat.

## [views/settings_copy.py](../views/settings_copy.py)

The question at the start when `settings.json` is lost and a good copy is there.

- `chats_text(count)` — "1 чат", "7 чата".
- `copy_text(copy)` — Which copy it is and what each of the two answers does.
- `async wants_copy(page, copy)` — Ask; only a clear "Започни отначало" leaves the copy.

## [views/settings_dialog.py](../views/settings_dialog.py)

Settings dialog: backend address, connection check, chat name and the user_id.

- `validate_base_url(value)` — Return `value` as a clean Base URL or raise `ValueError` with the reason.
- `is_plain_http_to_another_computer(url)` — Whether `url` is `http://` to a host that is not this computer.
- `clean_display_name(value)` — The name for the user's chat messages: trimmed, at most the allowed length.
- **`SettingsDialog`** — Modal dialog for the Base URL, the chat name and a read-only `user_id`.
  - `open(base_url, display_name)` — Show the dialog with the currently saved values and a clean state.
  - `_on_url_change(e)` — Show or hide the warning as the address is typed; nothing is asked of the backend.
  - `_cancel(e)` — Close it; nothing is changed.
  - `_save(e)` — Check the address, close and hand the clean values to `on_save`.
  - `_validated_url()` — The clean address, or `None` after marking the field as invalid.
  - `async _copy_user_id(e)` — The sign for "copied" shows only when it was.
  - `async _check_connection(e)` — Probe `/healthz` of the address in the field (saved or not).
  - `_set_checking(checking)` — The wheel while the address is being tried.
  - `_show_result(text, color)` — What the check of the address found.

## [views/shortcuts.py](../views/shortcuts.py)

The keyboard shortcuts of the chat: which key does what (pure, no Flet).

- `shortcut_action(key, ctrl, shift, alt, meta)` — What the key means in the chat (`STOP`, `RENAME`, ...), or `None`.

## [views/side_menu.py](../views/side_menu.py)

The side menu of the window: every screen of the app, in three groups.

- **`MenuEntry`** — One line of the menu. `opens` is false for one that shows a dialog: it is never the open one.
- `badge_text(count)` — The number of a badge; "99+" for more than fits.
- **`MenuLine`** — A line of the menu: an icon, its name and the badge.
  - `draw(narrow, is_open, badge)` — Set everything that can change; the caller sends the menu.
- **`SideMenu`** — The menu; the entries keep the order they are given in within their group.
  - `_entries_of(group)` — The entries of one group, in the order they were given.
  - `select(label)` — Mark `label` as the open one.
  - `set_narrow(narrow)` — Icons only, or with the names; nothing is sent when it is so already.
  - `set_badge(label, badge)` — Put a badge on `label`, or take it away with `None`.
  - `toggle_advanced()` — Fold or unfold "Разширени".
  - `_folded_badge()` — What the entries of the folded group have, together.
  - `_draw()` — Set all that depends on the width, the open entry and the badges.
  - `_redraw()` — Draw the menu and send it.

## [views/sources.py](../views/sources.py)

What the sources panel says about a source: the title, the passage, the type label and the score (P33).

- `as_source(source)` — A source as a dict: one that came in another shape is just a title.
- `source_title(source)` — The name of a source: its title, else the name of its file.
- `source_snippet(source)` — The passage of a source, under any of the names the backend has used for it.
- `source_type_label(source_type)` — The panel's name of a `source_type`; an unknown one is shown as it came.
- `format_source_score(score, score_type)` — Format a source's score for the panel.
- `source_details(src)` — The grey line under a source's title: type, chapter and page (if known) and score.

## [views/system_status.py](../views/system_status.py)

The tab "Състояние": what of the system works (the backend's P102, `GET /system/status`).

- `state_icon(check)` — The icon and its color for the state of a check (an unknown state is a problem).
- `problems(status)` — How many checks found something that should work and does not.
- `count_line(status)` — The count line: "всичко работи" or "2 проблема", with when it was checked.
- `started_line(status)` — Since when the server runs and with which code; empty when it does not say.
- `code_text(code)` — The commit the backend was built from ("код 0095ae1 от …"); empty for none.
- `check_card(check)` — The card of a check: its icon, its name and what it found.
- **`SystemStatusView`** — The tab with the state of the system, and the button of Grafana.
  - `async load(*_args)` — The checks of the backend and, on its own, whether Grafana runs.
  - `async fetch()` — The checks of the backend, as it runs them now.
  - `render(data)` — A card for each check, then since when the server runs and which code.

## [views/theme.py](../views/theme.py)

The look of the app: two themes, and the names the views use for colours.

- **`Shade`** — One colour as a text and as the bubble under it: for the dark, the light theme.
- **`Ground`** — A background and the letters on it, for the dark and for the light theme.
- `_shade_of(color, look)` — The entry of `SHADES`: "as the main one" and "as the letters" are looked up in `look`.
- `_mix(base, tint, share)` — `base` with `share` (0 to 1) of `tint` in it.
- `ground_shades(background, look)` — The roles a background and its letters are drawn with, in the theme that is on.
- `shade(color, look)` — The very shade `color` is drawn in, in the theme that is on.
- `_theme(look, name)` — The theme `name` in the colours of `look`, whichever theme is on there.
- `dark_theme(look)` — The dark theme in the colours of `look` (`None`: the default ones).
- `light_theme(look)` — The light theme in the colours of `look` (`None`: the default ones).
- `code_theme(page)` — The colours of a code block that fit the theme that is on.
- `apply_theme(page, look)` — Put the theme and the colours of `look` (`LOOK` of the settings) on `page`.

## [views/timeline.py](../views/timeline.py)

How a moment is written next to a message and in an export of the conversation.

- `now()` — The present moment in the time of this computer (a function, so tests can fix it).
- `when_label(moment, at)` — The time of a message for the screen: "14:05", "вчера 14:05", "14 ноември, 14:05".
- `full_label(moment)` — The time with the whole date, for a file: "20.11.2026 14:05".

## [views/tool_map.py](../views/tool_map.py)

The map of the tools: everything Lili works with, in one list (the backend's P182).

- `bad_ends(entry)` — How many times it did not go well.
- `own_calls(entry)` — How many of the counted calls of a tool Lili chose herself.
- **`Choice`** — A filter of the map: its words and which entries it leaves.
- `times_text(count)` — "1 път", "12 пъти".
- `used_line(entry)` — How many times and when last: "12 пъти · последно вчера 14:05".
- `chosen_line(entry)` — Who chose the tool: "сама 9, от кода 1" ("" for what no answer has called).
- `look_of(entry)` — The mark of an entry; a state this client does not know shows its own name.
- `day_text(day)` — "2026-12-23" as "23.12.2026"; what is no date stays as it is.
- `measured_line(entry)` — When it was measured and what came out; "" for never.
- `results_line(entry)` — How its uses ended: "Завърши: добре 12, не успя 1" ("" when it is not counted).
- `has_ways(entry)` — Whether there are answers to show: a use counted in the passports.
- `map_line(tools)` — What was counted: "Преброени 37 отговора от 21.12.2026 · включиха се 41 от 109".
- **`ToolMapView`** — The map with its two choices: the window of the counts and what is shown.
  - `async fetch()` — The map for the period that is chosen.
  - `render(data)` — The groups, with the entries the filter leaves.
  - `_on_choice(e)` — Another choice needs no request: what was read is drawn again.
  - `_group(group, shown)` — The heading of a group and its entries; the steps also by their part.
  - `_entry(entry)` — An entry: its mark, its name, its uses, and the details when it is open.
  - `_on_open(key, is_open)` — Remember which entries are open: they stay so when the map is read again.
  - `_details(entry, look)` — What an open entry says: the way to it, the counts and what the review found.

## [views/ui_utils.py](../views/ui_utils.py)

Small helpers shared by the views.

- `is_mounted(control)` — True while `control` is part of the page that is on screen.
- `safe_update(owner, *controls)` — Update `controls` (or `owner` when none are given) if they are mounted.
- `open_dialog(page, dialog)` — Show a dialog, a bottom sheet or a snackbar on the page.
- `has_open_dialog(page)` — Whether a dialog or a bottom sheet shown by `open_dialog` is still open.
- `close_dialog(dialog)` — Close this very dialog.
- `_service(page, service_type)` — The one service of its kind of a page (clipboard, links), made when needed.
- `async copy_text(page, text)` — Put `text` on the clipboard; `False` (and a line in the log) if it failed.
- `async open_url(page, url)` — Open `url` in the system browser; `False` (and a line in the log) if it failed.
- `is_unexpected(error)` — Whether `error` is a bug rather than something that happens to a client.
- `file_kind(name)` — What the log says of a file of the user instead of its name: its type.
- `error_for_log(error)` — The text of `error` for the log: without a path or a name of the user's.
- `error_detail(error)` — Short text for the tail of "Грешка при ...: <detail>" messages.
- `describe_error(error)` — User-facing text that tells apart the ways a chat request can fail.
- `show_snackbar(page, message, success)` — Show a red (error) or green (success) snackbar on the given page.
- `show_notice(page, message)` — Show a grey snackbar: what is said is neither an error nor a success.
- `_show_toast(page, message, color)` — What the snackbars share.
- `async confirm_dialog(page, title, message, confirm_text, cancel_text, destructive)` — Awaitable modal confirmation; returns True only when the user confirms.
- **`Choice`** — A button of `choice_dialog`: what it returns, its text, and whether it is red.
- `async choice_dialog(page, title, message, choices, cancel_text)` — Awaitable modal question with several answers; the key of the one chosen.
- `async delete_on_backend(page, delete, what, log_what)` — Run `delete`; `True` when the thing is gone, also when it already was.
- **`PollingTab`** — The lifecycle of a tab that loads once it is mounted and polls while it is seen.
  - `_init_polling()` — The state of the mixin; the view calls it in its `__init__`.
  - `_load_job()` — The coroutine that fills the tab once it is on the page.
  - `_poll_job()` — The loop that refreshes the tab while it is the visible one.
  - `did_mount()` — The tab is on the page: load it once, and poll if it is the visible one.
  - `set_active(active)` — Poll only while this tab is the visible one.
  - `will_unmount()` — The window closes: stop the poll and the load.
  - `_stop_polling()` — The tab is not seen any more.

## [views/user_files.py](../views/user_files.py)

The files the assistant keeps for the user: notes, lists, drafts it wrote down.

- `usage_label(listing)` — What the files take of what they may: "3 файла · 12 KB от 20,0 MB".
- `library_error_text(ex)` — What the user is told when a file could not go into the library.
- `file_subtitle(info)` — The line under the name of a file: its size and when it was changed.
- **`UserFilesView`** — The tab with the files of the assistant (loaded as `ReadTab`, Ф7 в).
  - `listing` — The files as last read.
  - `async fetch()` — The files Lili keeps, with what they take.
  - `render(data)` — One line for each file.
  - `on_missing()` — The file tools are off, or the backend is older: say so and show no files.
  - `async after_load(sequence)` — The files Lili asks to write, over the list.
  - `_show_disabled()` — The backend has the files off: say how they are turned on.
  - `_tile(info)` — One file: its name, size and time, and the buttons.
  - `async load_proposals(sequence)` — The writes to files that wait for an answer. A failure leaves the list as it was.
  - `_on_proposal_decided(proposal, approved)` — An approved write changes the files; the card keeps its result.
  - `async open_file(info)` — Show the text of a file in a dialog.
  - `_show_text_dialog(name, text)` — The text in a dialog, with the previous version one click away.
  - `async add_to_library(info)` — The second store: a copy of the file goes into the library, where it stays as it is; the file here can still be changed or deleted.
  - `async delete_file(info)` — Delete a file with its previous version, after a yes.

## [views/ways.py](../views/ways.py)

The answers that have a map, and the map of the chosen one (the backend's P182).

- `who_line(line)` — Who answered: "кодът: напомняне", or "моделът" with the tools it called.
- `answers_label(count)` — "1 отговор", "50 отговора".
- **`WaysView`** — The list at the left, the map of the chosen answer at the right.
  - `filter_by(entry)` — Only the answers of `entry` from the next load on; `None` for all.
  - `async _on_all(e)` — Back to all the answers, from the ones of one entry of the map.
  - `async fetch()` — The last `MOST_ANSWERS` answers, or those one entry took part in.
  - `render(data)` — One line for each answer.
  - `_row(line)` — A line of the list: the start of the question, when, who answered, how long.
  - `_row_color(message_id)` — The chosen answer stands out.
  - `async _on_row(line)` — Read the way of `line` and draw it; only the newest choice may be drawn.

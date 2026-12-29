# lib

## How to Install

## What is inside

- `HttpServer.py` — HTTP/1.1 server: routes (`setReqHandler`), request
  bodies (plain and streamed), Range/ETag, gzip, keep-alive, CSRF
  helpers, `Response`/`FileResponse`.
- `Task.py` — the threads of the project: `Task(name, fn)`, start/stop,
  periodic tasks, state; the application never starts a `threading.Thread`
  of its own.
- `Syslog.py` — the log lines (`Syslog: ...` in stdout and the journal).
- `ConfParser.py` — the configuration files: JSON with `#` comments,
  `.configs_dir`.
- `common.py` — `fileGetContent`/`filePutContent`/`filePutAtomic`,
  `humanSize`, `now`/`nowMs`, `wildcardMatch`, `confInt`/`confStr`.
- `Storage.py` — long-living key/value storage.
- `HttpClient.py` — an outgoing HTTP request (the sync client uses it to
  ask the server for actualization).
- `StrontiumTpl.py` — the template engine of the server pages (and
  `StrontiumTpl_Error.py` — `StrontiumTpl.Error`): the same templates and
  the same API as `www/js/StrontiumTpl.js` plus the INSERT blocks and the
  static ASSIGN of the PHP engine; see `technical_specifications.txt`
  27.10.

## StrontiumTpl in Python (example)

```python
from StrontiumTpl import StrontiumTpl

tpl = StrontiumTpl()
tpl.openFile('www/preview.html')          # blocks: meta, photo, video, ...
tpl.assign(None, {'title': 'Фото 1'})     # marks of the page itself
tpl.assign('meta', {'attr': 'property', 'name': 'og:title',
                    'content': 'Фото 1'})  # one row of the block "meta"
tpl.assign('caption', {'text': 'Фото 1'})
page = tpl.result()                        # the filled page
```

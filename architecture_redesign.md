# Техническое задание: редизайн внутренней архитектуры классов, объектов и сущностей

Документ описывает реструктуризацию внутреннего кода фотоальбома без
изменения функционала, форматов хранения, HTTP API и поведения интерфейса.
Цель редизайна — перейти от набора классов-контейнеров с функциями к явной
объектной модели: у каждого класса есть свой объект (сущность, значение,
связь, коллекция, политика или сервис), состояние и инварианты.

ПРИМЕЧАНИЕ (второй заход, 27.5): часть решений этого документа уточнена
по требованию владельца — сущности и значения, относящиеся к альбому,
стали его частями (`Album.Link`, `Album.Links`, `Album.Tags`,
`Album.Privacy`, `Album.Meta`, `Album.Blob`, `Album.Photo`,
`Album.Video`), доступные пользователю альбомы — `UsersUser.Scope`, а
композиционный корень называется `Application` (бывший `PhotoAlbum`).
Актуальное состояние — `software_design_requirements.txt`, разделы 17,
20.5 и `project_architecture.txt`.

## 1. Границы работ

### 1.1. Входит

- Пересмотр классов и модулей `src/*.py` (и связанных частей `lib/*.py`):
  выделение сущностей, value-объектов, коллекций, связей, сервисов,
  парсеров и презентеров.
- Перенос методов в классы, которым они принадлежат по смыслу.
- Замена «сырых» словарей, списков и строк (путей, `blobName`, `hash`,
  метаданных) объектами-значениями и объектами-коллекциями там, где у
  данных есть поведение или инварианты.
- Устранение god-объектов, циклических зависимостей и склейки классов
  через `Albums.Blobs = ...` / `Albums.Folder = ...`.
- Сохранение/расширение автотестов: редизайн не принимается, пока весь
  набор тестов не зелёный.
- Обновление документации: `technical_specifications.txt` (раздел 24.5,
  25, 27), `README.md`.

### 1.2. Не входит

- Изменение пользовательских функций, текстов интерфейса, REST API,
  HTTP-статусов, форматов `metadata.json`, `<hash>.json`, `users.json`,
  `tree.json`, `linkmap.json`, `audit.log`, `status.json`, `stats.json`.
- Изменение раскладки хранилища (`albums/`, `blob_photo/`, `blob_video/`,
  `.cache/`, `archives/`).
- Новые внешние зависимости: только стандартная библиотека Python 3.8;
  Pillow и ffmpeg/ffprobe остаются опциональными.
- Конвертация видео и другие новые возможности (см. раздел 26 ТЗ).

## 2. Термины и критерии «класс = объект»

1. **Класс** — шаблон для построения объектов: хранит состояние
   экземпляров и реализует их поведение.
2. **Объект** — экземпляр с идентичностью, состоянием, поведением и
   инвариантами. Материальность не обязательна: коллекция, связь,
   политика, метаданные, сессия — тоже объекты.
3. **Сущность (entity)** — объект с идентичностью и жизненным циклом:
   `Blob`, `Photo`, `Video`, `Album`, `Link`, `User`, `Session`.
4. **Value-объект** — неизменяемый объект по значению: `BlobHash`,
   `BlobName`, `AlbumPath`, `BlobMeta`, `ExifInfo`, `VideoInfo`,
   `GpsPoint`, `ShareSettings`, `Tags`, `Permissions`, `UserOptions`.
5. **Коллекция** — объект, владеющий набором однотипных объектов и
   операциями над ним: `Albums`, `Blobs`, `Links`, `Users`, `Sessions`.
   Наружу не отдаётся как «сырой» `dict`/`list`, если у набора есть
   поведение (поиск, добавление, удаление, проверка уникальности).
6. **Сервис** — объект с внедрёнными зависимостями и, как правило, без
   собственной долговременной идентичности: `Actualizer`,
   `UploadService`, `ShareService`, `SearchService`, `SummaryService`,
   `BlobImporter`, `IntegrityChecker`, `ArchiveService`, `SyncService`,
   `StatusManager`, `AuditLog`.
7. **Парсер** — объект/функция, читающая внешний формат и возвращающая
   value-объект: `ExifParser`, `VideoParser` (`Mp4Reader`, `MkvReader`,
   `AviReader`), `ImageHeader`. Парсер имеет право на своё состояние
   (файл, буфер, смещения), но не является доменной сущностью.
8. **Презентер** — объект, превращающий сущности в JSON-словари ответов
   API (`photoDict`, `folderBrief`, `folderDict`, `mediaInfo` и т.п.).
   Сырые словари допустимы только на границе JSON/HTTP.
9. **Вложенные классы-части.** Сохраняется принятый в проекте приём
   группировки: владелец + вложенные классы/подклассы
   (`Albums.Album`, `Albums.Link`, `Blobs.Blob`, `Blobs.Photo(Blob)`,
   `Blobs.Video(Blob)`, `Users.User`, `HttpServer.Response`). Вложенный
   класс — полноценный объект со своим состоянием и поведением, а не
   набор `@staticmethod`.
10. **Класс без состояния** для набора независимых функций — это модуль
    (функции верхнего уровня), а не класс-неймспейс. Класс с
    `@staticmethod` допустим только как именованная группа чистых
    операций, если это прямо оправдано (например, `BlobHash.parse`).

## 3. Диагноз текущего кода

| Класс | Методов / полей | Проблема |
|---|---|---|
| `Albums` (`src/Albums.py`) | 115 / 16 | God-объект: пути, миграции, актуализация, папки, загрузка, перенос, поиск, шаринг, презентация, архивы, целостность, сводка/статистика. |
| `AlbumsFolder` (`src/Albums_Folder.py`) | 34 / 18 | Единственная сущность-папка, но анемичная: 30+ getter/setter; `saveMeta()` зависит от всего `Albums`; связи — `dict[str, str]`. |
| `AlbumsBlobs` (`src/Albums_Blobs.py`) | 86 / 12 | Смешаны реестр блобов, импорт, метаданные, квоты, очистка сирот, целостность, миниатюры, постеры, EXIF/видео. |
| `AlbumsBlobsExif` | 22 / 2 (`blobs`, `log`) | Класс-неймспейс без состояния; результат — сырой `dict`. |
| `AlbumsBlobsVideoMeta` | 62 / 2 (`blobs`, `log`) | Класс-неймспейс; `readAvih`, `readStsd`, `ebml*` — детали контейнеров, а не поведение видеофайла; результат — `dict`. |
| `AlbumsTree` (`src/Albums_Tree.py`) | 8 / 6 | Название вводит в заблуждение: это производный кэш `tree.json`, а не иерархия/соседство альбомов. |
| `AlbumsAccess` | 22 / 2 | Удачный объект-политика на запрос; терминологически ближе к `AccessPolicy`/`Viewer`. |
| `Users` + `UsersUser` | 20 + 35 | Ближе к модели, но сущность `User` анемична, сессии/опции — сырые объекты. |
| `UiHttpHandlers` | 80 / 53 | God-controller всех HTTP-маршрутов. |

Признаки процедурного стиля:

- `folder.links` — `{linkName: blobName}`, 58 обращений к `.links`;
- `blobName.split('.')[0]` повторяется в 15+ местах вместо `BlobHash`/`Blob`;
- `AlbumsBlobs.meta()` возвращает `dict` с ручным whitelist'ом полей; новый
  блок (EXIF, видео) требует правок в нескольких местах;
- `Albums` строит JSON-словари (`photoDict`, `folderDict`, `rootDict`) и
  одновременно выполняет доменную логику;
- `AlbumsFolder.saveMeta()` вызывает `Albums.writeJson()` — сущность
  зависит от god-объекта;
- циклические импорты и присваивания `Albums.Blobs = AlbumsBlobs`,
  `Albums.Folder = AlbumsFolder`, `AlbumsBlobs.Exif = ...` внизу файлов.

## 4. Целевая объектная модель

### 4.1. Корень приложения

`PhotoAlbum` — композиционный корень (уже есть): создаёт и связывает
`ConfPhotoAlbum`, `Syslog`, `Users`, `Blobs`, `Albums`, `AuditLog`,
`StatusManager`, `ExternalChanges`, `Ui`; отвечает за `start/destroy`.
Не содержит доменных методов папок/файлов.

### 4.2. Объекты медиа (владение — `Blobs`)

```
Blobs                       # коллекция/хранилище блобов
  Blobs.Blob                # базовый блоб: hash, ext, blobName, kind, meta
  Blobs.Photo(Blob)         # фото: width, height, orientation, thumb
  Blobs.Video(Blob)         # видео: duration, width, height, codec, poster
  Blobs.Meta                # метаданные блоба (value/entity)
  Blobs.ExifInfo            # value-объект EXIF
  Blobs.VideoInfo           # value-объект метаданных видео
  Blobs.ExifParser          # парсер EXIF
  Blobs.VideoParser         # парсер контейнеров
    VideoParser.Mp4Reader
    VideoParser.MkvReader
    VideoParser.AviReader
```

`Blob` / `Photo` / `Video`:

- идентичность — `BlobHash` (sha256); `blobName = "<hash>.<ext>"` строится
  только внутри `Blob`/`Blobs`;
- свойства `Photo`: `width`, `height`, `orientation`, путь миниатюры;
- свойства `Video`: `duration`, `width`, `height`, `codec`, `poster`,
  `playback` (в перспективе);
- методы `Photo`: `readExif() -> ExifInfo`, `imageSize()`,
  `ensureThumbnail()`, `fillSize()`;
- методы `Video`: `readMetadata() -> VideoInfo`, `probe()`,
  `ensurePoster()`, `duration()`;
- общие методы `Blob`: `path()`, `exists()`, `verify()`,
  `quarantine()`, `remove()`, `links()` (обратная связь), `metaPath()`,
  `ensureMeta()`;
- `Blobs` (коллекция/репозиторий): `byHash()`, `byName()`, `all()`,
  `scan()`, `importBytes()`, `importStream()`, `importFile()`,
  `removeOrphans()`, `cleanupOrphans()`, `verifyAll()`, `recalcCache()`,
  `pendingMeta()`, `fillMeta()`, `freeSpace()`, `checkSpace()`,
  `checkSizeLimit()`.
- `Blobs.Meta`: `origName`, `mime`, `size`, `width`, `height`, `added`,
  `updated`, `description`, `tags` (`Tags`), `privacy` (`PrivacyLevel`),
  `createdBy`, `exif` (`ExifInfo`), `video` (`VideoInfo`),
  `descriptionSource`; `toJson()/fromJson()`, `update(...)`,
  `resolveConflict(other)` по `updated`.
- Низкоуровневый разбор не живёт в `Blobs.Video`:
  `readAvih()`/`readStsd()`/`ebmlId()` — методы объектов-ридеров
  `Mp4Reader`, `MkvReader`, `AviReader` (у каждого своё состояние: файл,
  буфер, смещения) или чистые функции модуля. `Video.readMetadata()`
  выбирает ридер по сигнатуре файла/расширению и возвращает `VideoInfo`.
- `ExifParser` и `VideoParser` — сервисы без доменной идентичности;
  допустимы и как модули с функциями, если у них нет состояния.

### 4.3. Альбомы, ссылки, иерархия (владение — `Albums`)

```
Albums                     # коллекция альбомов + иерархия
  Albums.Album             # экземпляр альбома (папка)
  Albums.Link              # ссылка (симлинк) альбома на блоб
  Albums.LinkCollection    # коллекция ссылок альбома
  Albums.TreeCache         # производный tree.json
  Albums.Access            # политика доступа (или AccessPolicy)
```

- `Albums` — именно коллекция: `byPath()`, `byName()`, `byShareToken()`,
  `roots()`, `children(album)`, `siblings(album)`, `iter()`,
  `createAlbum()`, `deleteAlbum()`, `moveAlbum()`, `rebuildFromFs()`
  (последнее делегирует `Actualizer`), `search` делегирует
  `SearchService`. Никакой загрузки, EXIF, JSON-презентации и квот.
- `Albums.Album` — сущность альбома: `path: AlbumPath`, `name`,
  `description`, `tags: Tags`, `privacy`, `share: ShareSettings`,
  `createdBy`, `entries: LinkCollection`; `parent()`, `children()`,
  `addBlob(blob, name)`, `removeLink(name)`, `rename(title)`,
  `moveTo(parent)`, `saveMeta()`, `link(name)`, `linksForBlob(hash)`.
  `saveMeta()` пишет свой `metadata.json` через узкий `MetaWriter`/репозиторий
  путей, а не через весь `Albums`.
- `Albums.Link` — сущность связи «альбом ↔ блоб»: `album`, `name`,
  `blob` (`Blobs.Photo`/`Video`), `symlinkPath()`; методы
  `createOnDisk()`, `replaceOnDisk()`, `removeFromDisk()`, `validate()`.
  Один `Blob` может иметь много `Link` в разных альбомах:
  `Blob.links()` / `Album.entries.byHash()` дают обратную связь.
- `Albums.TreeCache` — бывший `AlbumsTree`: производный кэш/бэкап
  `tree.json`; `load/save/rebuild`, не является моделью соседства.
  Соседство — `Album.parent()`, `Albums.children()`, `Albums.siblings()`.
- `Albums.Access` (`AlbumsAccess`) — объект-политика на запрос:
  `canViewAlbum`, `canViewBlob`, `canCreate`, `canModifyAlbum`,
  `canDeletePhoto`, `canEditPhotoMeta`, `hiddenCounts`; получает
  `user` и коллекцию, не содержит собственных доменных данных.

### 4.4. Пользователи

```
Users
  Users.User
  Users.Session
  Users.SessionCollection
  Users.Options            # Permissions/UserOptions: is_admin, can_view_private,
                           # read_only, show_superprivate, FolderScope
```

`Users` — коллекция/репозиторий (`users.json`, `register`, `byLogin`,
`byId`, `byAuthCode`, `update`, `delete`, `ensureAdmin`). `User` —
сущность (идентичность, пароль-хеш, сессии, опции, enable/disable);
методы `issueSession()`, `revokeSession()`, `checkPassword()`,
`publicInfo()`, `adminInfo()` (или презентер). `FolderScope` — value-объект
доступных папок с `allows(path)`. `Session` — value-объект
`code/expired`.

### 4.5. Сервисы

| Сервис | Ответственность |
|---|---|
| `Actualizer` | обход `albums/`, импорт файлов через `Blobs`, создание/починка `Link`, переименование папок по `metadata.json`, пересборка `TreeCache`, очистка сирот, прогресс и предупреждения |
| `BlobImporter` | `importBytes`, `importStream`, `importFile`: sniff MIME, sha256, атомарная запись, дубликаты, лимиты/квоты |
| `UploadService` | `uploadMedia`, `uploadDateMedia`, `uploadPhoto`, `uploadDatePhoto`, `copyPhotos`, `movePhotos`; создание папки даты по EXIF |
| `MediaInspector` | `fillMeta`, `fillPhotoSize`, `ensureThumb`, `ensurePoster`, вызов парсеров и `Blobs.Meta` |
| `IntegrityChecker` | `verifyAll`, `checkIntegrity`, `quarantineBlob` |
| `ShareService` | `shareEnable/Disable/Active`, `shareToken`, публичное дерево/фильтрация |
| `SearchService` | поиск по альбомам и медиа с учётом `Albums.Access` |
| `SummaryService` | `summary`, `videosTop`, `heavyFolders`, `statusWarnings`, `statsSnapshot`, `linkMap` |
| `Presenter` | `photoDict`, `folderBrief`, `folderDict`, `rootDict`, `publicFolderDict`, `mediaInfo` — только JSON-словари на границе |
| `ArchiveService` (бывш. `Archives`) | создание/состояние/удаление ZIP, лимиты, срок жизни, share-архивы |
| `SyncService` + `SyncPlan` | синхронизация (`Sync`, `SyncFiles.plan`) |
| `StatusManager` + `StatusProgress` | фоновые задачи и `.cache/status.json` |
| `AuditLog` | запись/чтение `audit.log`, фильтры/страницы |
| `ExternalChanges` | периодическая проверка `actualize.request` |
| `HttpServer` + `Response`/`FileResponse`/`ReqHandler`/`Connection` | транспорт, Range/ETag, CSRF, безопасность (остаётся сервисом) |
| `Ui` + контроллеры | HTTP-маршруты; `UiHttpHandlers` разбить по ресурсам (альбомы, медиа/загрузка, пользователи, статус, шаринг) |

### 4.6. Value-объекты и коллекции вместо сырых данных

| Сейчас | Станет |
|---|---|
| `hash` / `blobName` / `ext` как строки | `Blobs.BlobHash`, `Blobs.BlobName` (валидация, `hash()`, `ext()`, `blobName()`) |
| путь папки строкой (`a/b`) | `Albums.AlbumPath` (`parts`, `parent()`, `name()`, `child()`, `displayPath()`, `normalize()`, запрет `..`) |
| `folder.links = {name: blobName}` | `Albums.LinkCollection` (`byName`, `byHash`, `add`, `remove`, `rename`, `__iter__`) |
| `meta` dict | `Blobs.Meta` (`toJson/fromJson`, `update`, `resolveConflict`) |
| `tags: list[str]` | `Tags` (нормализация, дедупликация, `contains`, `toList`) |
| `privacy: str` | `PrivacyLevel` (public/private/superPrivate, проверки) |
| `shareToken/shareExpired/shareSubfolders/...` полями | `ShareSettings` value-объект + методы `isActive(now)`, `enable(lifetime, userId)`, `disable()` |
| `user.options` dict | `Users.Options` + `FolderScope` |
| `gps: dict` | `Blobs.GpsPoint` (`lat`, `lon`, `alt`, `isValid`) |
| `exif`/`video` dict | `Blobs.ExifInfo` / `Blobs.VideoInfo` |
| списки/словари в API-слоях | презентеры на границе; внутри — объекты и коллекции |

## 5. Карта переноса ответственностей

### 5.1. `Albums.py` (2368 строк)

| Текущие методы | Куда |
|---|---|
| пути, `ensureDirs`, `writeJson`, `_readJson` | `StoragePaths`/`StorageFs` (инфраструктура) |
| миграции `blob/`→`blob_photo/`, `posters/`, `cleanupTmp` | `Actualizer`/`StorageFs` |
| именование (`normalizeTags`, `transliterate`, `titleToDirName`, `uniqueDirName`, `uniqueLinkName`, `cleanLinkName`, `normalizePath`, `displayPath`, `breadcrumbs`) | `Albums.Naming`/`Albums.AlbumPath` (чистые функции или методы value-объектов) |
| `actualize`, `_scanDir`, `_createSymlink`, `restoreLinks`, `ensurePosters`, `checkIntegrity` | `Actualizer` (ссылки создаёт `Albums.Link`) |
| операции папок (`createFolder`, `updateFolder`, `deleteFolder`, `createDateFolder`, `folderByName`, `rootFolders`, `childFolders`, `folderCanDelete`, `reparentSubtree`) | `Albums` (коллекция) и `Albums.Album` |
| загрузка/копирование/перенос/удаление ссылок | `UploadService`, `Albums.Album`, `Albums.Link` |
| `updatePhotoMeta`, `setPhotosTags`, `mediaInfo`, `photoFolders` | `Blobs`/`Blobs.Meta`, `Albums.LinkCollection`, `Presenter` |
| `photoDict`, `folderBrief`, `folderDict`, `rootDict`, `publicFolderDict`, `folderCover` | `Presenter`/`PublicPresenter` |
| `search` | `SearchService` |
| `shareEnable/Disable/Active`, `sharesList`, `share*Visible`, `publicFolderDict` | `ShareService` + `ShareSettings` + `PublicPresenter` |
| `saveLinkMap`, `linkMap`, `videosTop`, `heavyFolders`, `summary`, `statusWarnings`, `saveStatsSnapshot`, `blobSize`, `mediaTree` | `SummaryService`/`ArchiveService` |
| `deleteMediaHash`, `deleteLink`, `_transferPhotos`, `repathSubtree` | `Albums.Link`/`UploadService`/`Blobs` |

### 5.2. `Albums_Blobs.py` (1561 строк)

| Текущие методы | Куда |
|---|---|
| `dirPath`, `blobPath`, `metaPath`, `thumbPath`, `posterPath`, `scanPhysical`, `allPhysical`, `blobNameByHash`, `exists` | `Blobs` (коллекция/реестр) |
| `sniffMime`, `sniffVideoMime`, `mimeByExt`, `kindForMedia`, `extForBody`, `isImageFile`/`isVideoFile`, `defaultMeta`, `meta`, `saveMeta`, `ensureMeta`, `updateMeta` | `Blobs.BlobHash`/`Blobs.Meta`/`Blobs` |
| `importBytes`, `importStream`, `importFile`, `_storeBody`, `checkSizeLimit`, `checkSpace`, `checkUpload`, `freeSpace`, `quota*` | `BlobImporter`/`Blobs` |
| `_ffprobeInfo`, `_ffprobeJson`, `_durationByHeader`, `videoInfo`, `ensurePoster` | `Blobs.Video` + `VideoParser` + `PosterMaker` |
| `resolveConflicts`, `cleanupOrphans`, `removeBlob`, `verifyBlob`, `quarantineBlob`, `recalcMetadataFile` | `Blobs`/`IntegrityChecker`/`StorageFs` |
| `metaBlocks`, `fillMetaOf`, `needMeta`, `pendingMeta`, `fillMeta`, `metaKey`, `metaBlockDone` | `MediaInspector` + `Blobs.Meta` |
| `ensureThumb`, `imageSizeFromFile`, `fillPhotoSize`, `imageSize`, `imageSizeByHeader`, `orientationSize` | `Blobs.Photo` + `ImageHeader` |

### 5.3. Парсеры

- `AlbumsBlobsExif` → `Blobs.ExifParser` (или модуль `ExifParser.py`):
  `fromFile`, `fromBody`, `fromJpeg/fromPng/fromWebp/fromTiff`,
  `fromPillow`, `build` возвращают `Blobs.ExifInfo` (value-объект) либо
  `None`. Низкоуровневые `readIfd/decodeValue` — приватные методы
  парсера/функции модуля.
- `AlbumsBlobsVideoMeta` → `Blobs.VideoParser` с вложенными
  `Mp4Reader`, `MkvReader`, `AviReader` (или чистые функции модулей
  `VideoParseMp4/Mkv/Avi`); на выходе `Blobs.VideoInfo`.
  Метод `readAvih` принадлежит `AviReader`, а не `Video`.

### 5.4. `Albums_Tree.py`

`AlbumsTree` → `Albums.TreeCache` (или `StorageTreeSnapshot`):
`load`, `save`, `rebuild(folders)`, `foldersData`. Название и docstring
явно говорят, что это производный кэш. Соседство альбомов реализуется
`Album.parent()`, `Albums.children()`, `Albums.siblings()`.

### 5.5. `Users`, `Users_User`

`Users` — коллекция; `Users.User` — сущность; `Users.Session` —
value; `Users.Options`/`FolderScope`; сериализация в `users.json`
сохраняет текущий формат (включая `authCode`/`authCodes`/`options`).

### 5.6. `UiHttpHandlers`

Разбить на контроллеры/части (можно вложенные классы `Ui.HttpHandlers`
или отдельные сервисы): `AuthController`, `UsersController`,
`AlbumsController`, `UploadController`, `MediaController`,
`StatusController`, `ArchiveController`, `ShareController`. У каждого —
свои методы-маршруты; общие помощники (`userAccess`, `visibleFolder`,
`adminOnly`, `audit`) — в `RequestContext`/`Ui.Access`.

## 6. Инварианты и правила редизайна

1. Внешние форматы и API не меняются: `albums/<path>/metadata.json`,
   `blob_photo/<hash>.json`, `tree.json`, `linkmap.json`, `users.json`,
   `audit.log`, `.cache/status.json`, JSON-ответы и HTTP-статусы.
2. `blobName.split('.')[0]` и разбор `hash`/`ext` — только внутри
   `Blobs.BlobHash`/`Blobs.Blob`. Остальной код работает с `Blob`.
3. `Albums.Album` и `Albums.Link` — единственные места, меняющие
   `metadata.json` папки и симлинки; `Albums` не знает про EXIF/видео.
4. `Albums.Blob`/`Photo`/`Video` не знают про папки; обратная связь —
   через `LinkCollection`/`Blob.links()`.
5. Никаких `Albums.Blobs = ...`/`Albums.Folder = ...` monkey-patch внизу
   файлов; зависимости передаются через конструктор (composition root —
   `PhotoAlbum`). Вложенные классы объявляются в своих модулях и
   прикрепляются в одном месте (`Albums.py`/`Blobs.py`) без циклических
   импортов, либо импортируются как отдельные классы, если цикл возникает.
6. JSON-словари создаются только в презентерах и хранилище (serialization);
   доменные методы возвращают объекты/value-объекты.
7. Потокобезопасность: сохранить существующие блокировки и их порядок
   (сначала `Albums`/`Status`, затем `Blobs`), не допускать дедлоков;
   коллекции и сущности используют общий `RLock` владельца или явный
   lock-объект.
8. Python 3.8, только стандартная библиотека; Pillow/ffmpeg опциональны
   (как сейчас). Комментарии в коде — на английском, тексты интерфейса —
   на русском, отступ 4, строки ≤ 80.
9. Совместимость: на время миграции допускаются тонкие фасады старых
   методов (`pa.albums.actualize()`, `pa.albums.blobs...`) для тестов и
   внешних скриптов; после завершения — либо оставить публичные
   делегаты, либо явно обновить тесты и документацию.
10. Поведение ошибок сохраняется: исключения `Exceptions.py` и коды
    `errCode` не меняются.

## 7. Этапы редизайна и критерии готовности

1. **Value-объекты и парсеры.** `Blobs.BlobHash`, `BlobName`, `Tags`,
   `PrivacyLevel`, `GpsPoint`, `ExifInfo`, `VideoInfo`, `Blobs.Meta`;
   `ExifParser`, `VideoParser` с ридерами. Обновить `reliability_test.py`
   и `storage_test.py` под value-объекты (при необходимости оставить
   временные фасады `fromBody`).
2. **Блобы.** `Blobs`, `Blobs.Blob`, `Blobs.Photo`, `Blobs.Video`,
   `BlobImporter`, `MediaInspector`, `IntegrityChecker`; `AlbumsBlobs`
   сокращается до фасада или удаляется. Тесты `storage_test.py`,
   `http_test.py`, `it_test.py` зелёные.
3. **Альбомы и ссылки.** `Albums.Album`, `Albums.Link`,
   `Albums.LinkCollection`, `Albums.TreeCache`, `Albums.Access`;
   `AlbumsFolder` ↔ `Albums.Album`; `folder.links` → коллекция ссылок.
4. **Сервисы из `Albums`.** `Actualizer`, `UploadService`, `Presenter`,
   `ShareService`, `SearchService`, `SummaryService`; `Albums.py`
   сокращается до коллекции/иерархии. `features_test.py` и `it_test.py`
   зелёные.
5. **Пользователи и HTTP-контроллеры.** `Users.User` + `Session` +
   `Options`; разбиение `UiHttpHandlers`; `users.json` без изменений.
6. **Документация и чистка.** Обновить `technical_specifications.txt`
   (24.5, 25, 27), `README.md`; удалить мёртвый код и временные
   monkey-patch; финальный прогон всех тестов.

**Критерий готовности:** `python3 tests/run_all.py` — 0 failed; ручная
проверка основных сценариев (вход, папки, загрузка фото/видео, EXIF/видео
в «Сведениях», поиск, шаринг, архивы, статус, синхронизация) без
регрессий; формат хранилища и API идентичны; в коде нет god-объектов с
сотнями методов, сырых `dict`/`list` вместо объектов в доменном слое и
циклических monkey-patch.

## 8. Автотесты как страховка редизайна

На момент написания ТЗ работают 6 наборов (запуск `python3 tests/run_all.py`):

| Набор | Проверок | Что покрывает |
|---|---|---|
| `tests/http_test.py` | 49 | сам `HttpServer`: JSON/CSRF, Range/ETag/304/416, потоковая загрузка, keep-alive, gzip, лимиты, утечка соединений |
| `tests/client_test.py` | 19 | шаблоны (парность блоков, ссылки), JS-граф импортов/экспортов, статика `index.html`/`share.html` |
| `tests/storage_test.py` | 104 | актуализация/импорт/восстановление ссылок, блобы/сироты, копирование/перенос/удаление, миграции, сводка/топы, EXIF/AVI/MKV/MP4-парсеры, имена/пути |
| `tests/features_test.py` | 219 | API сверх `it_test.py`: пользователи/роли/приватность, папки, лимиты загрузки, поиск, публичные ссылки, аудит, статус/restore, архивы |
| `tests/it_test.py` | 124 | интеграционные сценарии API, видео, квоты, архивы, шаринг, обслуживание, сессии |
| `tests/reliability_test.py` | 63 | надёжность: обрыв загрузки, место, битые метаданные, целостность, миграции, синхронизация, EXIF/видео |

Правила тестирования при редизайне:

- контрактные тесты (HTTP API, файлы хранилища, `tree.json`, `linkmap`,
  `users.json`, `audit.log`) менять нельзя без крайней необходимости;
- белые тесты (`storage_test.py`, парсеры) переносятся на новые объекты
  вместе с кодом, но проверяют те же значения и инварианты;
- новый объект/класс получает юнит-тесты на свои методы и value-объекты;
- после каждого этапа — полный прогон `tests/run_all.py`, ноль failed;
- запрещено «подгонять» тесты под сломанное поведение: при расхождении
  сначала выясняется, ошибка кода или ожидания.

## 9. Открытые решения (зафиксировать перед стартом)

1. Имя коллекции: `Albums` (сохраняем) или `AlbumLibrary`? В ТЗ
   принято `Albums` как коллекция, `Albums.Album` — экземпляр.
2. Классы-части: прикреплять после определения (`Albums.Album = ...`,
   как сейчас) или импортировать как полноценные отдельные классы?
   Рекомендация: объявлять в отдельных модулях, а вложенные имена
   (`Albums.Album`, `Blobs.Photo`) — тонкие псевдонимы/подклассы для
   сохранения стиля; циклические импорты не допускаются.
3. Парсеры: объекты-стратегии с состоянием (`AviReader`) или модульные
   функции? Рекомендация: `VideoParser` + ридеры-объекты (у них есть
   буфер/файл/смещения), `ExifParser` — объект или модуль; результат
   всегда `ExifInfo`/`VideoInfo`.
4. Где хранить блокировки: в коллекциях (`Albums`, `Blobs`) или в
   отдельном `StorageLock`? Рекомендация: `RLock` внутри коллекций,
   сервисы получают коллекции и используют их lock; порядок захвата
   фиксирован.
5. Пакеты или плоские файлы: оставить `src/*.py` с префиксами
   (`Blobs_Blob.py`, `Albums_Album.py`) или ввести каталоги
   `src/model/`, `src/services/`? Рекомендация: плоские модули с
   понятными именами на первом этапе, каталоги — только если файлов
   станет больше 30.

## 10. Предложение: панель «Где ещё лежит это фото» в просмотрщике (27.12.2026)

Запрос владельца: в просмотрщике фотографий — круглый кружок рядом с HD
(как кнопка HD), по нажатию справа открывается окошко вроде «Сведения
(EXIF)» со списком ВСЕХ папок, где эта же фотография упоминается: каждая
папка — кликабельные крошки (как адресные строки везде), клик открывает
соответствующую папку в НОВОЙ вкладке. Пока только предложение.

10.1. Что уже есть и чего не хватает.
- Данные «где лежит блоб» уже есть: `Albums.photoFolders(hash, access)`
  (`GET /api/photo/{hash}/folders`) обходит все альбомы и их ссылки, уважает
  права (`access.visible`, `access.photoVisible`) и отдаёт `path`, `name`,
  `displayPath`, `linkName`. Этим уже пользуется карточка фото («папки с
  файлом», `PhotoCard.loadInfo`) и проверка прав при удалении.
- Крошек (`breadcrumbs`) в ответе нет: `Album.breadcrumbs()` по пути даёт их
  за O(глубины) — добавить в `photoFolders` (или в отдельный презентер
  `Album.Presenter`) одну строку на папку.
- Кэш есть только производный: `.cache/linkmap.json` (blob hash -> папки),
  замер прода 27.12.2026: 3243 блоба, файл 1,4 МБ, чтение 0,062 с,
  записей «папок на блоб»: 1 — 2937, 2 — 305, 3 — 1 (то есть у 306 фото
  больше одной папки — панель реально полезна).
- Стоимость `photoFolders`: полный обход `3 243 ссылки` под `Albums.lock`
  — единицы миллисекунд (обход словарей в памяти), без чтения диска. Это
  дешевле, чем читать linkmap.json с диска (0,062 с). Значит отдельный
  кэш НЕ нужен, пока ссылок десятки тысяч.

10.2. Решение (моё предложение):
- Сервер: `GET /api/photo/{hash}/folders` уже есть — добавить каждой папке
  `breadcrumbs` (и `photoLink` — имя ссылки, если пригодится подсветить),
  ограничить ответ (например, 50 папок + `more`), ничего в хранилище не
  менять и новых кэшей не заводить. Если когда-нибудь ссылок станет
  >100 тыс. — завести в `Albums` обратный индекс `hash -> set(path)` в
  памяти (≈0,2 МБ на 3 000 ссылок), который поддерживается при добавлении/
  удалении ссылок и пересобирается при актуализации (тот же приём, что
  `Albums._briefCache`/`_snapshots`), а пока он не нужен.
- Клиент: в панель просмотрщика (`PhotoViewer`) — второй круглый кружок
  рядом с HD (иконка «стопка папок»), по нажатию — правая панель (та же
  механика, что `InfoPanel` / «Сведения»), запрос
  `GET /api/photo/{hash}/folders` один раз на фото (результат кэшируется в
  объекте просмотрщика по hash: при листании «‹/›» вперёд-назад сервер
  второй раз не дёргается; панель закрыта — запросов нет вовсе).
  В панели: «Эта фотография есть в папках: N», затем строки — кликабельные
  крошки (переиспользовать `w_breadcrumbs.html`, каждая часть пути —
  ссылка), клик — `target="_blank" rel="noopener"` на
  `#folder?path=<путь>` (страница папки с превью — то, что владелец
  назвал «папка»); для 0 папок — «нигде не упоминается (сирота)».
- Права: список уже фильтруется `access` — приватные и чужие папки не
  показываются; ссылка ведёт в папку, которую пользователь и так видит.
- Безопасность: отдаются только `path`/`name`/`breadcrumbs` — ничего
  секретного; запрос идёт под сессией, как весь `/api/*`.
- Нагрузка на телефон: один запрос ~1–3 КБ на открытие панели, только по
  нажатию (никаких таймеров и предзагрузки); никаких изменений в списке
  папок и плитках.

10.3. Что нужно тронуть (когда будем делать): `Albums.photoFolders`
(+`breadcrumbs`, лимит), `Ui_HttpHandlers.photoFolders` (без изменений, если
поля добавляются в `Albums`), `www/js/PhotoViewer.js` (кружок и панель),
`www/tpl/photo_viewer.html` (блок кнопки/панели), `www/tpl/w_photo_folders.
html` (строки с крошками, если решим показывать и в карточке фото),
`technical_specifications.txt` (11.x просмотрщик, 23.x API),
`project_architecture.txt`, тесты `storage_test` (breadcrumbs в
photoFolders), `features_test` (API + права), `client_test` (кнопка и
панель).

10.4. Вопросы владельцу (когда дойдём до дела):
- показывать все папки или первые 20 с «и ещё N»?
- открывать в новой вкладке всегда или по Ctrl/средней кнопке (сейчас
  предложено всегда `target="_blank"`, как просил владелец)?
- нужна ли такая же панель в карточке фото (там уже простой список путей
  без крошек)?

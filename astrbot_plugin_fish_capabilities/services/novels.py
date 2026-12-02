"""Private, on-demand novel reading with progress independent of chat memory."""
import asyncio
import hashlib
import json
import posixpath
import re
import sqlite3
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import unquote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from .policy import CapabilityError
from .local_time import local_zone

PART_SIZE = 12000
MAX_BOOK_BYTES = 64 * 1024 * 1024


class ChapterText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('head', 'script', 'style'):
            self.hidden += 1
        if tag in ('p', 'br', 'div', 'section', 'h1', 'h2', 'h3', 'li'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('head', 'script', 'style'):
            self.hidden = max(0, self.hidden - 1)
        if tag in ('p', 'div', 'section', 'li'):
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def chapter_text(source):
    parser = ChapterText()
    parser.feed(source)
    parser.close()
    return '\n'.join(line.strip() for line in ''.join(parser.parts).splitlines() if line.strip())


def zip_text(archive, member):
    if archive.getinfo(member).file_size > 2_000_000:
        raise CapabilityError('电子书单个资源太大。')
    return archive.read(member).decode('utf-8-sig')


def relative_member(document, href):
    return posixpath.normpath(posixpath.join(posixpath.dirname(document), unquote(href.split('#', 1)[0])))


def epub_index(path):
    with ZipFile(path) as archive:
        container = ElementTree.fromstring(zip_text(archive, 'META-INF/container.xml'))
        opf = next(container.iterfind('.//{*}rootfile')).attrib['full-path']
        package = ElementTree.fromstring(zip_text(archive, opf))
        title = package.findtext('.//{*}title') or path.stem
        manifest = {item.attrib['id']: item.attrib for item in package.findall('.//{*}manifest/{*}item')}
        spine = package.find('{*}spine')
        labels = {}
        toc = manifest.get(spine.get('toc'), {}).get('href')
        if toc:
            toc_path = relative_member(opf, toc)
            nav = ElementTree.fromstring(zip_text(archive, toc_path))
            labels = {relative_member(toc_path, point.find('{*}content').get('src')): point.findtext('{*}navLabel/{*}text')
                      for point in nav.findall('.//{*}navPoint') if point.find('{*}content') is not None}
        chapters = []
        for ref in spine.findall('{*}itemref'):
            item = manifest[ref.get('idref')]
            href = item['href']
            if (ref.get('linear') == 'no' or 'nav' in item.get('properties', '').split()
                    or re.search(r'(?:^|/)(?:cover|toc|co[n]?tent|titlepage)\.[^.]+$', href, re.I)):
                continue
            member = relative_member(opf, href)
            chapters.append((labels.get(member) or f'第 {len(chapters)+1} 节', member))
    return title, chapters


def txt_index(path):
    chapters = []
    with path.open('rb') as file:
        first = True
        while line := file.readline():
            title = line.decode('utf-8-sig' if first else 'utf-8').strip()
            first = False
            if re.match(r'^第[一二三四五六七八九十百千万零〇两\d]+[章节回卷]', title):
                chapters.append((title[:120], (file.tell() - len(line), file.tell())))
    return path.stem, chapters or [(path.stem, (0, 0))]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fanqie_request(action, **params):
    url = 'https://biek.top/api/fq.php?' + urlencode(dict(params, action=action))
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'AstrBot-Xiaojing-NovelShelf/1.0'})
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            data = json.loads(response.read(4_000_001))
        if not isinstance(data, dict) or data.get('code') != 0:
            raise ValueError('provider result')
    except (OSError, ValueError):
        raise CapabilityError('番茄书源没有返回可用数据。') from None
    return data


def has_private_glyphs(text):
    return any(unicodedata.category(char) == 'Co' for char in text)


def readable_metadata(text, limit):
    return ''.join('□' if unicodedata.category(char) == 'Co' else char for char in str(text or ''))[:limit]


def comparable(text):
    return ''.join(char for char in unicodedata.normalize('NFKC', str(text or '')).casefold()
                   if char.isalnum())


def official_page(path):
    req = Request('https://fanqienovel.com' + path,
                  headers={'User-Agent': 'AstrBot-Xiaojing-NovelShelf/1.0', 'Accept': 'text/html'})
    try:
        with build_opener(NoRedirect()).open(req, timeout=12) as response:
            html = response.read(2_000_001).decode('utf-8')
        marker = 'window.__INITIAL_STATE__='
        payload = html.split(marker, 1)[1].lstrip()
        data, _ = json.JSONDecoder().raw_decode(payload)
        if not isinstance(data, dict):
            raise ValueError('Unexpected page state')
    except (OSError, AttributeError, TypeError, ValueError, IndexError, KeyError):
        raise CapabilityError('番茄官网书目信息暂不可读。') from None
    return data


def official_rank(page):
    if page not in ('0_1', '1_1', '0_2', '1_2'):
        raise ValueError('Unknown official rank')
    rows = official_page('/rank/' + page).get('rank', {}).get('book_list', [])
    books = []
    for row in rows[:30]:
        if not isinstance(row, dict) or not str(row.get('bookId', '')).isdigit():
            continue
        books.append({'id': str(row['bookId']), 'title': str(row.get('bookName') or '')[:150],
                      'author': str(row.get('author') or '')[:80], 'intro': str(row.get('abstract') or '')[:500],
                      'latest': str(row.get('lastChapterTitle') or '')[:100],
                      'first_id': str(row.get('firstChapterItemId') or '')})
    return books


def official_book(book):
    ident = book['id']
    if not re.fullmatch(r'\d{1,25}', ident):
        return book
    try:
        page = official_page('/page/' + ident).get('page', {})
    except CapabilityError:
        return book
    if str(page.get('bookId', '')) != ident:
        return book
    return dict(book, title=str(page.get('bookName') or book['title'])[:150],
                author=str(page.get('author') or book['author'])[:80],
                intro=str(page.get('abstract') or book['intro'])[:500],
                latest=str(page.get('lastChapterTitle') or book['latest'])[:100],
                chapters_count=page.get('chapterTotal'))


class NovelShelf:
    def __init__(self, root, config, generate, request=fanqie_request, clock=time.time,
                 rank=official_rank, detail_page=official_book):
        self.root = root
        self.books = root / 'books'
        self.books.mkdir(parents=True, exist_ok=True, mode=0o700)
        root.chmod(0o700)
        self.config, self.generate, self.request, self.clock = config, generate, request, clock
        self.rank, self.detail_page = rank, detail_page
        self.last_discovery = None
        self.lock = asyncio.Lock()
        self.index_cache = {}
        self.database = root / 'reading.sqlite3'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS remote(id TEXT PRIMARY KEY,title TEXT,chapters TEXT);
                CREATE TABLE IF NOT EXISTS progress(
                    id TEXT PRIMARY KEY, chapter INTEGER, offset INTEGER, at REAL,
                    state TEXT, plot TEXT, interest TEXT);
                CREATE TABLE IF NOT EXISTS chapter_notes(
                    id TEXT NOT NULL, chapter INTEGER NOT NULL, title TEXT NOT NULL, at REAL NOT NULL,
                    plot TEXT NOT NULL, interest TEXT NOT NULL, PRIMARY KEY(id,chapter));
                CREATE TABLE IF NOT EXISTS shelf_labels(
                    id TEXT PRIMARY KEY,label TEXT NOT NULL,source_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS full_books(
                    id TEXT PRIMARY KEY,title TEXT NOT NULL,chapters TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS full_text(
                    id TEXT NOT NULL, item TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(id,item));
                CREATE TABLE IF NOT EXISTS full_jobs(
                    id TEXT PRIMARY KEY,week TEXT NOT NULL,source_id TEXT NOT NULL,chapters TEXT NOT NULL,
                    state TEXT NOT NULL,retry_at REAL NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS full_week ON full_jobs(week) WHERE week<>'';
                UPDATE progress SET state='preview_complete' WHERE state='finished'
                    AND id IN (SELECT id FROM remote);
            """)
        self.database.chmod(0o600)

    def catalog(self):
        books = {}
        for path in sorted(self.books.iterdir()):
            suffix = path.suffix.lower()
            if suffix not in ('.epub', '.txt') or not path.is_file() or path.is_symlink():
                continue
            stat = path.stat()
            if stat.st_size > MAX_BOOK_BYTES:
                continue
            signature = (stat.st_size, stat.st_mtime_ns)
            cached = self.index_cache.get(path)
            try:
                if not cached or cached[0] != signature:
                    title, chapters = (epub_index if suffix == '.epub' else txt_index)(path)
                    cached = (signature, title, chapters)
                    self.index_cache[path] = cached
            except (OSError, ValueError, KeyError, AttributeError, StopIteration,
                    ElementTree.ParseError, BadZipFile, CapabilityError):
                continue
            if cached[2]:
                key = 'local-' + hashlib.sha256(path.name.encode()).hexdigest()[:16]
                books[key] = (cached[1], cached[2], path)
        with closing(sqlite3.connect(self.database)) as db:
            if self.config.get('novel_fanqie_enabled', False):
                for key, title, chapters in db.execute("""
                    SELECT remote.id,title,chapters FROM remote
                    LEFT JOIN shelf_labels ON shelf_labels.id=remote.id
                    WHERE COALESCE(label,'')<>'trash'"""):
                    books[key] = (title, json.loads(chapters)[:10], None)
            for key, title, chapters in db.execute('SELECT id,title,chapters FROM full_books'):
                books[key] = (title, json.loads(chapters), None)
            progress = {row[0]: row[1:] for row in db.execute('SELECT * FROM progress')}
        return books, progress

    def status(self, *, include_notes=False):
        books, progress = self.catalog()
        with closing(sqlite3.connect(self.database)) as db:
            labels = dict(db.execute('SELECT id,label FROM shelf_labels'))
        rows = []
        for key, (title, chapters, _) in books.items():
            chapter, offset, at, state, plot, interest = progress.get(key, (0, 0, 0, 'available', '', ''))
            rows.append({'id': key, 'title': title, 'chapters': len(chapters), 'finished_chapters': chapter,
                         'shelf': 'preview' if key.startswith('fanqie-') else 'formal',
                         'label': labels.get(key,''),
                         'chapter_part_saved': bool(offset), 'last_read_at': at or None, 'state': state,
                         'last_completed_chapter': chapters[chapter-1][0] if 0 < chapter <= len(chapters) else None,
                         'next_chapter': chapters[chapter][0] if chapter < len(chapters) else None})
            if include_notes and at:
                rows[-1]['reading_note'] = {'plot': plot, 'interest': interest}
        return rows

    def chapter_notes(self, key, query=''):
        query = query.strip()[:120]
        with closing(sqlite3.connect(self.database)) as db:
            rows = db.execute("""
                SELECT title,at,plot,interest FROM chapter_notes WHERE id=?
                ORDER BY chapter DESC
            """, (key,))
            notes = []
            number = re.fullmatch(r'(?:第\s*)?(\d+(?:\.\d+)?)\s*(?:章|话|节|回)?', query)
            for title, at, plot, interest in rows:
                if number:
                    chapter_number = re.match(r'(?:第\s*)?(\d+(?:\.\d+)?)\s*(?:章|话|节|回)', title)
                    if not chapter_number or chapter_number[1] != number[1]:
                        continue
                elif query and query not in title:
                    continue
                notes.append({'chapter': title, 'at': at, 'plot': plot, 'interest': interest})
                if len(notes) == 3:
                    break
            return notes

    def search(self, query):
        self._fanqie_enabled()
        data = self.request('search', q=query.strip()[:100]).get('data')
        rows = data.get('ret_data', []) if isinstance(data, dict) else []
        return [{'id': str(row['book_id']), 'title': str(row.get('title', ''))[:120],
                 'author': str(row.get('author', ''))[:60]} for row in rows[:8]
                if isinstance(row, dict) and str(row.get('book_id', '')).isdigit()]

    def _fanqie_enabled(self):
        if not self.config.get('novel_fanqie_enabled', False):
            raise CapabilityError('番茄书源尚未启用。')

    def _detail(self, book_id):
        try:
            data = self.request('detail', book_id=book_id).get('data')
        except CapabilityError:
            return None
        rows = data.get('book_infos', []) if isinstance(data, dict) else []
        return next((row for row in rows if isinstance(row, dict)
                     and str(row.get('book_id', '')) == book_id), None)

    def _match(self, book):
        author = comparable(book['author'])

        def confirmed(detail):
            return bool(author and author == comparable(detail.get('author')))

        def same_first(detail):
            return bool(book['first_id'] and book['first_id'] == str(detail.get('first_chapter_item_id', '')))

        direct = self._detail(book['id'])
        if direct and (confirmed(direct) or (has_private_glyphs(book['author']) and same_first(direct))):
            return direct
        if not author or has_private_glyphs(book['author']):
            return None
        candidates = self.search(book['author'])
        matches = []
        for row in candidates:
            if row['id'] == book['id'] or comparable(row['author']) != author:
                continue
            detail = self._detail(row['id'])
            if not detail or not confirmed(detail):
                continue
            same_title = (not has_private_glyphs(book['title']) and comparable(book['title'])
                          and comparable(book['title']) == comparable(detail.get('book_name')))
            intro = comparable(book['intro'])
            provider_intro = comparable(detail.get('abstract'))
            same_intro = len(intro) >= 28 and len(provider_intro) >= 28 and intro[:28] == provider_intro[:28]
            if same_first(detail) or same_title or same_intro:
                matches.append(detail)
        return matches[0] if len(matches) == 1 else None

    def can_discover(self):
        return self.config.get('novel_fanqie_enabled', False) and (
            self.last_discovery is None or self.clock()-self.last_discovery >= 1800)

    def eligible_previews(self, items):
        return [item for item in items if item['shelf']=='preview' and item['state'] in ('reading','available','paused')
                and item['next_chapter']]

    def _set_label(self, db, key, label):
        db.execute("""INSERT INTO shelf_labels VALUES(?,?,?) ON CONFLICT(id)
                      DO UPDATE SET label=excluded.label""", (key,label,key.removeprefix('fanqie-')))

    def label(self, key, label):
        if label not in ('want','trash',''):
            raise CapabilityError('书架标签无效。')
        with closing(sqlite3.connect(self.database)) as db, db:
            if not db.execute('SELECT 1 FROM remote WHERE id=?',(key,)).fetchone():
                raise CapabilityError('请先选定预读书架上的书。')
            self._set_label(db,key,label)
        return {'state':label or 'unlabelled'}

    def wants(self):
        with closing(sqlite3.connect(self.database)) as db:
            rows=db.execute("""SELECT remote.id,title FROM remote JOIN shelf_labels USING(id)
                               WHERE label='want' ORDER BY remote.rowid LIMIT 20""").fetchall()
        return [{'id':key,'title':title} for key,title in rows]

    def downloads(self):
        with closing(sqlite3.connect(self.database)) as db:
            rows=db.execute("""SELECT j.id,r.title,j.state,j.chapters,
                               (SELECT COUNT(*) FROM full_text WHERE full_text.id='full-'||substr(j.id,8))
                               FROM full_jobs j JOIN remote r ON r.id=j.id ORDER BY j.rowid DESC LIMIT 10""").fetchall()
        return [{'id':key,'title':title,'state':state,'total':len(json.loads(chapters)),
                 'downloaded':count} for key,title,state,chapters,count in rows]

    def discarded(self):
        with closing(sqlite3.connect(self.database)) as db:
            rows=db.execute("""SELECT remote.id,title FROM remote JOIN shelf_labels USING(id)
                               WHERE label='trash' ORDER BY remote.rowid DESC LIMIT 30""").fetchall()
        return [{'id':key,'title':title} for key,title in rows]

    def schedule_full(self,key,week=''):
        self._fanqie_enabled()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM remote WHERE id=?',(key,)).fetchone():
                raise CapabilityError('预读书架上找不到这本书。')
            label,source=(db.execute('SELECT label,source_id FROM shelf_labels WHERE id=?',(key,)).fetchone()
                          or ('',key.removeprefix('fanqie-')))
            if label in ('trash','downloaded') or (week and label!='want'):
                return {'state':'not_eligible'}
            if week and db.execute('SELECT 1 FROM full_jobs WHERE week=?',(week,)).fetchone():
                return {'state':'already_selected'}
            db.execute("""INSERT INTO full_jobs VALUES(?,?,?,'[]','pending',0)
                          ON CONFLICT(id) DO UPDATE SET week=excluded.week,state='pending',retry_at=0
                          WHERE full_jobs.state='unavailable'""",(key,week,source))
            self._set_label(db,key,'want')
        return {'state':'queued'}

    async def full_tick(self,choose):
        if not self.config.get('novel_fanqie_enabled',False):
            return {'state':'disabled'}
        now=datetime.fromtimestamp(self.clock(),local_zone(self.config))
        date=now.isocalendar()
        week=f'{date.year}-{date.week:02d}'
        with closing(sqlite3.connect(self.database)) as db:
            pending=db.execute("SELECT id FROM full_jobs WHERE state='pending' AND retry_at<=? ORDER BY rowid LIMIT 1",(self.clock(),)).fetchone()
            selected=db.execute('SELECT 1 FROM full_jobs WHERE week=?',(week,)).fetchone()
        if pending:
            return await asyncio.to_thread(self.download_full_batch,pending[0])
        if now.weekday()!=0 or selected:
            return {'state':'no_weekly_selection_due'}
        books=self.wants()
        if not books:
            return {'state':'no_wanted_books'}
        choice=await choose(books)
        key=choice.get('id') if isinstance(choice,dict) else None
        if key not in {book['id'] for book in books}:
            return {'state':'chose_no_book'}
        return self.schedule_full(key,week)

    def _full_manifest(self,key,source):
        self._fanqie_enabled()
        official_id=key.removeprefix('fanqie-')
        if not official_id.isdigit():
            return None
        official=official_page('/page/'+official_id).get('page',{})
        data=self.request('catalog',book_id=source).get('data') or {}
        chapters=[]
        for volume in data.get('chapterListWithVolume',[]):
            for row in volume:
                if row.get('needPay')!=0 or row.get('isPaidPublication') or row.get('isPaidStory'):
                    return None
                item=str(row.get('itemId',''))
                if not item.isdigit():
                    return None
                chapters.append((str(row.get('title') or '章节')[:120],item))
        ids=[item for _,item in chapters]
        official_ids={str(item) for item in (official.get('itemIds') or [])}
        ordered=[str(item) for item in data.get('allItemIds',[])]
        if (not ids or len(ids)!=len(set(ids)) or (ordered and ids!=ordered)
                or str(len(ids))!=str(official.get('chapterTotal'))
                or (official_ids and set(ids)!=official_ids)):
            raise CapabilityError('目录尚未与官网核齐。')
        return chapters

    def _download_chapter(self,item):
        try:
            raw=self.request('content',item_id=item).get('content')
            body=chapter_text(raw) if isinstance(raw,str) else ''
            # Reject generic responses in place of prose. Short genuine titles are allowed.
            if not body or re.fullmatch(r'(?:章节)?(?:内容)?(?:暂[无未]|获取失败|请稍后重试|需要登录|需付费).*',body):
                return None
            return item,body
        except CapabilityError:
            return None

    def download_full_batch(self,key,limit=24):
        now=self.clock()
        full_key='full-'+key.removeprefix('fanqie-')
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            job=db.execute("""SELECT j.source_id,j.chapters,r.title FROM full_jobs j JOIN remote r ON r.id=j.id
                              WHERE j.id=? AND j.state='pending' AND j.retry_at<=?""",(key,now)).fetchone()
            if not job:
                return {'state':'waiting_or_done'}
            db.execute('UPDATE full_jobs SET retry_at=? WHERE id=?',(now+240,key))
        source,manifest,title=job
        chapters=json.loads(manifest)
        try:
            if not chapters:
                chapters=self._full_manifest(key,source)
                if chapters is None:
                    with closing(sqlite3.connect(self.database)) as db, db:
                        db.execute("UPDATE full_jobs SET state='unavailable' WHERE id=?",(key,))
                    return {'state':'unavailable'}
                with closing(sqlite3.connect(self.database)) as db, db:
                    db.execute('UPDATE full_jobs SET chapters=? WHERE id=?',(json.dumps(chapters),key))
            with closing(sqlite3.connect(self.database)) as db:
                got={row[0] for row in db.execute('SELECT item FROM full_text WHERE id=?',(full_key,))}
            pending=[item for _,item in chapters if item not in got][:min(32,max(1,limit))]
            count=len(got)
            with ThreadPoolExecutor(max_workers=3) as pool, closing(sqlite3.connect(self.database)) as db:
                for row in pool.map(self._download_chapter,pending):
                    if row:
                        with db:
                            db.execute('INSERT OR IGNORE INTO full_text VALUES(?,?,?)',(full_key,*row))
                        count+=1
            if count==len(chapters):
                with closing(sqlite3.connect(self.database)) as db, db:
                    label=db.execute('SELECT label FROM shelf_labels WHERE id=?',(key,)).fetchone()
                    if label==('trash',):
                        db.execute("UPDATE full_jobs SET state='unavailable' WHERE id=?",(key,))
                        return {'state':'discarded','downloaded':count,'total':len(chapters)}
                    db.execute('INSERT OR IGNORE INTO full_books VALUES(?,?,?)',(full_key,title,json.dumps(chapters)))
                    self._set_label(db,key,'downloaded')
                    db.execute("UPDATE full_jobs SET state='completed' WHERE id=?",(key,))
                return {'state':'completed','downloaded':count,'total':len(chapters)}
            with closing(sqlite3.connect(self.database)) as db, db:
                db.execute('UPDATE full_jobs SET retry_at=? WHERE id=?',
                           (self.clock()+(60 if count-len(got)<len(pending) else 3),key))
            return {'state':'partial','downloaded':count,'total':len(chapters)}
        except CapabilityError:
            return {'state':'retry_scheduled'}

    async def discover(self, choose):
        self._fanqie_enabled()
        async with self.lock:
            now = self.clock()
            if self.eligible_previews(await asyncio.to_thread(self.status)):
                return {'state': 'preview_in_progress'}
            if self.last_discovery is not None and now - self.last_discovery < 1800:
                return {'state': 'discovery_recent'}
            self.last_discovery = now
            page = ('0_1', '1_1', '0_2', '1_2')[int(now // 1800) % 4]
            books = await asyncio.to_thread(self.rank, page)
            with closing(sqlite3.connect(self.database)) as db:
                known = {row[0] for row in db.execute('SELECT id FROM remote UNION SELECT id FROM shelf_labels')}
            candidates = {book['id']: book for book in books if 'fanqie-' + book['id'] not in known}
            if not candidates:
                return {'state': 'no_new_books'}
            details = await asyncio.gather(*(asyncio.to_thread(self.detail_page, book)
                                             for book in list(candidates.values())[:5]))
            candidates = {book['id']: book for book in details}
            visible = [dict({key: readable_metadata(book[key], length) for key, length in
                             [('id', 25), ('title', 120), ('author', 60), ('intro', 280), ('latest', 80)]},
                            chapters_count=book.get('chapters_count')) for book in details]
            decision = await choose(visible)
            selected = decision.get('id') if isinstance(decision, dict) else None
            if not isinstance(selected, str) or selected not in candidates:
                return {'state': 'chose_no_book'}
            official = candidates[selected]
            match = await asyncio.to_thread(self._match, official)
            if not match:
                return {'state': 'source_match_unconfirmed'}
            title = official['title']
            if has_private_glyphs(title) or not title:
                title = str(match.get('book_name') or '')
            result = await asyncio.to_thread(self.add, str(match['book_id']), title, official_id=selected)
            return dict(result, title=title[:120], author=str(match.get('author') or '')[:60])

    def add(self, book_id, title, *, official_id=None):
        self._fanqie_enabled()
        if not re.fullmatch(r'\d{1,25}', book_id) or not title.strip():
            raise CapabilityError('请先确认番茄书名与书籍 ID。')
        key = 'fanqie-' + (official_id or book_id)
        if any(item['id']!=key for item in self.eligible_previews(self.status())):
            raise CapabilityError('还有一本在试读，读完或放进垃圾桶后再开下一本。')
        data = self.request('catalog', book_id=book_id).get('data')
        chapters = []
        if not isinstance(data, dict):
            raise CapabilityError('番茄书源没有返回目录。')
        for volume in data.get('chapterListWithVolume', []):
            for row in volume:
                if any(row.get(flag) for flag in ('needPay', 'isChapterLock', 'isPaidPublication', 'isPaidStory')):
                    break
                if str(row.get('itemId', '')).isdigit() and row.get('needPay') == 0:
                    chapters.append((str(row.get('title') or '章节')[:120], str(row['itemId'])))
                if len(chapters) == 10:
                    break
            else:
                continue
            break
        if not chapters:
            raise CapabilityError('没有找到明确标记为可阅读的章节。')
        with closing(sqlite3.connect(self.database)) as db, db:
            saved = db.execute('SELECT label FROM shelf_labels WHERE id=? OR source_id=?', (key,book_id)).fetchall()
            if any(label=='trash' for label, in saved):
                raise CapabilityError('这本书已经放进垃圾桶。')
            db.execute('INSERT OR IGNORE INTO remote VALUES (?,?,?)', (key, title.strip()[:120], json.dumps(chapters)))
            db.execute("INSERT OR IGNORE INTO shelf_labels VALUES(?,'',?)", (key,book_id))
        return {'id': key, 'chapters': len(chapters), 'state': 'added'}

    def read_text(self, chapters, number, path, *, key=''):
        resource = chapters[number][1]
        if key.startswith('full-'):
            with closing(sqlite3.connect(self.database)) as db:
                row = db.execute('SELECT body FROM full_text WHERE id=? AND item=?', (key,resource)).fetchone()
            if not row:
                raise CapabilityError('本地完整书架缺少这一章。')
            return row[0]
        if path is None:
            self._fanqie_enabled()
            source = self.request('content', item_id=resource).get('content')
            if not isinstance(source, str):
                raise CapabilityError('书源没有返回正文。')
            return chapter_text(source)
        if path.suffix.lower() == '.epub':
            with ZipFile(path) as archive:
                return chapter_text(zip_text(archive, resource))
        with path.open('rb') as file:
            _, body_start = resource
            file.seek(body_start)
            size = (chapters[number+1][1][0] - body_start) if number+1 < len(chapters) else -1
            return file.read(size).decode('utf-8-sig').strip()

    def set_state(self, key, state):
        books, _ = self.catalog()
        if key not in books:
            raise CapabilityError('书架上找不到这本书。')
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("""INSERT INTO progress VALUES(?,0,0,0,?,'','')
                          ON CONFLICT(id) DO UPDATE SET state=excluded.state""", (key, state))
        return {'state': state}

    async def read(self, key, *, generate=None):
        async with self.lock:
            books, progress = await asyncio.to_thread(self.catalog)
            if key not in books:
                raise CapabilityError('书架上找不到这本书。')
            title, chapters, path = books[key]
            preview = key.startswith('fanqie-')
            number, offset, _, state, plot, interest = progress.get(key, (0, 0, 0, 'available', '', ''))
            if state == 'paused' or number >= len(chapters):
                return {'state': 'paused' if state == 'paused' else 'preview_complete' if preview else 'finished'}
            text = await asyncio.to_thread(self.read_text, chapters, number, path,key=key)
            part = text[offset:offset + PART_SIZE]
            if not part.strip():
                raise CapabilityError('本节正文没有可读内容。')
            last = offset + len(part) >= len(text)
            recent = await asyncio.to_thread(self.chapter_notes, key)
            result = await (generate or self.generate)(dict(title=title, chapter=chapters[number][0],
                                              recent_chapters=list(reversed(recent)),
                                              current_chapter_so_far=plot if offset else '',
                                              current_chapter_interest=interest if offset else '',
                                              previous_plot=plot if not offset and not recent else '',
                                              preview=preview, preview_end=preview and number+1==len(chapters) and last,
                                              fragment=part, chapter_end=last))
            if not isinstance(result, dict) or not isinstance(result.get('plot'), str) or not result['plot'].strip() or type(result.get('keep_reading')) is not bool:
                return {'state': 'reading_unconfirmed'}
            next_chapter, next_offset = (number + 1, 0) if last else (number, offset + len(part))
            with closing(sqlite3.connect(self.database)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                saved = db.execute('SELECT state FROM progress WHERE id=?', (key,)).fetchone()
                if saved and saved[0] == 'paused':
                    return {'state': 'paused'}
                state = 'finished' if next_chapter >= len(chapters) else 'reading' if result['keep_reading'] else 'paused'
                if preview:
                    want = result.get('want_full')
                    if state == 'finished':
                        state = 'preview_complete'
                    if want is True:
                        self._set_label(db,key,'want')
                        if state=='paused':
                            state='reading'
                    elif state=='paused' or (state=='preview_complete' and want is False):
                        self._set_label(db,key,'trash')
                stamp = self.clock()
                plot = result['plot'].strip()[:360]
                interest = str(result.get('interest') or '').strip()[:180]
                if last:
                    db.execute('INSERT OR REPLACE INTO chapter_notes VALUES(?,?,?,?,?,?)',
                               (key, number, chapters[number][0], stamp, plot, interest))
                db.execute('INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?,?)',
                           (key, next_chapter, next_offset, stamp, state, plot, interest))
            reason = result.get('share_reason')
            if reason == 'both' and not interest:
                reason = 'owner'
            if not last or reason not in ('self','owner','both') or (reason == 'self' and not interest):
                reason = ''
            return {'state': state, 'title': title, 'chapter': chapters[number][0], 'chapter_complete': last,
                    'book_id': key, 'share_worthy': bool(reason), 'share_reason': reason}

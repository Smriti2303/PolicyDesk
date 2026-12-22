"""Local SQLite document index and employee-specific authorization demo."""
from __future__ import annotations
import hashlib, json, os, re, sqlite3, threading, time, uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from contextvars import ContextVar, copy_context
from time import perf_counter_ns
import pymupdf as fitz
import httpx
import numpy as np
import policy_diagnostics
import policy_layout
from policy_authority import cover_fields, cover_profile, valid_cover_value
from policy_embeddings import PROFILE, embedding_profile, local_embeddings
from policy_tables import TABLE_INDEX_VERSION, extract_document_tables

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv('POLICYDESK_DATA_DIR') or ROOT / 'data').resolve()
UPLOADS = DATA / 'uploads'
DB_PATH = DATA / 'policies.db'
LOCK = threading.RLock()
INTRANET_CHAT_CONTEXT = 6144
INTRANET_CHAT_KEEP_ALIVE = '10m'
POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pdf-indexer')
INTRANET_EMBED_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='intranet-embeddings')
INTRANET_TABLE_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='intranet-tables')
INTRANET_LAYOUT_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='intranet-layout')
_index_directory = ContextVar('index_directory', default=DATA)
_INDEX_JOBS = {}
_INDEX_JOBS_LOCK = threading.Lock()
DEMO_USERS = {
 'EMP001': {'name':'Maya Chen', 'label':'Employee 001'},
 'EMP002': {'name':'Jordan Patel', 'label':'Employee 002'},
 'EMP003': {'name':'Alex Rivera', 'label':'Employee 003'},
 'ADMIN': {'name':'Demo Content Administrator', 'label':'Administrator'},
}

@contextmanager
def use_intranet_index(directory):
    token = _index_directory.set(directory)
    try:
        yield
    finally:
        _index_directory.reset(token)


def conn():
    directory = _index_directory.get()
    if directory is None:
        DATA.mkdir(exist_ok=True, parents=True)
        UPLOADS.mkdir(exist_ok=True, parents=True)
        path = DB_PATH
    else:
        directory.mkdir(exist_ok=True, parents=True)
        path = directory / 'policies.db'
    db = sqlite3.connect(path, timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db

def init_db():
    with LOCK, closing(conn()) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS documents(
          id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
          sha TEXT, status TEXT NOT NULL DEFAULT 'queued', pages INTEGER DEFAULT 0,
          chunk_count INTEGER DEFAULT 0, error TEXT, created REAL, updated REAL,
          embedding_profile TEXT NOT NULL DEFAULT 'ollama:bge-m3');
        CREATE TABLE IF NOT EXISTS grants(
          employee_id TEXT NOT NULL, document_id TEXT NOT NULL,
          PRIMARY KEY(employee_id, document_id),
          FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS chunks(
          id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,
          page INTEGER NOT NULL, ord INTEGER NOT NULL, content TEXT NOT NULL,
          embedding BLOB,
          FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(content, content='chunks', content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
          INSERT INTO chunks_fts(rowid,content) VALUES(new.id,new.content); END;
        CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
          INSERT INTO chunks_fts(chunks_fts,rowid,content) VALUES('delete',old.id,old.content); END;
        CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE OF content ON chunks BEGIN
          INSERT INTO chunks_fts(chunks_fts,rowid,content) VALUES('delete',old.id,old.content);
          INSERT INTO chunks_fts(rowid,content) VALUES(new.id,new.content); END;
        CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(document_id);
        CREATE INDEX IF NOT EXISTS ix_grants_emp ON grants(employee_id);
        CREATE TABLE IF NOT EXISTS policy_table_index(
          document_id TEXT PRIMARY KEY, sha TEXT NOT NULL, revision INTEGER NOT NULL, pages TEXT NOT NULL,
          FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS policy_layout_index(
          document_id TEXT PRIMARY KEY, sha TEXT NOT NULL, revision INTEGER NOT NULL, complete INTEGER NOT NULL,
          pages TEXT NOT NULL, FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS policy_cover_index(
          document_id TEXT PRIMARY KEY, profile TEXT NOT NULL, size INTEGER NOT NULL, modified INTEGER NOT NULL,
          fields TEXT NOT NULL, FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS policy_text_index_timing(
          document_id TEXT PRIMARY KEY, sha TEXT NOT NULL, duration_ms REAL NOT NULL,
          FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
        ''')
        if 'embedding_profile' not in {row['name'] for row in db.execute('PRAGMA table_info(documents)')}:
            db.execute("ALTER TABLE documents ADD COLUMN embedding_profile TEXT NOT NULL DEFAULT 'ollama:bge-m3'")

def allowed(db, employee, doc_id):
    return db.execute('SELECT 1 FROM grants WHERE employee_id=? AND document_id=?',(employee,doc_id)).fetchone() is not None

def list_docs(employee):
    with conn() as db:
        rows=db.execute('''SELECT d.id,d.name,d.status,d.pages,d.chunk_count,d.error,d.updated
          FROM documents d JOIN grants g ON g.document_id=d.id
          WHERE g.employee_id=? ORDER BY d.created DESC''',(employee,)).fetchall()
        return [dict(r) for r in rows]

def all_docs():
    with conn() as db:
        rows=db.execute('SELECT id,name,status,pages,chunk_count,error,updated FROM documents ORDER BY created DESC').fetchall()
        ret=[]
        for row in rows:
            d=dict(row)
            d['employees']=[r['employee_id'] for r in db.execute('SELECT employee_id FROM grants WHERE document_id=?',(d['id'],))]
            ret.append(d)
        return ret

def grant(employee, doc_id, enabled):
    if employee not in DEMO_USERS or employee=='ADMIN': raise ValueError('Invalid employee')
    with LOCK, conn() as db:
        if not db.execute('SELECT 1 FROM documents WHERE id=?',(doc_id,)).fetchone(): raise ValueError('Document missing')
        if enabled:
            db.execute('INSERT OR IGNORE INTO grants VALUES (?,?)',(employee,doc_id))
        else:
            db.execute('DELETE FROM grants WHERE employee_id=? AND document_id=?',(employee,doc_id))

def word_chunks(text, size=180, overlap=35):
    words=text.split()
    if not words: return []
    result=[]; pos=0
    while pos < len(words):
        result.append(' '.join(words[pos:pos+size]))
        if pos+size >= len(words): break
        pos+=size-overlap
    return result

def sha_file(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for part in iter(lambda:f.read(1024*1024),b''): h.update(part)
    return h.hexdigest()

def local_ollama_url():
    url = httpx.URL(os.getenv('OLLAMA_URL', 'http://127.0.0.1:11434'))
    if (url.scheme != 'http' or url.host not in {'127.0.0.1', '::1', 'localhost'}
            or url.username or url.password or url.query or url.fragment):
        raise ValueError('Intranet policies require a loopback Ollama service.')
    return str(url).rstrip('/')


def require_local_model(client, base, model):
    if 'cloud' in model.casefold():
        raise ValueError('Intranet policies require an installed local Ollama model.')
    response = client.get(base + '/api/tags')
    response.raise_for_status()
    models = {item['name'] for item in response.json()['models'] if not item.get('remote_host')}
    if models.isdisjoint({model, model + ':latest'}):
        raise ValueError('The configured Ollama model is not installed locally.')


def embeddings(texts, timeout=180):
    if not texts: return []
    intranet = _index_directory.get() is not None
    if embedding_profile() == 'offline':
        raise RuntimeError('Local vector inference is disabled.')
    if embedding_profile() == PROFILE:
        return local_embeddings(texts)
    base = local_ollama_url() if intranet else os.getenv('OLLAMA_URL','http://127.0.0.1:11434')
    url=base.rstrip('/')+'/api/embed'
    model = os.getenv('EMBED_MODEL','bge-m3')
    with httpx.Client(timeout=timeout, **({'trust_env': False} if intranet else {})) as client:
        if intranet:
            require_local_model(client, base, model)
        resp=client.post(url,json={'model':model,'input':texts})
        resp.raise_for_status()
        vectors=resp.json()['embeddings']
        if len(vectors)!=len(texts): raise RuntimeError('Ollama embedding count mismatch')
        return [np.asarray(v,dtype=np.float32).tobytes() for v in vectors]

def locate_tessdata():
    """Find usable language data without depending on PowerShell or PATH."""
    from shutil import which
    language = os.getenv('OCR_LANGUAGE', 'eng')
    language_files = [code + '.traineddata' for code in language.split('+')]
    supplied = os.getenv('TESSDATA_DIR', '').strip().strip('"')
    candidates = []
    if supplied:
        candidates.append(Path(supplied))
    prefix = os.getenv('TESSDATA_PREFIX', '').strip().strip('"')
    if prefix:
        candidates += [Path(prefix), Path(prefix) / 'tessdata']
    candidates += [ROOT / 'data' / 'tessdata',
                   Path('C:/Program Files/Tesseract-OCR/tessdata'),
                   Path('C:/Program Files (x86)/Tesseract-OCR/tessdata'),
                   Path('/usr/share/tesseract-ocr/5/tessdata'),
                   Path('/usr/share/tessdata')]
    local_app_data = os.getenv('LOCALAPPDATA')
    if local_app_data:
        candidates.append(Path(local_app_data) / 'Tesseract-OCR' / 'tessdata')
    exe = which('tesseract')
    if exe:
        candidates.append(Path(exe).parent / 'tessdata')
    for folder in candidates:
        if all((folder / item).is_file() for item in language_files):
            return str(folder.resolve())
    raise RuntimeError(
        f'OCR language data missing ({", ".join(language_files)}). Install Tesseract with '
        'the language pack and set TESSDATA_DIR in .env to the tessdata directory. '
        'Then run 05_CHECK_OCR.cmd. No OCR content was indexed.'
    )


def _merge_ocr(native: str, recognized: str) -> str:
    """Preserve native text while retaining OCR text for embedded scanned images."""
    if not native:
        return recognized
    if not recognized:
        return native
    if native in recognized:
        return recognized
    # Often partial OCR returns a native-text section followed by image text.
    # If not, retaining both is safer than losing the scanned policy value.
    return native + '\n' + recognized


def extract_pages(pdf_path: Path):
    """Return (page, searchable text, extraction method) from text and scanned PDFs."""
    minimum = int(os.getenv('OCR_MIN_TEXT_CHARS', '40'))
    ocr_enabled = os.getenv('ENABLE_OCR', 'true').lower() in ('1', 'true', 'yes', 'on')
    language = os.getenv('OCR_LANGUAGE', 'eng')
    dpi = int(os.getenv('OCR_DPI', '200'))
    image_fraction = float(os.getenv('OCR_IMAGE_AREA_THRESHOLD', '0.18'))
    results = []
    tessdata = None
    with fitz.open(pdf_path) as doc:
        for n, page in enumerate(doc):
            native = page.get_text('text', sort=True).strip()
            text = native
            method = 'native'
            area = max(page.rect.get_area(), 1.0)
            coverage = 0.0
            try:
                boxes = [fitz.Rect(item['bbox']) & page.rect
                         for item in page.get_image_info(xrefs=False)]
                coverage = min(1.0, sum(max(0.0, r.get_area()) for r in boxes) / area)
            except Exception:
                pass
            needs_ocr = len(native) < minimum or coverage >= image_fraction
            if needs_ocr and ocr_enabled:
                if tessdata is None:
                    tessdata = locate_tessdata()
                try:
                    # Partial OCR preserves native selectable text and recognizes
                    # image regions, but full OCR fallback catches layouts that
                    # fail to expose image text in the partial textpage.
                    partial = page.get_textpage_ocr(language=language, dpi=dpi,
                                                    full=not bool(native), tessdata=tessdata)
                    recognized = page.get_text('text', textpage=partial, sort=True).strip()
                    if native and coverage >= image_fraction:
                        native_words = set(re.findall(r'\w+', native.casefold()))
                        # Full-page OCR is intentionally used for large embedded
                        # images if partial OCR fails to add visible content.
                        if not set(re.findall(r'\w+', recognized.casefold())) - native_words:
                            full_page = page.get_textpage_ocr(language=language, dpi=dpi,
                                                              full=True, tessdata=tessdata)
                            recognized = page.get_text('text', textpage=full_page, sort=True).strip()
                        if not recognized:
                            raise RuntimeError('Full-page OCR returned no text for the mixed page')
                        if not set(re.findall(r'\w+', recognized.casefold())) - native_words:
                            # OCR confirmed the selectable text without finding more words.
                            results.append((n+1, native, 'native'))
                            continue
                    text = _merge_ocr(native, recognized)
                    if not recognized and not native:
                        raise RuntimeError('OCR returned no text')
                    method = 'ocr_full' if not native else 'ocr_partial'
                except Exception as exc:
                    # A missing section of a mixed page is worse than an obvious
                    # failure: do not report a partial policy as complete.
                    raise RuntimeError(f'OCR failed on page {n+1}: {exc}') from exc
            elif needs_ocr and not native:
                raise RuntimeError(f'Page {n+1} is image-only and ENABLE_OCR=false')
            if not text.strip():
                raise ValueError(f'Page {n+1} has no searchable text. Check OCR settings.')
            results.append((n+1, text, method))
    return results


def image_to_pdf(image_path: Path, output_path: Path):
    """Normalize PNG/JPEG/TIFF image to a PDF so normal viewer/citations work."""
    with fitz.open(image_path) as image_doc:
        # Some TIFFs have multiple frames/pages; preserve all of them.
        with fitz.open() as result:
            for page in image_doc:
                pix=page.get_pixmap(matrix=fitz.Matrix(1,1),alpha=False)
                rect=fitz.Rect(0,0,pix.width,pix.height)
                out=result.new_page(width=rect.width,height=rect.height)
                out.insert_image(rect,stream=pix.tobytes('png'))
            result.save(output_path,garbage=4,deflate=True)
    return output_path

def _current_work(db, doc_id, source, status, started):
    return db.execute(
        'SELECT 1 FROM documents WHERE id=? AND path=? AND sha IS ? AND status=? AND updated IS ?',
        (doc_id, *source, status, started),
    ).fetchone() is not None


def _queue_index_work(pool, work, doc_id, *args):
    with closing(conn()) as db:
        document = db.execute('SELECT path,sha FROM documents WHERE id=?', (doc_id,)).fetchone()
    if not document:
        return None
    key = (work, _index_directory.get(), doc_id, document['path'], document['sha'], args)
    with _INDEX_JOBS_LOCK:
        existing = _INDEX_JOBS.get(key)
        if existing is not None and not existing.done():
            return existing
        job = pool.submit(copy_context().run, work, doc_id, *args)
        _INDEX_JOBS[key] = job

    def finished(completed):
        with _INDEX_JOBS_LOCK:
            if _INDEX_JOBS.get(key) is completed:
                del _INDEX_JOBS[key]

    job.add_done_callback(finished)
    return job


def embed_document(doc_id):
    profile = (embedding_profile() if _index_directory.get() is not None
               else 'ollama:' + os.getenv('EMBED_MODEL', 'bge-m3'))
    started = None
    try:
        with LOCK, closing(conn()) as db, db:
            document = db.execute(
                'SELECT path,sha,status,chunk_count,embedding_profile FROM documents WHERE id=?',
                (doc_id,),
            ).fetchone()
            if (not document or not document['chunk_count']
                    or document['status'] not in {'ready', 'searchable', 'embedding'}):
                return
            if document['embedding_profile'] != profile:
                db.execute('UPDATE chunks SET embedding=NULL WHERE document_id=?', (doc_id,))
            rows = db.execute('''
                SELECT id,content FROM chunks
                WHERE document_id=? AND embedding IS NULL ORDER BY id
            ''', (doc_id,)).fetchall()
            if document['status'] == 'ready' and not rows:
                return
            source = (document['path'], document['sha'])
            started = time.time()
            db.execute('UPDATE documents SET embedding_profile=?,status=?,updated=? WHERE id=?',
                       (profile, 'embedding', started, doc_id))
        for start in range(0, len(rows), 12):
            batch = rows[start:start + 12]
            vectors = embeddings([row['content'] for row in batch])
            if len(vectors) != len(batch):
                raise RuntimeError('The embedding count does not match the indexed text.')
            with LOCK, closing(conn()) as db, db:
                if not _current_work(db, doc_id, source, 'embedding', started):
                    return
                db.executemany('UPDATE chunks SET embedding=? WHERE id=?',
                               [(vector, row['id']) for vector, row in zip(vectors, batch)])
        with LOCK, closing(conn()) as db, db:
            db.execute('''UPDATE documents SET status='ready',error=NULL,updated=?
                          WHERE id=? AND path=? AND sha IS ? AND status='embedding' AND updated IS ?''',
                       (time.time(), doc_id, *source, started))
    except Exception as exc:
        if started is not None:
            with LOCK, closing(conn()) as db, db:
                db.execute('''UPDATE documents SET status='searchable',error=?,updated=?
                              WHERE id=? AND path=? AND sha IS ? AND status='embedding' AND updated IS ?''',
                           (f'Semantic embeddings unavailable: {str(exc)[:300]}',
                            time.time(), doc_id, *source, started))


def queue_embeddings(doc_id):
    return _queue_index_work(INTRANET_EMBED_POOL, embed_document, doc_id)


def read_document_tables(path):
    tessdata = None

    def scan_words(pixmap):
        nonlocal tessdata
        if tessdata is None:
            tessdata = locate_tessdata()
        rgb = fitz.Pixmap(fitz.csRGB, pixmap)
        rgb.set_dpi(pixmap.xres, pixmap.yres)
        result = rgb.pdfocr_tobytes(language=os.getenv('OCR_LANGUAGE', 'eng'), tessdata=tessdata)
        with fitz.open(stream=result, filetype='pdf') as document:
            page = document[0]
            scale_x, scale_y = pixmap.width / page.rect.width, pixmap.height / page.rect.height
            return [((x0 + x1) / 2 * scale_x, (y0 + y1) / 2 * scale_y, word)
                    for x0, y0, x1, y1, word, *_ in page.get_text('words', sort=True)]

    ocr = scan_words if os.getenv('ENABLE_OCR', 'true').lower() in {'1', 'true', 'yes', 'on'} else None
    return extract_document_tables(path, ocr=ocr, dpi=int(os.getenv('OCR_DPI', '200')))


def save_document_tables(db, doc_id, digest, tables):
    db.execute('''INSERT OR REPLACE INTO policy_table_index(document_id,sha,revision,pages)
                  SELECT id,sha,?,? FROM documents WHERE id=? AND sha=?''',
               (TABLE_INDEX_VERSION, json.dumps(tables, ensure_ascii=False), doc_id, digest))


def index_saved_tables(doc_id):
    with conn() as db:
        row = db.execute('SELECT path,sha FROM documents WHERE id=?', (doc_id,)).fetchone()
    if not row or not row['sha']:
        return
    try:
        tables = read_document_tables(row['path'])
    except (OSError, ValueError, RuntimeError):
        return
    with LOCK, conn() as db:
        save_document_tables(db, doc_id, row['sha'], tables)


def queue_saved_tables(doc_id):
    return _queue_index_work(INTRANET_TABLE_POOL, index_saved_tables, doc_id)


def indexed_policy_tables(employee, document_ids):
    if not document_ids:
        return {}
    with conn() as db:
        rows = db.execute('''SELECT t.document_id,t.pages
                  FROM policy_table_index t JOIN documents d ON t.document_id=d.id AND t.sha=d.sha
                  JOIN grants g ON d.id=g.document_id
                  WHERE g.employee_id=? AND t.revision IN (?,?) AND d.status IN ('searchable','ready','embedding')
                    AND d.id IN (SELECT value FROM json_each(?))''',
                          (employee, TABLE_INDEX_VERSION, TABLE_INDEX_VERSION - 1, json.dumps(list(document_ids)))).fetchall()
    return {row['document_id']: {int(page): tables for page, tables in json.loads(row['pages']).items()}
            for row in rows}


def indexed_policy_covers(employee, document_ids):
    with closing(conn()) as db:
        rows = db.execute('''SELECT t.* FROM policy_cover_index t
            JOIN grants g ON g.document_id=t.document_id
            WHERE g.employee_id=? AND t.profile=?
              AND t.document_id IN (SELECT value FROM json_each(?))''',
                          (employee, cover_profile(), json.dumps(document_ids))).fetchall()
    return {row['document_id']: row for row in rows}


def policy_cover_fields(document_id, filepath, saved=None):
    directory = _index_directory.get()
    if directory is None:
        return {}
    path = Path(filepath).resolve()
    if not path.is_relative_to((directory / 'pdfs').resolve()):
        return {}
    try:
        info = path.stat()
    except OSError:
        return {}
    profile = cover_profile()
    if saved is None:
        with closing(conn()) as db:
            saved = db.execute('SELECT * FROM policy_cover_index WHERE document_id=? AND profile=?',
                               (document_id, profile)).fetchone()
    if saved and (saved['size'], saved['modified']) == (info.st_size, info.st_mtime_ns):
        fields = json.loads(saved['fields'])
        if all(valid_cover_value(record[0]) for record in fields.values()):
            return fields

    fields, complete = cover_fields(path, info.st_size, info.st_mtime_ns, profile)
    if complete:
        with LOCK, closing(conn()) as db, db:
            db.execute('''INSERT OR REPLACE INTO policy_cover_index(document_id,profile,size,modified,fields)
                          SELECT id,?,?,?,? FROM documents WHERE id=? AND path=?''',
                       (profile, info.st_size, info.st_mtime_ns, json.dumps(fields, ensure_ascii=False),
                        document_id, str(filepath)))
    return fields


def queue_policy_cover(doc_id, path):
    return _queue_index_work(INTRANET_TABLE_POOL, policy_cover_fields, doc_id, path)


def index_saved_layout(doc_id):
    with conn() as db:
        row = db.execute('''SELECT d.path,d.sha,t.pages,v.pages AS saved_layout,v.revision AS saved_revision FROM documents d
                            LEFT JOIN policy_table_index t ON d.id=t.document_id AND d.sha=t.sha AND t.revision=?
                            LEFT JOIN policy_layout_index v ON d.id=v.document_id AND d.sha=v.sha AND v.revision IN (?,?,?)
                            WHERE d.id=?''', (TABLE_INDEX_VERSION, *policy_layout.READABLE_LAYOUT_REVISIONS,
                                              doc_id)).fetchone()
    if not row or not row['sha']:
        return
    known = {int(page) for page in json.loads(row['pages'] or '{}')}
    stored = {int(page): layout for page, layout in json.loads(row['saved_layout'] or '{}').items()}
    if row['saved_revision'] == 3:
        for layout in stored.values():
            if layout.get('raster_graphs') == []:
                del layout['raster_graphs']

    def checkpoint(pages, complete):
        with LOCK, conn() as db:
            db.execute('''INSERT OR REPLACE INTO policy_layout_index(document_id,sha,revision,complete,pages)
                          SELECT id,sha,?,?,? FROM documents WHERE id=? AND sha=?''',
                       (policy_layout.LAYOUT_REVISION, complete, json.dumps(pages, ensure_ascii=False), doc_id, row['sha']))

    try:
        pages, complete = policy_layout.index_layout(row['path'], known, stored, checkpoint=checkpoint)
    except (OSError, ValueError, RuntimeError):
        return
    checkpoint(pages, complete)


def queue_saved_layout(doc_id):
    return _queue_index_work(INTRANET_LAYOUT_POOL, index_saved_layout, doc_id)


def indexed_policy_layout(employee, document_ids):
    if not document_ids:
        return {}
    with conn() as db:
        rows = db.execute('''SELECT t.document_id,t.pages
                  FROM policy_layout_index t JOIN documents d ON t.document_id=d.id AND t.sha=d.sha
                  JOIN grants g ON d.id=g.document_id
                  WHERE g.employee_id=? AND t.revision IN (?,?,?) AND d.status IN ('searchable','ready','embedding')
                    AND d.id IN (SELECT value FROM json_each(?))''',
                          (employee, *policy_layout.READABLE_LAYOUT_REVISIONS,
                           json.dumps(list(document_ids)))).fetchall()
    return {row['document_id']: {int(page): value for page, value in json.loads(row['pages']).items()}
            for row in rows}


def _reusable_embeddings(db, doc_id, profile, extraction):
    # The ONNX profile identifies a pinned model revision. An Ollama tag can
    # change without changing the profile name. Only reuse exact input text
    # from the same pinned model and a document sharing the employee grant.
    if profile != PROFILE:
        return {}
    texts = list(dict.fromkeys(text for _, _, text in extraction))
    rows = db.execute('''
        SELECT c.content, min(c.embedding) AS embedding
        FROM chunks c JOIN documents d ON d.id=c.document_id
        WHERE d.embedding_profile=? AND typeof(c.embedding)='blob' AND length(c.embedding)=4096
          AND (d.id=? OR d.status IN ('searchable','ready','embedding'))
          AND c.content IN (SELECT value FROM json_each(?))
          AND EXISTS (
              SELECT 1 FROM grants current_grant JOIN grants saved_grant
              ON current_grant.employee_id=saved_grant.employee_id
              WHERE current_grant.document_id=? AND saved_grant.document_id=d.id
          )
        GROUP BY c.content
    ''', (profile, doc_id, json.dumps(texts), doc_id))
    return {row['content']: row['embedding'] for row in rows
            if np.isfinite(np.frombuffer(row['embedding'], dtype=np.float32)).all()}


def index_document(doc_id):
    with closing(conn()) as db:
        doc = db.execute('SELECT path,sha,status,updated FROM documents WHERE id=?', (doc_id,)).fetchone()
    if not doc:
        return
    path = Path(doc['path'])
    source = (doc['path'], doc['sha'])
    status, started = doc['status'], doc['updated']
    try:
        digest = sha_file(path)
        intranet = _index_directory.get() is not None
        profile = (embedding_profile() if intranet else 'ollama:' + os.getenv('EMBED_MODEL', 'bge-m3'))
        with LOCK, closing(conn()) as db, db:
            existing = db.execute(
                'SELECT path,sha,status,chunk_count,embedding_profile FROM documents WHERE id=?', (doc_id,)
            ).fetchone()
            if not existing or (existing['path'], existing['sha']) != source:
                return
            if (existing['sha'] == digest and existing['status'] == 'ready'
                    and (not intranet or existing['embedding_profile'] == profile)):
                return
            resume = (intranet and existing['sha'] == digest and existing['chunk_count'] > 0
                      and existing['status'] in {'ready', 'searchable', 'embedding'})
            if not resume:
                status, started = 'extracting', time.time()
                db.execute('UPDATE documents SET status=?,error=NULL,updated=? WHERE id=?',
                           (status, started, doc_id))
        if resume:
            queue_embeddings(doc_id)
            return
        text_started = perf_counter_ns()
        pages = extract_pages(path)
        extraction = [(page, ordinal, chunk) for page, text, _ in pages
                      for ordinal, chunk in enumerate(word_chunks(text))]
        if not extraction:
            raise ValueError('No searchable text could be obtained from the document.')
        tables = None
        if intranet:
            try:
                tables = read_document_tables(path)
            except (OSError, ValueError, RuntimeError):
                pass
        if sha_file(path) != digest:
            raise ValueError('The document changed while it was being indexed. Retry this document.')
        # Transactional replacement: do not expose partial document chunks.
        with LOCK, closing(conn()) as db, db:
            reused = _reusable_embeddings(db, doc_id, profile, extraction) if intranet else {}
            complete = 'ready' if profile == 'offline' or all(text in reused for _, _, text in extraction) else 'searchable'
            replaced = db.execute('''
                UPDATE documents SET sha=?,status=?,pages=?,chunk_count=?,updated=?,embedding_profile=?
                WHERE id=? AND path=? AND sha IS ? AND status=? AND updated IS ?
            ''', (digest, complete, len(pages), len(extraction), time.time(), profile,
                  doc_id, *source, status, started))
            if not replaced.rowcount:
                return
            db.execute('DELETE FROM chunks WHERE document_id=?', (doc_id,))
            db.executemany('INSERT INTO chunks(document_id,page,ord,content,embedding) VALUES (?,?,?,?,?)',
                           [(doc_id, page, rank, text, reused.get(text)) for page, rank, text in extraction])
            if tables is not None:
                save_document_tables(db, doc_id, digest, tables)
            if intranet:
                duration_ms = (perf_counter_ns() - text_started) / 1_000_000
                db.execute('''INSERT INTO policy_text_index_timing(document_id,sha,duration_ms) VALUES (?,?,?)
                              ON CONFLICT(document_id) DO UPDATE SET sha=excluded.sha,
                              duration_ms=excluded.duration_ms''', (doc_id, digest, duration_ms))
        # Index live PDFs independently of the semantic worker so text search can use them immediately.
        if intranet:
            queue_policy_cover(doc_id, path)
            if policy_layout.enabled() or os.getenv('POLICYDESK_NATIVE_LAYOUT', 'true').lower() == 'true':
                queue_saved_layout(doc_id)
            if complete != 'ready':
                queue_embeddings(doc_id)
        else:
            embed_document(doc_id)
    except Exception as ex:
        with LOCK, closing(conn()) as db, db:
            db.execute('''UPDATE documents SET status='failed',error=?,updated=?
                          WHERE id=? AND path=? AND sha IS ? AND status=? AND updated IS ?''',
                       (str(ex)[:450], time.time(), doc_id, *source, status, started))

def queue_document(doc_id):
    return _queue_index_work(POOL, index_document, doc_id)


def insert_document(db, path, name, employees, sha=None):
    path=Path(path)
    docid=str(uuid.uuid4())
    now=time.time()
    db.execute('INSERT INTO documents(id,name,path,sha,status,created,updated) VALUES (?,?,?,?,?,?,?)',
               (docid,name,str(path),sha,'queued',now,now))
    db.executemany('INSERT INTO grants VALUES (?,?)', [(employee, docid) for employee in employees])
    return docid


def register_pdf(path:Path,name:str, employees:list[str]):
    with LOCK,conn() as db:
        demo_employees = {employee for employee in employees if employee in DEMO_USERS and employee != 'ADMIN'}
        docid = insert_document(db, path, name, demo_employees)
    queue_document(docid)
    return docid

def remove_document(docid):
    with LOCK,conn() as db:
        row=db.execute('SELECT path FROM documents WHERE id=?',(docid,)).fetchone()
        if not row: raise ValueError('Missing document')
        db.execute('DELETE FROM documents WHERE id=?',(docid,))
    try: Path(row['path']).unlink(missing_ok=True)
    except OSError: pass

def refresh_all():
    with conn() as db:
        ids=[r['id'] for r in db.execute('SELECT id FROM documents')]
    for doc_id in ids:
        queue_document(doc_id)
    return len(ids)

def retrieve(employee, query, top=7, *, document_ids=None, lexical_terms=None, prefer_lexical=False,
             semantic_timeout=15, lexical_weight=.5):
    """SQL authorization before either lexical or semantic ranking; result records are authorized."""
    if document_ids is not None and not document_ids:
        return []
    policy_diagnostics.count('retrieval_calls')
    filter_sql = '' if document_ids is None else ' AND d.id IN (SELECT value FROM json_each(?))'
    parameters = (employee,) if document_ids is None else (employee, json.dumps(document_ids))
    found = {}
    ranks = {}
    with closing(conn()) as db:
        with policy_diagnostics.phase('keyword_search'):
            terms = (re.findall(r'\w{2,}', query.lower(), re.UNICODE)
                     if lexical_terms is None else lexical_terms)[:18]
            if terms:
                fts_query = ' OR '.join('"' + term.replace('"', '') + '"' for term in terms)
                try:
                    rows = db.execute('''SELECT c.id,c.content,c.document_id,c.page,d.name,bm25(chunks_fts) AS score
                       FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid
                       JOIN grants g ON g.document_id=c.document_id
                       JOIN documents d ON d.id=c.document_id
                       WHERE g.employee_id=? AND d.status IN ('searchable','ready','embedding')''' + filter_sql +
                       ' AND chunks_fts MATCH ? ORDER BY score LIMIT 35', (*parameters, fts_query)).fetchall()
                except sqlite3.OperationalError:
                    policy_diagnostics.count('keyword_failures')
                else:
                    for rank, row in enumerate(rows, 1):
                        found[row['id']] = dict(row)
                        ranks[row['id']] = lexical_weight / (40 + rank)
        # Semantic comparison uses only rows from authorized documents.
        similar = []
        if semantic_timeout is not None and (not prefer_lexical or not found):
            try:
                with policy_diagnostics.phase('vector_candidates'):
                    profile = (embedding_profile() if _index_directory.get() is not None
                               else 'ollama:' + os.getenv('EMBED_MODEL', 'bge-m3'))
                    eligible = db.execute('''SELECT c.id,c.content,c.document_id,c.page,d.name,c.embedding
                         FROM chunks c JOIN grants g ON g.document_id=c.document_id
                         JOIN documents d ON d.id=c.document_id
                         WHERE g.employee_id=? AND c.embedding IS NOT NULL AND d.embedding_profile=?
                           AND d.status IN ('searchable','ready','embedding')''' + filter_sql,
                                          (parameters[0], profile, *parameters[1:])).fetchall()
                if eligible:
                    policy_diagnostics.count('query_embedding_calls')
                    with policy_diagnostics.phase('query_embedding'):
                        qv = np.frombuffer(embeddings([query], timeout=semantic_timeout)[0], dtype=np.float32)
                    with policy_diagnostics.phase('vector_similarity'):
                        query_norm = np.linalg.norm(qv)
                        for row in eligible:
                            vector = np.frombuffer(row['embedding'], dtype=np.float32)
                            if vector.shape != qv.shape:
                                continue
                            denom = float(np.linalg.norm(vector) * query_norm)
                            if denom:
                                score = float(np.dot(vector, qv) / denom)
                                if score > 0.2:
                                    similar.append((score, row))
                        similar.sort(key=lambda match: match[0], reverse=True)
                else:
                    policy_diagnostics.count('empty_vector_searches')
            except Exception:
                policy_diagnostics.count('semantic_failures')
                similar.clear()
        else:
            policy_diagnostics.count('lexical_only_searches')
        with policy_diagnostics.phase('rank_fusion'):
            for rank, (_, row) in enumerate(similar[:35], 1):
                if row['id'] not in found:
                    found[row['id']] = row
                ranks[row['id']] = ranks.get(row['id'], 0) + (1 - lexical_weight) / (40 + rank)
            results = sorted(found.values(), key=lambda row: ranks[row['id']], reverse=True)
            return [{key: row[key] for key in ('id', 'content', 'document_id', 'page', 'name')} for row in results[:top]]


def indexed_pages(employee, document_ids, *, first_page_only=False, page_keys=None):
    """Recover the full stored page text, keeping the checked employee scope."""
    if not document_ids or page_keys is not None and not page_keys:
        return []
    parameters = (employee, json.dumps(document_ids), first_page_only)
    page_filter = ''
    if page_keys is not None:
        page_filter = '''AND (c.document_id,c.page) IN (
            SELECT json_extract(value,'$[0]'),json_extract(value,'$[1]') FROM json_each(?)
        )'''
        parameters += (json.dumps(page_keys),)
    pages = {}
    with closing(conn()) as db:
        rows = db.execute('''
            SELECT c.document_id,c.page,c.content,d.name
            FROM chunks c JOIN grants g ON g.document_id=c.document_id
            JOIN documents d ON d.id=c.document_id
            WHERE g.employee_id=? AND c.document_id IN (SELECT value FROM json_each(?))
              AND d.status IN ('searchable','ready','embedding')
              AND (NOT ? OR c.page=1)
        ''' + page_filter + '''
            ORDER BY c.document_id,c.page,c.ord
        ''', parameters)
        for row in rows:
            key = (row['document_id'], row['page'])
            page = pages.setdefault(key, {'document_id': key[0], 'page': key[1], 'name': row['name'], 'words': []})
            words = row['content'].split()
            # The existing index overlaps each successive chunk by 35 words.
            overlap = min(35, len(page['words']), len(words))
            while overlap and page['words'][-overlap:] != words[:overlap]:
                overlap -= 1
            page['words'].extend(words[overlap:])
    for page in pages.values():
        page['content'] = ' '.join(page.pop('words'))
    return list(pages.values())


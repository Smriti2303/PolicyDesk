"""Loopback-only demo of permission-scoped policy search."""
import os
import secrets
import uuid
from contextlib import asynccontextmanager, closing
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / '.env')

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from starlette.concurrency import run_in_threadpool

import core
from public_answers import prepare_answer, stream_answer
from seed import seed_demo
from policy_word import render_docx_snapshot
from policy_workbook import render_xls_snapshot, render_xlsx_snapshot

COOKIE = 'policydesk_demo'
sign = URLSafeTimedSerializer(os.getenv('SESSION_SECRET') or secrets.token_urlsafe(32), salt='policydesk-demo-v1')


@asynccontextmanager
async def lifespan(app):
    core.UPLOADS.mkdir(parents=True, exist_ok=True)
    core.init_db()
    if os.getenv('POLICYDESK_SEED_DEMO', 'true').lower() == 'true':
        await run_in_threadpool(seed_demo)
    profile = core.embedding_profile()
    with closing(core.conn()) as database:
        pending = database.execute(
            "SELECT id FROM documents WHERE status IN ('queued','extracting','embedding','searchable') "
            "OR (status='ready' AND embedding_profile<>?)", (profile,),
        ).fetchall()
    for row in pending:
        core.queue_document(row['id'])
    yield


app = FastAPI(title='PolicyDesk Local Demo', lifespan=lifespan)
app.mount('/static', StaticFiles(directory=BASE / 'static'), name='static')


@app.middleware('http')
async def loopback_only(request, call_next):
    if request.url.hostname not in {'127.0.0.1', 'localhost', '::1'} or (
        request.client is None or request.client.host not in {'127.0.0.1', '::1'}
    ):
        return JSONResponse({'detail': 'This workbench is accessible only from this computer.'}, status_code=403)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    return response


def identity(req:Request):
    raw=req.cookies.get(COOKIE,'')
    try:
        token=sign.loads(raw,max_age=3600*8)
        if token['user'] in core.DEMO_USERS:return token
    except (BadSignature,SignatureExpired,KeyError,TypeError): pass
    raise HTTPException(401,'Session not established. Select a demo employee on the login screen.')

def admin(req):
    who=identity(req)
    if who['user']!='ADMIN': raise HTTPException(403,'Demo administrator access required')
    return who

def assert_csrf(req,who):
    if req.headers.get('x-demo-csrf')!=who['csrf']:
        raise HTTPException(403,'Invalid demo session action token')

@app.get('/',response_class=HTMLResponse)
def root():
    return FileResponse(BASE/'static'/'index.html')

@app.get('/api/session')
def session(req:Request):
    try:
        who=identity(req)
        return {'logged_in':True,'user':who['user'],'name':core.DEMO_USERS[who['user']]['name'],'csrf':who['csrf'],'is_admin':who['user']=='ADMIN', 'voice':os.getenv('POLICYDESK_VOICE', 'false').lower()=='true', 'cloud':os.getenv('POLICYDESK_PROVIDER', 'offline').lower()=='openai'}
    except HTTPException:return {'logged_in':False,'demo_users':[{'id':k,**v} for k,v in core.DEMO_USERS.items()]}

@app.post('/api/demo-login')
async def login(req:Request,response:Response):
    payload=await req.json(); user=payload.get('user','')
    if user not in core.DEMO_USERS: raise HTTPException(400,'Unknown demo identity')
    csrf=secrets.token_urlsafe(24)
    response.set_cookie(COOKIE,sign.dumps({'user':user,'csrf':csrf}),max_age=8*3600,httponly=True,samesite='strict',secure=False)
    return {'ok':True}

@app.post('/api/logout')
def logout(req:Request,response:Response):
    who=identity(req);assert_csrf(req,who)
    response.delete_cookie(COOKIE)
    return {'ok':True}

@app.get('/api/policies')
def policies(req:Request):
    who=identity(req)
    return {'employee':who['user'],'policies':core.all_docs() if who['user']=='ADMIN' else core.list_docs(who['user'])}

@app.post('/api/upload')
async def upload(req:Request, files:list[UploadFile]=File(...)):
    who=identity(req);assert_csrf(req,who)
    if not files or len(files)>100:raise HTTPException(400,'Upload 1 to 100 policy documents per batch')
    max_bytes=int(os.getenv('MAX_PDF_MB','25'))*1024*1024
    accepted={'.pdf','.docx','.xls','.xlsx','.png','.jpg','.jpeg','.tif','.tiff'}
    # Employee uploads are private to the selected demo employee.
    # Admin uploads are shared to all three demo employees by default.
    employees=[u for u in core.DEMO_USERS if u!='ADMIN'] if who['user']=='ADMIN' else [who['user']]
    result=[]
    for f in files:
        name=Path((f.filename or 'policy.pdf').replace('\\','/')).name[:150]
        suffix=Path(name).suffix.lower()
        if suffix not in accepted:
            result.append({'name':name,'error':'Supported files: PDF, DOCX, XLS/XLSX, PNG, JPEG, TIFF'});continue
        uid=str(uuid.uuid4())
        destination=core.UPLOADS/(uid+suffix)
        written=0
        try:
            with destination.open('wb') as target:
                while True:
                    data=await f.read(1024*1024)
                    if not data:break
                    written+=len(data)
                    if written>max_bytes: raise ValueError(f'Document larger than {max_bytes//(1024*1024)} MB limit')
                    target.write(data)
            # Never trust browser-reported MIME types or filenames alone.
            if suffix == '.pdf':
                if written<8 or destination.open('rb').read(5)!=b'%PDF-':
                    raise ValueError('Invalid PDF file signature')
                with core.fitz.open(destination) as check:
                    if not check.is_pdf or len(check)<1:raise ValueError('Invalid PDF')
            elif suffix in {'.docx', '.xls', '.xlsx'}:
                original = destination
                destination = core.UPLOADS/(uid+'.pdf')
                try:
                    renderer = {'.docx': render_docx_snapshot, '.xls': render_xls_snapshot, '.xlsx': render_xlsx_snapshot}[suffix]
                    await run_in_threadpool(renderer, original, destination)
                finally:
                    original.unlink(missing_ok=True)
                name += ' (search snapshot)'
            else:
                # Image -> internal PDF; preserve one viewer/answer path.
                normalized=core.UPLOADS/(uid+'.pdf')
                try:
                    core.image_to_pdf(destination,normalized)
                finally:
                    destination.unlink(missing_ok=True)
                destination=normalized
                name=name+'.pdf'
            digest=core.sha_file(destination)
            with core.conn() as db:
                prior=db.execute('SELECT id FROM documents WHERE sha=? AND status IN ("ready","searchable","embedding")',(digest,)).fetchone()
            if prior:
                destination.unlink(missing_ok=True)
                for emp in employees:core.grant(emp,prior['id'],True)
                result.append({'name':name,'status':'reused existing index','id':prior['id']})
            else:
                document_id=core.register_pdf(destination,name,employees)
                result.append({'name':name,'status':'queued','id':document_id})
        except Exception as exc:
            destination.unlink(missing_ok=True)
            result.append({'name': name, 'error': 'Unable to read this document. Verify its format and size.'})
        finally: await f.close()
    return {'uploaded':result,'count':len(result)}

@app.get('/api/documents/{doc_id}/pdf')
def pdf(doc_id:str,req:Request):
    who=identity(req)
    with core.conn() as db:
        row=db.execute('SELECT name,path FROM documents WHERE id=?',(doc_id,)).fetchone()
        if not row:raise HTTPException(404,'Not found')
        if who['user']!='ADMIN' and not core.allowed(db,who['user'],doc_id):raise HTTPException(403,'Not authorized')
        if not Path(row['path']).is_file(): raise HTTPException(404,'PDF source is missing')
        return FileResponse(row['path'],media_type='application/pdf',filename=row['name'],content_disposition_type='inline')

@app.post('/api/chat')
async def chat(request: Request):
    viewer = identity(request)
    assert_csrf(request, viewer)
    data = await request.json()
    question = str(data.get('question', '')).strip()[:1000]
    if not question:
        raise HTTPException(400, 'Enter a question')
    allow_cloud = data.get('allow_cloud') is True
    prepared = await run_in_threadpool(prepare_answer, viewer['user'], question)
    return StreamingResponse(stream_answer(question, prepared, allow_cloud), media_type='text/event-stream',
                             headers={'X-Accel-Buffering': 'no'})


@app.post('/api/transcribe')
async def transcribe(request: Request):
    viewer = identity(request)
    assert_csrf(request, viewer)
    if os.getenv('POLICYDESK_VOICE', 'false').lower() != 'true':
        raise HTTPException(503, 'Voice input is disabled. Check the optional local voice setup.')
    recording = bytearray()
    async for block in request.stream():
        recording.extend(block)
        if len(recording) > 2_097_152:
            raise HTTPException(413, 'Maximum local recording size is 2 MB.')
    try:
        from voice_transcription import transcribe_question
        text = await run_in_threadpool(transcribe_question, bytes(recording))
        return {'text': text}
    except (RuntimeError, ValueError):
        raise HTTPException(422, 'The speech recognizer could not process this clip.') from None


@app.post('/api/admin/permission')
async def change_permission(req:Request):
    who=admin(req);assert_csrf(req,who)
    data=await req.json()
    try:core.grant(str(data['employee']),str(data['document_id']),data.get('enabled') is True)
    except (ValueError,KeyError) as ex:raise HTTPException(400,str(ex))
    return {'ok':True}

@app.post('/api/admin/reindex')
def reindex(req:Request):
    who=admin(req);assert_csrf(req,who)
    return {'queued':core.refresh_all()}

@app.delete('/api/admin/documents/{doc_id}')
def delete_doc(doc_id:str,req:Request):
    who=admin(req);assert_csrf(req,who)
    try:core.remove_document(doc_id)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return {'ok':True}

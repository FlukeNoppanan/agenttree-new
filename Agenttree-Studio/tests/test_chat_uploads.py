from uuid import uuid4
import json
import pytest
from sqlalchemy import select
from tests.test_chat_sessions import chat, send  # noqa: F401
from tests.test_public_api import clients  # noqa: F401
from backend.models.chat import ChatUpload
from backend.models.run import Run, RunArtifact
from backend.services.chat_uploads import MAX_UPLOAD_BYTES, extract, upload_path

@pytest.fixture(autouse=True)
def uploads_root(tmp_path,monkeypatch):
    monkeypatch.setenv('AGENTTREE_STUDIO_ARTIFACT_ROOT',str(tmp_path/'artifacts'))

def post(client,room,name='notes.txt',body=b'Facts from a user document'):
    return client.post(f'/api/workspace/chats/{room}/uploads',params={'filename':name},content=body,headers={'content-type':'application/octet-stream'})

def test_upload_context_download_isolation_revocation_and_idempotency(chat):
    admin,client,factory,user,tree,room,submissions=chat
    uploaded=post(client,room);assert uploaded.status_code==201,uploaded.text
    file=uploaded.json();assert file['extraction_status']=='ready' and file['name']=='notes.txt'
    endpoint=f'/api/workspace/chats/{room}/uploads/{file["id"]}'
    assert client.get(endpoint).content==b'Facts from a user document'
    assert 'attachment;' in client.get(endpoint).headers['content-disposition']
    assert admin.get(endpoint).status_code==404 and post(admin,room).status_code==404
    another=client.post('/api/workspace/chats',json={'tree_id':tree}).json()['id']
    payload={'text':'Summarize the attachment','request_id':str(uuid4()),'execution_mode':'deep','upload_ids':[file['id']]}
    assert client.post(f'/api/workspace/chats/{another}/messages',json=payload).status_code==404
    first=client.post(f'/api/workspace/chats/{room}/messages',json=payload);assert first.status_code==202,first.text
    assert client.post(f'/api/workspace/chats/{room}/messages',json=payload).json()['active_run_id']==first.json()['active_run_id']
    assert len(submissions)==1
    with factory() as db:
        run=db.get(Run,submissions[0]);assert 'Facts from a user document' in str(run.input_json)
        run.status='completed';run.final_status='completed';run.output_json={'value':'Saved answer'};db.commit()
    saved=client.get(f'/api/workspace/chats/{room}').json();assert saved['messages'][0]['uploads']==[file]
    assert client.delete(endpoint).status_code==409
    payload['upload_ids']=[]
    assert client.post(f'/api/workspace/chats/{room}/messages',json=payload).status_code==409
    assert send(client,room,'What were the facts?').status_code==202
    with factory() as db:
        assert 'Facts from a user document' in str(db.get(Run,submissions[-1]).input_json)
    assert admin.put('/api/users/'+user['id'],json={'allowed_tree_ids':[]}).status_code==200
    assert client.get(endpoint).status_code==404

def test_exact_50mb_allowed_oversize_body_header_and_stream_rejected(chat):
    _,client,factory,_,_,room,_=chat
    exact=post(client,room,'large.bin',b'x'*MAX_UPLOAD_BYTES)
    assert exact.status_code==201 and exact.json()['size_bytes']==MAX_UPLOAD_BYTES
    response=client.post(f'/api/workspace/chats/{room}/uploads?filename=over.txt',content=b'x',headers={'content-length':str(MAX_UPLOAD_BYTES+1)})
    assert response.status_code==413
    oversized=post(client,room,'too-big.bin',b'x'*(MAX_UPLOAD_BYTES+1));assert oversized.status_code==413
    response=client.post(f'/api/workspace/chats/{room}/uploads?filename=stream.bin',content=iter([b'x'*25_000_000,b'x'*25_000_001]))
    assert response.status_code==413
    with factory() as db: assert len(db.scalars(select(ChatUpload)).all())==1
    assert len(list(upload_path(exact.json()['id']).parent.glob('*.blob')))==1

def test_retry_failed_chat_preserves_mode_and_authorized_attachment(chat):
    admin, client, factory, user, _, room, submissions = chat
    attachment = post(client, room).json()["id"]
    endpoint = f"/api/workspace/chats/{room}/messages"
    request = {"text": "Summarize the attachment", "execution_mode": "deep", "upload_ids": [attachment]}
    original = client.post(endpoint, json={**request, "request_id": str(uuid4())}).json()["active_run_id"]
    with factory() as db:
        db.get(Run, original).status = "failed"
        db.commit()

    retry = {**request, "request_id": str(uuid4()), "retry_of_run_id": original}
    assert client.post(endpoint, json={**retry, "execution_mode": "fast"}).status_code == 409
    response = client.post(endpoint, json=retry)
    assert response.status_code == 202
    restarted = response.json()["active_run_id"]
    assert restarted != original
    assert client.post(endpoint, json=retry).json()["active_run_id"] == restarted
    assert submissions == [original, restarted]
    with factory() as db:
        assert db.get(Run, original).status == "failed"
        run = db.get(Run, restarted)
        assert run.metadata_json["execution_mode"] == "deep"
        context = json.loads(run.input_json["input"])
        assert context["conversation"] == []
        assert context["attached_documents"][0]["id"] == attachment
    assert admin.put('/api/users/'+user['id'], json={'allowed_tree_ids': []}).status_code == 200
    assert client.post(endpoint, json={**retry, "request_id": str(uuid4())}).status_code == 404

def test_combined_limit_safe_filename_pending_delete_and_integrity(chat):
    _,client,factory,_,_,room,_=chat
    one=post(client,room,'../../my notes.txt',b'a'*25_000_001).json()
    two=post(client,room,'more.bin',b'b'*25_000_000).json()
    assert one['name']=='my notes.txt' and '..' not in str(upload_path(one['id']))
    payload={'text':'Read','request_id':str(uuid4()),'upload_ids':[one['id'],two['id']]}
    assert client.post(f'/api/workspace/chats/{room}/messages',json=payload).status_code==413
    endpoint=f'/api/workspace/chats/{room}/uploads/{one["id"]}'
    assert client.delete(endpoint).status_code==204 and not upload_path(one['id']).exists()
    upload_path(two['id']).write_bytes(b'corrupt')
    assert client.get(f'/api/workspace/chats/{room}/uploads/{two["id"]}').status_code==404
    assert client.post(f'/api/workspace/chats/{room}/messages',json={**payload,'upload_ids':[two['id']]}).status_code==409

def test_extract_text_pdf_docx_and_binary_without_executing_files(tmp_path):
    import io,zipfile
    from pypdf import PdfWriter
    path=tmp_path/'text';path.write_text('ก'*17000)
    text,status,truncated=extract(path,'thai.txt');assert status=='ready' and len(text)==16000 and truncated
    path.write_bytes(b'\x00\x00\x00');assert extract(path,'binary.txt')[1]=='unreadable'
    assert extract(path,'image.png')[1]=='unsupported'
    writer=PdfWriter();writer.add_blank_page(width=100,height=100)
    with path.open('wb') as stream:writer.write(stream)
    assert extract(path,'document.pdf')[1]=='no_text'
    with zipfile.ZipFile(path,'w') as archive:
        archive.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>ข้อเท็จจริงในเอกสาร</w:t></w:r></w:p></w:body></w:document>')
    assert extract(path,'document.docx')==('ข้อเท็จจริงในเอกสาร','ready',False)
    with zipfile.ZipFile(path,'w') as archive:archive.writestr('word/document.xml','<!DOCTYPE root [<!ENTITY x "bad">]><root/>')
    assert extract(path,'document.docx')[1]=='unreadable'

def test_historical_failure_explains_no_manager_without_rewriting_run(chat):
    _,client,factory,_,_,room,_=chat
    identifier=send(client,room).json()['active_run_id']
    with factory() as db:
        run=db.get(Run,identifier);run.status='failed';run.error_code='EXECUTION_ERROR';run.state_json={'orchestration_plan':{'status':'no_manager'}};db.commit()
    message=client.get(f'/api/workspace/chats/{room}').json()['messages'][1]
    assert message['status']=='failed' and message['failure_code']=='NO_MATCHING_AGENT'
    with factory() as db:assert db.get(Run,identifier).error_code=='EXECUTION_ERROR'

def test_framework_no_manager_failure_keeps_final_status_and_usage(database,tmp_path,monkeypatch):
    import json
    from agenttree.providers import ProviderResponse
    from backend.services.core_runtime import StudioAgentTreeRuntime
    from backend.services.runtime_builder import RuntimeBuilder
    from backend.services.run_service import RunService
    from backend.schemas.run import InvocationRequest
    from tests.test_runs import runtime_tree,ScriptedProvider
    from backend.services.tree_service import TreeService
    tree,_,_=runtime_tree(database);assert TreeService(database).validate(tree.id,mark_ready=True).valid
    class NoMatch(ScriptedProvider):
        def generate(self,request):
            if request.metadata.get('strategy')=='triage':
                return ProviderResponse(json.dumps({'objective':'Convert document','required_capabilities':[]} ),self.name)
            return super().generate(request)
    builder=RuntimeBuilder(database,provider_factory=lambda connection,model,credential,name:NoMatch(name,model))
    runtime=StudioAgentTreeRuntime(max_workers=1,max_pending=1)
    try:
        service=RunService(database,runtime_builder=builder,core_runtime=runtime)
        run=service.prepare(tree.id,InvocationRequest(input={'input':'Convert PDF'},execution_mode='deep',metadata={'disable_manager_fallback':True}),invocation_source='user_chat')
        result=service.execute(run.id,timeout_seconds=10)
        assert result.status=='failed' and result.final_status=='failed' and result.error_code=='NO_MATCHING_AGENT'
        assert result.state['final_result']['error']['type']=='NoWork'
        assert result.usage is not None
    finally:runtime.shutdown()

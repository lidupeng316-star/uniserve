"""知识库 API：文档列表/导入/查看 chunk/检索测试/重建索引。租户隔离在 services 收口。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import KnowledgeChunk, User
from ..schemas import KnowledgeImportIn, KnowledgeSearchIn
from ..services import knowledge as svc

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


def _doc_out(db: Session, doc) -> dict:
    chunk_count = db.scalar(
        select(func.count(KnowledgeChunk.id)).where(KnowledgeChunk.doc_id == doc.id)
    )
    return {
        "id": doc.id, "title": doc.title, "source_type": doc.source_type,
        "language": doc.language, "version": doc.version,
        "chunk_count": chunk_count or 0, "updated_at": doc.updated_at,
    }


@router.get("/docs")
def list_docs(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [_doc_out(db, d) for d in svc.list_documents(db, user.tenant_id)]


@router.post("/import")
def import_doc(
    body: KnowledgeImportIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能导入知识")
    if body.format not in ("markdown", "text", "csv"):
        raise HTTPException(status_code=422, detail="format 只支持 markdown/text/csv")
    if len(body.content) > 200_000:
        raise HTTPException(status_code=413, detail="文档过大（上限 200KB）")
    try:
        doc = svc.import_document(
            db, user.tenant_id, body.title.strip(), body.content,
            source_type=body.source_type, language=body.language, fmt=body.format,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return _doc_out(db, doc)


@router.get("/docs/{doc_id}/chunks")
def doc_chunks(
    doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    doc = svc.get_document(db, user.tenant_id, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    return {
        "doc": _doc_out(db, doc),
        "chunks": [
            {
                "id": c.id, "chunk_index": c.chunk_index, "heading": c.heading,
                "content": c.content, "language": c.language,
                "token_count": c.token_count,
            }
            for c in doc.chunks
        ],
    }


@router.post("/search")
def search(
    body: KnowledgeSearchIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return {"query": body.query,
            "results": svc.search(db, user.tenant_id, body.query, top_k=body.top_k)}


@router.post("/reindex")
def reindex(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能重建索引")
    return {"reindexed_chunks": svc.reindex(db, user.tenant_id)}

"""
Documents API Routes — Real file upload + Gemini analysis pipeline.
"""
import os
from urllib.parse import urlparse
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Query
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from bson import ObjectId
import requests
from database.models.document import DocumentModel
from database.models.user import User
from services.contract_agent import ContractAgent

router = APIRouter(prefix="/api/documents", tags=["Documents"])
contract_agent = ContractAgent()


async def owned_by(clerk_id: str) -> dict:
    """
    Query for one user's documents. The user link is stored as a DBRef, so it must be
    matched on "user.$id"; comparing it to a plain ID never matches.
    """
    conditions: list = [{"clerk_id": clerk_id}]
    user = await User.find_one(User.clerk_id == clerk_id)
    if user:
        conditions.append({"user.$id": user.id})
    return {"$or": conditions}


def load_document_bytes(file: Optional[UploadFile], blob_url: Optional[str]) -> tuple[bytes, str]:
    if file is not None:
        return file.file.read(), file.filename or "uploaded-document"

    if not blob_url:
        raise HTTPException(400, "A file upload or blob_url is required")

    response = requests.get(blob_url, timeout=30)
    if response.status_code >= 400:
        raise HTTPException(400, f"Unable to fetch uploaded blob: {response.status_code}")

    filename = os.path.basename(urlparse(blob_url).path) or "uploaded-document"
    return response.content, filename


class AskQuestionRequest(BaseModel):
    question: str
    clerk_id: Optional[str] = None


class RewriteClauseRequest(BaseModel):
    clause_text: str
    risk_level: str
    problem: str
    recommendation: str
    doc_type: str = "rental agreement"


@router.post("/upload")
async def upload_document(
    file: Optional[UploadFile] = File(default=None),
    blob_url: Optional[str] = Form(default=None),
    filename: Optional[str] = Form(default=None),
    document_type: str = Form(default="rent_agreement"),
    clerk_id: Optional[str] = Form(default=None),
    property_id: Optional[str] = Form(default=None),
):
    """Upload a document, extract text, and run AI analysis."""
    source_name = filename or (file.filename if file and file.filename else None) or "uploaded-document"
    file_bytes, resolved_name = load_document_bytes(file, blob_url)
    if not file_bytes:
        raise HTTPException(400, "Empty file")

    local_url = blob_url or f"upload://{resolved_name}"

    # Run the analysis pipeline
    try:
        analysis = await contract_agent.analyze_document(
            file_bytes=file_bytes,
            filename=source_name,
            doc_type=document_type,
            user_id=clerk_id,
            property_id=property_id,
        )
    except Exception as e:
        analysis = {
            "status": "error",
            "message": f"Analysis failed: {str(e)}",
            "extracted_text": "",
            "clause_analysis": [],
            "ai_summary": "Document uploaded but analysis failed.",
            "extracted_data": {},
        }

    # Resolve user
    user_ref = None
    if clerk_id:
        user = await User.find_one(User.clerk_id == clerk_id)
        if user:
            user_ref = user.id

    # Save to MongoDB
    doc = DocumentModel(
        user=user_ref,
        clerk_id=clerk_id,
        property=ObjectId(property_id) if property_id and ObjectId.is_valid(property_id) else None,
        document_type=document_type,
        cloudinary_url=local_url,
        filename=source_name,
        ai_summary=analysis.get("ai_summary", ""),
        extracted_text=analysis.get("extracted_text", ""),
        extracted_data=analysis.get("extracted_data", {}),
        clause_analysis=analysis.get("clause_analysis", []),
    )
    await doc.insert()

    return {
        "status": "success",
        "document_id": str(doc.id),
        "filename": source_name,
        "ai_summary": doc.ai_summary,
        "clause_analysis": doc.clause_analysis,
        "extracted_data": doc.extracted_data,
    }


@router.get("/")
async def list_documents(clerk_id: Optional[str] = None, skip: int = 0, limit: int = 100):
    """List all documents for a user."""
    if not clerk_id:
        return {"status": "success", "data": [], "total": 0, "skip": skip, "limit": limit}
    query = await owned_by(clerk_id)
    total = await DocumentModel.find(query).count()
    docs = await DocumentModel.find(query).sort("-uploaded_at").skip(skip).limit(limit).to_list()

    result = []
    for doc in docs:
        high_risk = sum(1 for c in (doc.clause_analysis or []) if c.get("risk_level") == "high")
        caution = sum(1 for c in (doc.clause_analysis or []) if c.get("risk_level") == "caution")

        result.append({
            "id": str(doc.id),
            "document_type": doc.document_type,
            "filename": doc.filename,
            "ai_summary": doc.ai_summary,
            "clause_count": len(doc.clause_analysis or []),
            "high_risk_clauses": high_risk,
            "caution_clauses": caution,
            "extracted_data": doc.extracted_data,
            "uploaded_at": doc.uploaded_at.isoformat() if doc.uploaded_at else None,
            "property_id": str(doc.property) if doc.property else None,
            "url": doc.cloudinary_url,
        })

    return {"status": "success", "data": result, "total": total, "skip": skip, "limit": limit}


@router.get("/templates")
async def get_templates():
    """Returns standard legal templates."""
    return {
        "status": "success",
        "data": [
            {
                "id": "leave-license-mh",
                "title": "Leave and License Agreement (Maharashtra)",
                "description": "Standard 11-month Leave & License agreement compliant with Maharashtra Rent Control Act.",
                "type": "rental_agreement"
            },
            {
                "id": "rental-agreement-standard",
                "title": "Standard Rental Agreement",
                "description": "Generic Indian rental agreement suitable for most states.",
                "type": "rental_agreement"
            },
            {
                "id": "commercial-lease",
                "title": "Commercial Lease Agreement",
                "description": "Standard lease for commercial shops and office spaces.",
                "type": "lease_agreement"
            }
        ]
    }


@router.get("/{document_id}")
async def get_document(document_id: str):
    """Get a document with its full clause analysis."""
    if not ObjectId.is_valid(document_id):
        raise HTTPException(400, "Invalid document ID")

    doc = await DocumentModel.get(ObjectId(document_id))
    if not doc:
        raise HTTPException(404, "Document not found")

    return {
        "status": "success",
        "data": {
            "id": str(doc.id),
            "document_type": doc.document_type,
            "filename": doc.filename,
            "ai_summary": doc.ai_summary,
            "extracted_text": doc.extracted_text,
            "extracted_data": doc.extracted_data,
            "clause_analysis": doc.clause_analysis,
            "url": doc.cloudinary_url,
            "uploaded_at": doc.uploaded_at.isoformat() if doc.uploaded_at else None,
        },
    }


@router.post("/ask")
async def ask_documents(req: AskQuestionRequest):
    """Ask a natural language question about user's documents."""
    # Get user's documents
    docs = []
    if req.clerk_id:
        query = await owned_by(req.clerk_id)
        docs = await DocumentModel.find(query).sort("-uploaded_at").to_list(length=20)

    if not docs:
        return {
            "status": "success",
            "answer": "No documents found. Please upload some documents first.",
            "sources": [],
        }

    result = await contract_agent.ask_question(req.question, docs)
    return {
        "status": "success",
        "answer": result.get("answer", "Could not find an answer."),
        "sources": result.get("sources", []),
    }


class SaveTranscriptRequest(BaseModel):
    property_id: str
    property_context: str
    clerk_id: Optional[str] = None
    transcript: List[Dict[str, str]]

@router.post("/save-transcript")
async def save_transcript(req: SaveTranscriptRequest):
    """Save a Vapi negotiation transcript as a document with an AI summary."""
    if not req.transcript:
        raise HTTPException(400, "Transcript is empty")

    summary = await contract_agent.summarize_transcript(req.transcript, req.property_context)
    
    user_ref = None
    if req.clerk_id:
        user = await User.find_one(User.clerk_id == req.clerk_id)
        if user:
            user_ref = user.id

    doc = DocumentModel(
        user=user_ref,
        property=ObjectId(req.property_id) if ObjectId.is_valid(req.property_id) else None,
        clerk_id=req.clerk_id,
        document_type="negotiation_transcript",
        filename=f"Negotiation Transcript - {req.property_context}",
        ai_summary=summary,
        extracted_text="\n".join([f"{msg.get('role', 'unknown').capitalize()}: {msg.get('content', '')}" for msg in req.transcript]),
        extracted_data={"messages": req.transcript},
    )
    await doc.insert()
    
    return {
        "status": "success",
        "document_id": str(doc.id),
        "ai_summary": summary,
    }
@router.post("/rewrite")
async def rewrite_clause(req: RewriteClauseRequest):
    """Rewrite a high-risk clause into a safer version."""
    try:
        rewritten = await contract_agent.rewrite_clause(
            clause_text=req.clause_text,
            risk_level=req.risk_level,
            problem=req.problem,
            recommendation=req.recommendation,
            doc_type=req.doc_type,
        )
        return {"status": "success", "rewritten_clause": rewritten}
    except Exception as e:
        raise HTTPException(500, f"Failed to rewrite clause: {str(e)}")

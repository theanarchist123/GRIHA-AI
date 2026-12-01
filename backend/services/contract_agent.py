"""
Contract & Document Analysis Agent — OCR + Gemini clause analysis pipeline.
Handles document text extraction, clause splitting, risk analysis, 
summary generation, and natural language Q&A over documents.
"""
import asyncio
import json
import traceback
import os
import tempfile
from datetime import datetime
from typing import Optional, Dict, Any, List

import google.generativeai as genai
from config import settings
from database.models.document import DocumentModel
from services import groq_client
from services.activity_logger import log_activity
from services.basic_document_check import basic_check, search_documents


# Each model has its own quota, so the next one can answer when one is used up or overloaded.
MODELS = ("gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.5-flash")
MODEL_TIMEOUT_SECONDS = 60
MAX_ANALYSIS_CHARS = 20000


class AIUnavailable(Exception):
    """No model could answer."""

    def __init__(self, quota_exhausted: bool):
        super().__init__(
            "The AI service's usage limit has been reached." if quota_exhausted
            else "The AI service is not responding right now."
        )


def parse_json_object(raw: str) -> Dict[str, Any]:
    return json.loads(raw[raw.index("{"): raw.rindex("}") + 1])


class ContractAgent:
    """
    Document intelligence pipeline:
    1. Extract text (PyMuPDF primary, OCR.space fallback)
    2. Split into clauses via Gemini
    3. Analyze each clause for risk
    4. Generate summary
    5. Q&A over document content
    """

    def __init__(self):
        if settings.gemini_api_key:
            genai.configure(api_key=settings.gemini_api_key)

    async def _generate(self, contents, parse=None):
        """Return the first model's answer that arrives (and parses, if `parse` is given)."""
        quota_exhausted = False
        # Groq first for text. Images, and documents too big for its token limit, go to Gemini.
        if isinstance(contents, str) and groq_client.is_configured():
            try:
                return await groq_client.groq_generate(
                    contents, max_tokens=6000, timeout=MODEL_TIMEOUT_SECONDS, parse=parse
                )
            except groq_client.GroqError as e:
                quota_exhausted = e.quota_exhausted
                print(f"[ContractAgent] Groq failed: {str(e)[:200]}")
        for name in MODELS:
            try:
                response = await asyncio.wait_for(
                    genai.GenerativeModel(name).generate_content_async(
                        contents, request_options={"retry": None, "timeout": MODEL_TIMEOUT_SECONDS}
                    ),
                    MODEL_TIMEOUT_SECONDS,
                )
                text = response.text.strip()
                return parse(text) if parse else text
            except Exception as e:
                quota_exhausted = quota_exhausted or "429" in str(e)
                print(f"[ContractAgent] {name} failed: {type(e).__name__}: {str(e)[:200]}")
        raise AIUnavailable(quota_exhausted)

    # ──────────────── Text Extraction ────────────────

    async def extract_text(self, file_bytes: bytes, filename: str) -> str:
        """Extract text from a PDF or image file."""
        ext = os.path.splitext(filename)[1].lower()

        if ext == ".pdf":
            text = self._extract_pdf_text(file_bytes)
            if len(text.strip()) > 200:
                return text
            # Fallback to OCR if PDF is scanned
            return await self._ocr_extract(file_bytes, filename)
        elif ext in (".jpg", ".jpeg", ".png", ".webp"):
            return await self._ocr_extract(file_bytes, filename)
        else:
            return ""

    def _extract_pdf_text(self, file_bytes: bytes) -> str:
        """Use PyMuPDF for text-based PDF extraction."""
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(stream=file_bytes, filetype="pdf")
            text_parts = []
            for page in doc:
                text_parts.append(page.get_text())
            doc.close()
            return "\n".join(text_parts)
        except Exception as e:
            print(f"[ContractAgent] PyMuPDF error: {e}")
            return ""

    async def _ocr_extract(self, file_bytes: bytes, filename: str) -> str:
        """Use OCR.space free API or Gemini Vision for OCR."""
        # Try OCR.space first if key available
        if settings.ocr_space_api_key:
            try:
                import httpx
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.post(
                        "https://api.ocr.space/parse/image",
                        files={"file": (filename, file_bytes)},
                        data={
                            "apikey": settings.ocr_space_api_key,
                            "language": "eng",
                            "isTable": "false",
                            "detectOrientation": "true",
                        },
                    )
                    result = response.json()
                    if result.get("ParsedResults"):
                        return result["ParsedResults"][0].get("ParsedText", "")
            except Exception as e:
                print(f"[ContractAgent] OCR.space error: {e}")

        # Fallback: use Gemini Vision to extract text
        try:
            import PIL.Image
            import io
            
            img = PIL.Image.open(io.BytesIO(file_bytes))
            return await self._generate([
                "Extract all text from this document image. Return the raw text only, preserving the original structure as much as possible.",
                img,
            ])
        except AIUnavailable:
            raise
        except Exception as e:
            print(f"[ContractAgent] Gemini Vision OCR error: {e}")
            return ""

    # ──────────────── Analysis ────────────────

    async def analyze_text(self, text: str, doc_type: str) -> Dict[str, Any]:
        """Clauses, risks, summary and key data in a single request, to save quota."""
        prompt = f"""You are an Indian real estate legal expert. Analyze this {doc_type} for a tenant or buyer.

Document:
{text[:MAX_ANALYSIS_CHARS]}

Return ONLY a JSON object, with no markdown:
{{
  "summary": "2-3 sentences naming the key terms (amounts, deposit, lock-in, notice, escalation) and main risks",
  "clauses": [
    {{
      "clause_number": 1,
      "heading": "clause heading",
      "text": "original clause text",
      "risk_level": "standard" or "caution" or "high",
      "meaning": "plain English, 1-2 sentences",
      "problem": "1 sentence, empty if standard",
      "recommendation": "safer wording in 1 sentence, empty if standard",
      "law_reference": "relevant Indian Act and section, empty if unsure"
    }}
  ],
  "key_data": {{
    "parties": [], "rent_amount": null, "deposit_amount": null, "lock_in_months": null,
    "agreement_duration_months": null, "escalation_percent": null, "property_address": null,
    "start_date": null, "maintenance_amount": null, "special_conditions": []
  }}
}}
Include every clause. A receipt or other document without clauses gets an empty "clauses" list.
"""

        def parse(raw: str) -> Dict[str, Any]:
            result = parse_json_object(raw)
            if not isinstance(result.get("summary"), str) or not isinstance(result.get("clauses"), list):
                raise ValueError("Incomplete analysis")
            return result

        return await self._generate(prompt, parse=parse)

    async def rewrite_clause(self, clause_text: str, risk_level: str, problem: str, recommendation: str, doc_type: str = "rental agreement") -> str:
        """Rewrite a high-risk clause into a safer, standard version."""
        prompt = f"""You are a top-tier Indian real estate lawyer. Rewrite the following high-risk clause from a {doc_type} into a standard, balanced, and legally sound clause under Indian law (specifically the Transfer of Property Act or local Rent Control Acts where applicable).

Original Clause:
"{clause_text}"

Identified Risk Level: {risk_level}
Identified Problem: {problem}
Recommendation: {recommendation}

Please provide the revised clause only. Make it professional, clear, and fair to both parties. Do not include any introductory text or markdown formatting like ``` or backticks.
"""
        # Raises on failure, so an error message is never displayed as a rewritten clause.
        return await self._generate(prompt)

    # ──────────────── Full Analysis Pipeline ────────────────

    async def analyze_document(
        self,
        file_bytes: bytes,
        filename: str,
        doc_type: str,
        user_id: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run the full document analysis pipeline."""
        # Extract text, then analyze it. A failed analysis is reported as such, never as "standard".
        extracted_text = ""
        try:
            extracted_text = await self.extract_text(file_bytes, filename)
            if not extracted_text.strip():
                return self._failed("Couldn't read any text from this file.", extracted_text)
        except AIUnavailable as e:
            # Images need AI to read their text, so there is nothing to check.
            return self._failed(str(e), extracted_text)
        try:
            result = await self.analyze_text(extracted_text, doc_type)
        except AIUnavailable as e:
            try:
                result = basic_check(extracted_text, doc_type)
            except Exception as check_error:
                print(f"[ContractAgent] Basic check failed: {check_error!r}")
                return self._failed(str(e), extracted_text)

        clause_analysis = [
            c for c in result["clauses"]
            if isinstance(c, dict) and c.get("risk_level") in ("standard", "caution", "high")
        ]
        summary = result["summary"]
        if len(extracted_text) > MAX_ANALYSIS_CHARS and not summary.startswith("Basic check"):
            summary += " Note: this document is long, so only its first part was analyzed."
        extracted_data = result.get("key_data") if isinstance(result.get("key_data"), dict) else {}

        # Log activity
        high_risk = sum(1 for c in clause_analysis if c.get("risk_level") == "high")
        activity_text = f"Document analyzed — {filename}"
        if high_risk > 0:
            activity_text += f" — {high_risk} risky clause{'s' if high_risk > 1 else ''} found"

        await log_activity(
            user_id=user_id,
            activity_type="document",
            text=activity_text,
            property_id=property_id,
            action_label="View Analysis",
            action_href="/documents",
        )

        return {
            "status": "success",
            "extracted_text": extracted_text,
            "clause_analysis": clause_analysis,
            "ai_summary": summary,
            "extracted_data": extracted_data,
        }

    @staticmethod
    def _failed(reason: str, extracted_text: str) -> Dict[str, Any]:
        return {
            "status": "error",
            "message": reason,
            "extracted_text": extracted_text,
            "clause_analysis": [],
            "ai_summary": f"Not analyzed. {reason} Upload the file again later.",
            "extracted_data": {},
        }

    # ──────────────── Document Q&A ────────────────

    async def ask_question(self, question: str, documents: List[DocumentModel]) -> Dict[str, Any]:
        """Answer a natural language question about user's documents."""
        # Build context from all user documents
        context_parts = []
        for doc in documents:
            if doc.extracted_text:
                context_parts.append(f"--- {doc.filename} ({doc.document_type}) ---\n{doc.extracted_text[:2000]}")
            elif doc.ai_summary:
                context_parts.append(f"--- {doc.filename} ({doc.document_type}) ---\n{doc.ai_summary}")

        if not context_parts:
            return {
                "answer": "I don't have any analyzed documents to search through. Please upload and analyze documents first.",
                "sources": [],
            }

        context = "\n\n".join(context_parts[:5])  # Limit context size

        prompt = f"""You are a helpful real estate legal assistant. Answer the user's question based ONLY on their documents.

User's Documents:
{context}

Question: {question}

Provide a clear, specific answer. Reference the specific document and clause where you found the information.
If the answer is not in the documents, say so clearly.
"""
        try:
            answer = await self._generate(prompt)
            
            # Find which documents were referenced
            sources = []
            for doc in documents:
                if doc.filename and doc.filename.lower() in answer.lower():
                    sources.append({"filename": doc.filename, "id": str(doc.id)})

            return {"answer": answer, "sources": sources}
        except AIUnavailable:
            return {"answer": search_documents(question, documents), "sources": []}
        except Exception as e:
            print(f"[ContractAgent] Q&A error: {e}")
            return {
                "answer": "I encountered an error while searching your documents. Please try again.",
                "sources": [],
            }

    async def summarize_transcript(self, transcript_messages: List[Dict[str, str]], property_context: str) -> str:
        """Summarize a negotiation transcript into key terms."""
        transcript_text = "\n".join([f"{msg.get('role', 'unknown').capitalize()}: {msg.get('content', '')}" for msg in transcript_messages])
        
        prompt = f"""You are an expert real estate AI. Summarize the key terms agreed upon or discussed in this negotiation transcript for {property_context}.
        
Transcript:
{transcript_text}

Focus strictly on the outcomes:
1. Final negotiated rent
2. Security deposit amount/months
3. Brokerage / fees
4. Move-in date or timeline
5. Any special conditions or concessions discussed

Be concise and use a bulleted list. If a term was not discussed, do not invent it.
"""
        try:
            return await self._generate(prompt)
        except Exception as e:
            print(f"[ContractAgent] Transcript summary error: {e}")
            return "Transcript saved, but summary generation failed."
